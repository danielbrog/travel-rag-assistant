# Deployment guide

How Brog's Travel Guide gets onto AWS. The owner runs these steps by hand; `terraform plan` and `apply` are never run from CI. Local setup is in the [developer guide](development.md); the design is in ADRs [0005](decisions/0005-serverless-deployment.md), [0006](decisions/0006-terraform.md) and [0008](decisions/0008-cost-and-abuse-guards.md). Each infrastructure pull request adds its section here.

Values in square brackets, like `[region]`, are your own choices; use the same ones throughout. `[region]` must be your Neon database's region. Keep the account id, portal URL and email addresses out of the repository.

## 1. A dedicated AWS account

The app gets its own member account in an AWS Organizations organization, so its bill and budget alert cover only this app. Organizations and IAM Identity Center are free.

- From the management account, [create a member account](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_accounts_create.html) named `[account-name]`, with an email no other AWS account uses (a plus address like `you+travel@example.com` works). Leave the IAM role name blank.
- Optional: [centralize root access](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_root-enable-root-access.html) so member accounts have no root password.

## 2. Sign-in through IAM Identity Center

One sign-in with MFA, and short-lived CLI credentials instead of access keys on disk.

- [Enable the organization instance](https://docs.aws.amazon.com/singlesignon/latest/userguide/enable-identity-center.html) of Identity Center, require MFA, and add yourself as a user.
- Give yourself the `AdministratorAccess` permission set on `[account-name]` only. Terraform creates IAM roles, which needs admin rights; they stay inside an account that holds nothing but this app.

## 3. Tools and CLI profile

```powershell
winget install -e --id Amazon.AWSCLI       # AWS CLI v2
winget install -e --id Hashicorp.Terraform # 1.11 or later, for S3-native state locking
aws configure sso                          # session [sso-session-name], region [region], profile [profile-name]
```

Then, each working day:

```powershell
aws sso login --profile [profile-name]
aws sts get-caller-identity --profile [profile-name]   # an AWSReservedSSO_AdministratorAccess_… role; don't share the output
$env:AWS_PROFILE = "[profile-name]"                     # Terraform picks the profile up from here
```

## 4. Terraform state bucket

Terraform keeps its state in S3, in a bucket it can't create for itself, so this one is made by hand. Versioning lets a damaged state be rolled back; S3-native locking needs nothing extra. New buckets already block public access and encrypt with SSE-S3.

```powershell
aws s3api create-bucket --bucket [state-bucket-name] --region [region] --create-bucket-configuration LocationConstraint=[region]
aws s3api put-bucket-versioning --bucket [state-bucket-name] --versioning-configuration Status=Enabled
```

(In `us-east-1`, leave out `--create-bucket-configuration`.) The state holds no secret values (it will hold the budget alert email), stays in the private bucket and is never committed.

## 5. Terraform: first run

The Terraform in `infra/` reads your own values from two git-ignored files, copied from the committed examples:

- `s3.tfbackend`: the state bucket from step 4 and its region. A backend can't read variables, so `terraform init` takes this file.
- `terraform.tfvars`: the app's `[region]`, the email that receives the budget alerts and, from section 7, the site's domain.

Sign in and check the account as in section 3, then:

```powershell
cd infra
Copy-Item s3.tfbackend.example s3.tfbackend           # fill in [state-bucket-name] and [region]
Copy-Item terraform.tfvars.example terraform.tfvars   # fill in [region], your email and the site's domain (section 7)
terraform init "-backend-config=s3.tfbackend"   # quoted: PowerShell splits flags with a dot
terraform providers lock -platform=linux_amd64 -platform=windows_amd64   # once; commit .terraform.lock.hcl
terraform plan
terraform apply                       # shows the plan again and asks for "yes"
```

- **`init` fails with AccessDenied:** usually the wrong profile or an expired sign-in. Run `aws sso login` again and check `AWS_PROFILE`.
- **`plan` shows the email as `(sensitive value)`,** so check it in `terraform.tfvars` by hand once.
- **What it creates:** one AWS Budgets budget of $5 a month (free), emailing you when actual spend passes $5 and when AWS forecasts the month will. It counts gross spend, so credits can't hide usage. It covers AWS only: Claude is capped by the Anthropic console spending limit, and Neon bills separately. The forecast email needs about 5 weeks of billing history before it can fire.

The lock file pins the exact provider version for both Windows and CI, which checks it strictly. After a provider upgrade (a Dependabot PR or `terraform init -upgrade`), refresh it the same way:

```powershell
terraform providers lock -platform=linux_amd64 -platform=windows_amd64
```

## 6. The site: S3 and CloudFront

Terraform creates a private S3 bucket for the Angular build and a CloudFront distribution in front of it. Only that distribution can read the bucket (Origin Access Control and a bucket policy); CloudFront serves the page over HTTPS with security headers, including a Content-Security-Policy that allows scripts from the site's own files only ([ADR 0018](decisions/0018-static-site-hosting.md)). Terraform doesn't upload the site: the build isn't infrastructure, so you upload it with the commands below.

### Create it

Signed in, from `infra/`: `terraform plan` should show **6 to add, 0 to change, 0 to destroy** (the bucket, its public access block and policy, the origin access control, the headers policy and the distribution). Then `terraform apply`; it waits 5 to 15 minutes while CloudFront deploys. Until the first upload, the site URL answers 403: the bucket is empty.

### Upload a build

From the repository root, signed in (`aws sso login`):

```powershell
$env:AWS_PROFILE = "[profile-name]"   # set it in every new window: terraform output and aws need it
cd frontend; npm ci; npm run build; cd ..
if ($LASTEXITCODE -ne 0) { throw "Build failed: nothing uploaded" }   # PowerShell would carry on and upload an old build
$bucket = terraform -chdir=infra output -raw site_bucket
$dist   = terraform -chdir=infra output -raw distribution_id
$build  = "frontend\dist\travel-guide\browser"
# cp --recursive always overwrites, so re-running it also fixes a wrong type or header
# (sync would skip files whose size and date haven't changed).
# 1. Hashed JS and CSS never change under the same name: cache for a year. Types are set
#    explicitly: Windows can guess them wrong, and with nosniff a wrongly typed script leaves a blank page.
aws s3 cp $build "s3://$bucket" --recursive --exclude "*" --include "*.js"  --content-type "text/javascript" --cache-control "public,max-age=31536000,immutable"
aws s3 cp $build "s3://$bucket" --recursive --exclude "*" --include "*.css" --content-type "text/css"        --cache-control "public,max-age=31536000,immutable"
# 2. The favicon: not hashed, so always revalidate.
aws s3 cp $build "s3://$bucket" --recursive --exclude "*" --include "*.svg" --content-type "image/svg+xml"   --cache-control "no-cache"
# 3. The licence notices of the libraries in the build (Angular and others), written next to browser\.
aws s3 cp "frontend\dist\travel-guide\3rdpartylicenses.txt" "s3://$bucket/3rdpartylicenses.txt" --content-type "text/plain; charset=utf-8" --cache-control "no-cache"
# 4. index.html last, so it never points at files that aren't there yet.
aws s3 cp "$build\index.html" "s3://$bucket/index.html" --content-type "text/html; charset=utf-8" --cache-control "no-cache"
# 5. Safety net: clear CloudFront's copies.
aws cloudfront create-invalidation --distribution-id $dist --paths "/*"
```

- With `no-cache` and the cache policy's 1-second minimum, CloudFront holds `index.html` for about a second, so a deploy shows almost at once. The invalidation covers a missed header (CloudFront would otherwise keep the page for 24 hours); the first 1,000 paths a month are free, and `/*` counts as one.
- Old hashed files stay in the bucket: a tab opened before a deploy may still ask for them, and the leftovers cost nothing worth counting.
- If a later build adds another file type (fonts, images), give it its own line with its type; the steps above upload only these types.

### Adding the CSP to a running site

The Content-Security-Policy came after the first deploy, and a build made before it breaks under it (its inline script is blocked and the page loses its styling). So, once, in this order:

1. Upload a build made from the branch with the CSP, with the commands above (ending with the invalidation).
2. Check the live page is that build: `curl.exe -s [site-url] | findstr /i "<style onload= querySelectorAll"` must print nothing. The new build's `index.html` has none of these, so any output means the old page is still live.
3. From `infra/`: `terraform plan` should show **0 to add, 1 to change, 0 to destroy**: `aws_cloudfront_response_headers_policy.security` updated in place (a `content_security_policy` block added), and no change to `aws_cloudfront_distribution.site`. If anything shows `-/+`, stop.
4. `terraform apply`. The header reaches every edge within a few minutes; no invalidation is needed, because CloudFront adds response headers to cached files too.
5. Run the checks below, including step 2's full CSP value.

**Undo:** delete the `content_security_policy` block in `infra/cdn.tf` and apply again; the header is gone within minutes.

### Check it

`terraform -chdir=infra output -raw site_url` gives `[site-url]`: the custom domain once section 7 is done (until its CNAME resolves, use `https://` plus `terraform -chdir=infra output -raw distribution_domain_name`).

1. Open `[site-url]`: the page loads with its styling, the footer and the access-code screen.
2. `curl.exe -I [site-url]` shows `strict-transport-security`, `x-content-type-options`, `x-frame-options`, `referrer-policy`, `cache-control: no-cache` and `content-security-policy`, whose value matches the one in `infra/cdn.tf` exactly: `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`.
3. In the browser's developer tools, the Console shows no "Refused to…" messages (the CSP blocking something).
4. `curl.exe -I [site-url]/[main-file].js` (the `main-….js` name from the build folder) shows `content-type: text/javascript` and the one-year `cache-control`.
5. `curl.exe -I [site-url]/nothing-here` answers 403 (the bucket policy doesn't allow listing, so S3 says 403 rather than 404).
6. Asking a question shows "The guide isn't available right now": expected, since the API arrives with the backend infrastructure. Don't publish the URL until then.

A blank page usually means a file has the wrong content type: check the Network tab, then run the upload again (it overwrites every file).

### Stop it

The daily question cap protects Claude, not the static page; the $5 budget alert is only the warning for a flood of requests (it emails; it doesn't stop anything) (CloudFront's free tier covers 1 TB and 10 million requests a month). To stop all traffic at once, set `enabled = false` on `aws_cloudfront_distribution.site` in `infra/cdn.tf` and apply, or disable the distribution in the CloudFront console. Set it back the same way.

Changing `bucket_prefix` in `infra/site.tf` replaces the bucket and deletes the site's files; upload again afterwards.

## 7. Custom domain

The site moves from its `*.cloudfront.net` address to `[site-domain]`, a subdomain of a domain you own (`[your-domain]`). HTTPS needs a certificate: AWS Certificate Manager (ACM) issues one for free; it lasts about six and a half months (198 days) and ACM renews it by itself. CloudFront only accepts certificates from `us-east-1`, so the certificate is the one resource there; everything else stays in `[region]`. Your DNS host isn't AWS, so you add two records there by hand, and the work takes two applies: the certificate first, then attaching it once ACM has checked your record. The steps below use Squarespace Domains; other DNS hosts have the same fields under other names.

### Before you start

Run these once, signed in:

1. Nothing blocks `us-east-1`: `aws acm list-certificates --region us-east-1` must answer (an empty list is fine). `AccessDeniedException ... explicit deny in a service control policy` means an AWS Organizations policy blocks the region; allow `us-east-1` for the account there first.
2. At Squarespace (Domains → `[your-domain]` → DNS → DNS Settings):
   - no CAA record, or one that allows `amazon.com` (otherwise ACM refuses to issue); a CAA record on `[your-domain]` itself also covers `[site-domain]`;
   - no existing record named after `[site-domain]`'s first label (a CNAME can't share its name with another record).
3. Add `site_domain = "[site-domain]"` to `infra/terraform.tfvars` (see `terraform.tfvars.example`).

### Part 1: the certificate

From `main`, after the pull request is merged (`git switch main; git pull`), from `infra/`:

1. `terraform plan` should show **1 to add, 0 to change, 0 to destroy**: `aws_acm_certificate.site` in `us-east-1`, with `tags_all` listing `Project` and `ManagedBy`. Then `terraform apply`; it takes a few seconds and the certificate waits as "Pending validation".
2. `terraform output certificate_validation_records` prints one record: a `name` (starting with `_` and ending in `.[site-domain]`: check it's your domain before going on), the type `CNAME`, and a `value` ending in `acm-validations.aws`. The output contains no account id, but plan and state do: don't paste those anywhere.
3. At Squarespace, under Custom Records, add a record: type **CNAME**, Host **the `name` without `.[your-domain]` at the end** (for `_abc123.travel.example.com` enter `_abc123.travel`), Data **the `value`** as printed (no dot at the end). Label it for yourself: this is the **ACM renewal record, keep it for as long as the site runs**. If you ever move DNS hosts, move it too.
4. Check it's visible: `Resolve-DnsName -Type CNAME [name]` (the full `name`) returns the `value`. New records usually show within minutes; Squarespace allows up to 48 hours.
5. Wait until ACM says `ISSUED` (usually minutes after the record is visible):

   ```powershell
   aws acm list-certificates --region us-east-1 --certificate-statuses PENDING_VALIDATION ISSUED VALIDATION_TIMED_OUT --query "CertificateSummaryList[?DomainName=='[site-domain]'].Status" --output text
   ```

   Empty output means no certificate for that domain in `us-east-1`: check the domain and `--region`. `VALIDATION_TIMED_OUT`: see below.

- **Stuck on PENDING_VALIDATION:** check the record's Host didn't end up doubled (`…[your-domain].[your-domain]`) and that Data matches the output exactly.
- **Validation timed out:** ACM gives up 72 hours after creating the certificate. Fix the record, then `terraform apply -replace=aws_acm_certificate.site` asks for a new certificate; its record may differ, so check the output again.
- **Renewals:** ACM renews 45 days before the certificate expires, about every six months, and only while the record is still there and the certificate is in use. A deleted record shows up only then, as a failed renewal.

### Part 2: attach the domain

From `main`, after the second pull request is merged (`git switch main; git pull`), and only once the status command above prints `ISSUED`. From `infra/`:

1. `terraform plan` should show **1 to add, 1 to change, 0 to destroy**:
   - `aws_acm_certificate_validation.site` created (it only waits for the certificate; it isn't a real AWS object);
   - `aws_cloudfront_distribution.site` updated **in place** (`~`): `aliases` added, and `viewer_certificate` swapping `cloudfront_default_certificate` for the certificate, `sni-only` and `TLSv1.2_2021`;
   - `site_url` and the new `distribution_domain_name` among the outputs.

   The plan shows the certificate's ARN, which holds the account id: don't paste it anywhere.

   **If the distribution shows `-/+` (replace), stop and don't apply:** a new distribution would get a new `*.cloudfront.net` address and an empty cache.
2. `terraform apply`. It waits 5 to 15 minutes while CloudFront deploys.
3. At Squarespace, under Custom Records, add a record: type **CNAME**, Host **`[site-domain]`'s first label** (for `travel.example.com`, `travel`), Data **the output of `terraform output -raw distribution_domain_name`** (no dot at the end). Add it after this apply: until the alias is on the distribution, CloudFront answers requests for the name with an error page.
4. `Resolve-DnsName [site-domain]` shows the CloudFront address. Until it does, run the checks against `https://` plus `distribution_domain_name`.

If this apply fails, the distribution keeps its old settings and running it again is safe:
- **Timeout while waiting for `ISSUED`** (after 10 minutes): the certificate isn't issued yet. Check the record and the status command, then apply again.
- **`InvalidViewerCertificate`:** the certificate doesn't cover the alias. Check `site_domain` is exactly the certificate's domain.
- **`CNAMEAlreadyExists`:** the name is already on another CloudFront distribution, maybe in another account. Remove it there first.

### Check the domain

1. Section 6 "Check it" passes with `[site-url]` = `https://[site-domain]`: page, headers (including the full CSP), content types, 403.
2. The certificate is the right one: in `curl.exe -sv -o NUL https://[site-domain]`, the lines starting `subject:` and `issuer:` name `[site-domain]` and Amazon (the layout varies between curl versions). Or click the padlock in the browser.
3. `curl.exe -I http://[site-domain]` answers 301 to the `https://` address.
4. `curl.exe -I https://` plus `distribution_domain_name` still answers 200: it's the same distribution.

Questions still fail until the backend arrives (slice 12): don't publish the address yet.

### Renewal and undo

- **Check renewal now and then** (without printing the certificate's ARN, which holds the account id):

  ```powershell
  $arn = aws acm list-certificates --region us-east-1 --certificate-statuses ISSUED --query "CertificateSummaryList[?DomainName=='[site-domain]'].CertificateArn" --output text
  aws acm describe-certificate --region us-east-1 --certificate-arn $arn --query "Certificate.[Status,InUse,NotAfter,RenewalSummary.RenewalStatus]" --output text
  ```

  Expect `ISSUED  True  <expiry date>  None`: `True` means the certificate is attached to CloudFront (renewal needs that), and `None` is normal until ACM starts renewing, 45 days before the expiry date; then it reads `SUCCESS`. ACM also posts to the AWS Health Dashboard from 30 days out if renewal can't validate. If the first command prints two ARNs, a replaced certificate is still being retired: run the second with each.
- **Undo:** remove `aliases`, put `cloudfront_default_certificate = true` back in `viewer_certificate`, apply, then delete the site's CNAME. The certificate stays (free), ready to attach again. This only helps new visitors: the site sends HSTS for a year, so a browser that has visited `[site-domain]` refuses it over anything but valid HTTPS. That's also why a lapsed renewal matters: returning visitors can't click past the error.
