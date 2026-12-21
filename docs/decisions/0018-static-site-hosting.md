# 0018. Static site hosting: S3, CloudFront and a strict CSP

- Status: Accepted
- Date: 2026-12-21

## Context

The Angular build is a handful of static files. It has to reach visitors over HTTPS at about $0 a month, from the same address that will later serve `/api/*` ([0005](0005-serverless-deployment.md)), and the page shows text that Claude writes from visitor questions and Wikivoyage text ([0017](0017-chat-page-rendering-and-state.md)), so a second line of defence against injected script is worth having.

## Decision

1. **Private bucket behind CloudFront with Origin Access Control** (`infra/site.tf`, `infra/cdn.tf`). The bucket blocks all public access; its policy lets only `cloudfront.amazonaws.com` read objects, and only for this distribution (`AWS:SourceArn`). No `ListBucket`, so a missing file answers 403. Terraform creates the infrastructure only; the build is uploaded by hand with `scripts/deploy_site.py` (`docs/deployment.md` section 6).
2. **Cache split by file kind.** Hashed `.js` and `.css` are cached for a year (`immutable`); everything else, `index.html` included, is `no-cache`, and `index.html` is uploaded last. The managed `CachingOptimized` policy honours those headers.
3. **No SPA fallback.** No `custom_error_response`: the app has one route, and a 403/404 to `index.html` rewrite would also hide the API's own 401/403/404/429 once `/api/*` shares the distribution. The `/api/*` behaviour must not add one either, and must use the same headers policy.
4. **Security headers from one response headers policy**, with `override = true`: HSTS (1 year), `nosniff`, `X-Frame-Options: DENY`, `strict-origin-when-cross-origin`, and a Content-Security-Policy:
   `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`
   - Scripts come only from the site's own files. No inline script, no event handlers, no other hosts. This is the part that stops injected script.
   - Styles also allow `'unsafe-inline'`, because Angular adds a `<style>` element per component while the page runs. CSS can't run code, so this is a small, accepted risk.
   - `connect-src` falls back to `default-src 'self'`, which covers the same-origin `/api` calls.
5. **No critical-CSS inlining in the production build** (`optimization.styles.inlineCritical: false` in `angular.json`). Angular's default inlining adds an inline script that switches the stylesheet on; under the CSP it would be blocked and the page left unstyled. The cost is one render-blocking stylesheet request on a first visit. `scripts/check_build_csp.py` runs in CI after every build and fails if `index.html` holds an inline script, a `<style>`, an event handler or an outside script or stylesheet, so an upgrade can't bring inlining back unnoticed.
6. **`PriceClass_100`** (North America and Europe edges, the cheapest), **pay-as-you-go** pricing.
7. **Custom domain** (amended 2026-12-21, slice 11d): a free ACM public certificate for the site's domain in `us-east-1` (CloudFront only accepts certificates from there; set per resource with the provider's `region` argument, so nothing else leaves the app's region). DNS validation by hand at the DNS host, which isn't AWS, so it takes two applies: the certificate first, then the alias and the certificate once ACM has issued it. `sni-only` (dedicated IPs cost about $600/month) and `TLSv1.2_2021`. The `*.cloudfront.net` address keeps working. Certificates last 198 days and renew only while the validation CNAME stays at the DNS host; with HSTS on, a lapsed certificate locks out returning visitors, so the record stays for as long as the site runs.

## Alternatives considered

- **S3 static website hosting:** HTTP only and a public bucket. Rejected.
- **CloudFront flat-rate Free plan:** a WAF web ACL must stay attached, and custom response headers policies (which the CSP needs) start at the Business tier ([CloudFront flat-rate pricing plans](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/flat-rate-pricing-plan.html), checked 2026-12-21). Rejected; pay-as-you-go stays inside the free tier at this traffic.
- **A nonce for styles** (`ngCspNonce` or `CSP_NONCE`): the nonce must be new on every response, which needs a CloudFront Function or Lambda@Edge rewriting `index.html`. Not worth the code and cost to drop `'unsafe-inline'` from styles; possible later.
- **Angular `security.autoCsp`:** hashes inline scripts through an inline loader and a `<meta>` policy, which `script-src 'self'` would block, and it doesn't cover styles. Rejected.
- **A script hash in `script-src`** to keep critical-CSS inlining: breaks whenever Angular changes the snippet. Rejected.

## Consequences

- The page can't load anything from another host (web fonts, analytics, a CDN script) without changing the CSP in `infra/cdn.tf` and the check together. Both files point at each other.
- A flood of requests to the static site is an accepted risk: there is no WAF, the free tier covers 1 TB and 10 million requests a month, and the $5 budget alert is the warning (it doesn't stop traffic; `docs/deployment.md` "Stop it" does).
- The CSP is enforced, not report-only. If it ever breaks the page, removing the block and applying again takes it off within minutes.
