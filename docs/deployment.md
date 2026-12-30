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
- **`plan` fails with "The paging file is too small"** (or another out-of-memory error): Docker Desktop's virtual machine is holding the memory. Quit Docker Desktop, run `wsl --shutdown`, and try again.
- **What it creates:** one AWS Budgets budget of $5 a month (free), emailing you when actual spend passes $5 and when AWS forecasts the month will. It counts gross spend, so credits can't hide usage. It covers AWS only: Claude is capped by the Anthropic console spending limit, and Neon bills separately. The forecast email needs about 5 weeks of billing history before it can fire.

The lock file pins the exact provider version for both Windows and CI, which checks it strictly. After a provider upgrade (a Dependabot PR or `terraform init -upgrade`), refresh it the same way:

```powershell
terraform providers lock -platform=linux_amd64 -platform=windows_amd64
```

## 6. The site: S3 and CloudFront

Terraform creates a private S3 bucket for the Angular build and a CloudFront distribution in front of it. Only that distribution can read the bucket (Origin Access Control and a bucket policy); CloudFront serves the page over HTTPS with security headers, including a Content-Security-Policy that allows scripts from the site's own files only ([ADR 0018](decisions/0018-static-site-hosting.md)). Terraform doesn't upload the site: the build isn't infrastructure, so you upload it with the script below.

### Create it

Signed in, from `infra/`: `terraform plan` should show **6 to add, 0 to change, 0 to destroy** (the bucket, its public access block and policy, the origin access control, the headers policy and the distribution). Then `terraform apply`; it waits 5 to 15 minutes while CloudFront deploys. Until the first upload, the site URL answers 403: the bucket is empty.

### Upload a build

Signed in (`aws sso login`), from the repository root:

```powershell
$env:AWS_PROFILE = "[profile-name]"         # set it in every new window: the script, terraform and aws need it
py -3 -I scripts/deploy_site.py --dry-run   # builds and checks, then prints the aws commands it would run
py -3 -I scripts/deploy_site.py             # builds, checks and uploads
```

`scripts/deploy_site.py` reads the bucket and distribution from `terraform output`, runs `npm ci` and the production build, runs the CSP check, uploads the build, then clears CloudFront's copies. It warns (and carries on) when you're not on a clean `main`, and stops at the first failure with nothing uploaded after it; running it again is safe. The content types and cache headers are the `RULES` table at the top of the script; why they are what they are:

- `aws s3 cp --recursive` always overwrites, so running again also fixes a wrong type or header (`sync` would skip files whose size and date haven't changed).
- Types are set explicitly: Windows can guess them wrong, and with nosniff a wrongly typed script leaves a blank page.
- Hashed JS and CSS never change under the same name, so they are cached for a year; everything else is `no-cache`. With the cache policy's 1-second minimum, CloudFront holds `index.html` for about a second, so a deploy shows almost at once.
- `index.html` goes last, so it never points at files that aren't there yet; then the `/*` invalidation covers a missed header (the first 1,000 paths a month are free, and `/*` counts as one).
- Old hashed files stay in the bucket: a tab opened before a deploy may still ask for them, and the leftovers cost nothing worth counting.
- A new file type in the build (fonts, images) stops the script: add a row to `RULES` with its content type and cache header.
- To run the steps by hand, `--dry-run` prints the exact `aws` commands in order.
- AWS error messages can contain the account id, ARNs and your sign-in email: the script masks them, but don't paste raw output from `aws` itself anywhere.
- If `terraform` isn't found in a window, open a new one (installs reach new windows only) or set `$env:TERRAFORM` to its full path.

### Adding the CSP to a running site

The Content-Security-Policy came after the first deploy, and a build made before it breaks under it (its inline script is blocked and the page loses its styling). So, once, in this order:

1. Upload a build made from the branch with the CSP, with the script above.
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
6. Asking a question needs the backend (sections 9 to 11) and the API route (section 14). Until those exist it shows "The guide isn't available right now".

A blank page usually means a file has the wrong content type: check the Network tab, then run the script again (it overwrites every file).

### Stop it

The daily question cap protects Claude, not the static page; the $5 budget alert is only the warning for a flood of requests (it emails; it doesn't stop anything) (CloudFront's free tier covers 1 TB and 10 million requests a month). To stop the site's traffic, set `enabled = false` on `aws_cloudfront_distribution.site` in `infra/cdn.tf` and apply, or disable the distribution in the CloudFront console. Set it back the same way. That also stops the site's `/api/*` (section 14), but it doesn't stop the backend, which has its own public address: stop it as in [section 11, "Stop it"](#stop-it-1) (the costly part of a flood: Lambda and Neon work, and Claude).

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

1. `terraform plan` should show **1 to add, 2 to change, 0 to destroy**:

   - `aws_acm_certificate_validation.site` created (it only waits for the certificate; it isn't a real AWS object);
   - `aws_cloudfront_distribution.site` updated **in place** (`~`): `aliases` added, and `viewer_certificate` swapping `cloudfront_default_certificate` for the certificate, `sni-only` and `TLSv1.2_2021`;
   - `aws_s3_bucket_policy.site` updated in place, its `policy` shown as `(known after apply)`: the policy names the distribution's ARN, which Terraform reads again after the distribution changes. The policy itself comes out the same. (Any change to the distribution shows this.)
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

Questions work once the backend and the API route are in place (sections 9 to 11 and 14).

### Renewal and undo

- **Check renewal now and then** (without printing the certificate's ARN, which holds the account id):

  ```powershell
  $arn = aws acm list-certificates --region us-east-1 --certificate-statuses ISSUED --query "CertificateSummaryList[?DomainName=='[site-domain]'].CertificateArn" --output text
  aws acm describe-certificate --region us-east-1 --certificate-arn $arn --query "Certificate.[Status,InUse,NotAfter,RenewalSummary.RenewalStatus]" --output text
  ```

  Expect `ISSUED  True  <expiry date>  None`: `True` means the certificate is attached to CloudFront (renewal needs that), and `None` is normal until ACM starts renewing, 45 days before the expiry date; then it reads `SUCCESS`. ACM also posts to the AWS Health Dashboard from 30 days out if renewal can't validate. If the first command prints two ARNs, a replaced certificate is still being retired: run the second with each.
- **Undo:** remove `aliases`, put `cloudfront_default_certificate = true` back in `viewer_certificate`, apply, then delete the site's CNAME. The certificate stays (free), ready to attach again. This only helps new visitors: the site sends HSTS for a year, so a browser that has visited `[site-domain]` refuses it over anything but valid HTTPS. That's also why a lapsed renewal matters: returning visitors can't click past the error.

## 8. The database: Neon

The guide's data lives in a free Neon Postgres project in `[region]` ([ADR 0004](decisions/0004-postgres-pgvector-on-neon.md)). You load it from your own machine: the same `migrate` and `embed` commands as locally, pointed at Neon's **direct** URL. The deployed app connects through the **pooled** URL as its own role, `travel_app`, which can read the guide and count the day's questions but can't change or delete anything else. A leaked app URL then can't empty the guide; `migrate` and `embed` keep using the owner role. Neon is set up by hand; Terraform doesn't manage it.

### Before you start

- In the Neon console, the project is in `[region]` and runs Postgres 18, like the local database (Settings → General).
- `data/processed/articles.jsonl` exists. If not, run `download` and `parse` first ([developer guide](development.md#ingest)).
- The local Docker database is running (`docker compose up -d --wait` from `backend/`): step 4 borrows its `psql`.
- Neon's console shows the URLs under **Connect**. With **Connection pooling** off you get the direct URL; on, the pooled URL (its host contains `-pooler`). Both carry the owner's password: never paste them anywhere but `backend/.env` and, when the backend is deployed, AWS SSM.

### 1. Point the commands at Neon

Put the direct URL in `backend/.env` as `DATABASE_URL=...`. `migrate`, `embed` and `eval.check` print `database: remote` while it's there.

### 2. Migrate and load

From `backend/`:

```powershell
uv run python -m travel_guide.db.migrate   # prints "applied 0001", "applied 0002" (or "up to date")
uv run python -m travel_guide.ingest.embed # about 15 minutes; check the first line says "database: remote"
```

`embed` embeds every chunk on your machine, then replaces everything in the database in one transaction and builds the vector index there. It ends with the article and chunk counts, the table size (about 175 MB, of which about 85 MB is the index) and the time taken. A failed run leaves the database as it was; run it again. To reload after a new dump, run the same two commands.

### 3. Check the data

```powershell
uv run python -m travel_guide.eval.check                        # "loaded: N articles, M chunks", then "all questions check out"
uv run python -m travel_guide.retrieve "ski resorts near Banff"  # Banff and Alberta chunks with their sources
```

The counts should match the local database's after the same `embed` (run `eval.check` with `$env:DATABASE_URL = "postgresql://travel@127.0.0.1:5432/travel"` in another window to compare).

### 4. The app's role

The role is created in SQL, not the console: roles made in the console join `neon_superuser`, while a role made in SQL gets only what it is granted. `psql` is Postgres's own command-line client: you type SQL at its prompt and it runs it on the server. You don't need to install it: the local database's Docker container already has it, and `docker exec -it` runs it inside that container, from where it connects out to Neon. Open it, connected to Neon as the owner; it asks for the owner's password (the part between `:` and `@` in the direct URL), so nothing lands in your shell history, and `PSQL_HISTORY=/dev/null` stops `psql` keeping a history of its own:

```powershell
docker exec -it -e PGSSLMODE=require -e PSQL_HISTORY=/dev/null travel-guide-db psql -h [direct-host] -U [owner-role] -d [database]
```

`[direct-host]`, `[owner-role]` and `[database]` are the host, user and database name in the direct URL (by default the owner is `neondb_owner` and the database `neondb`). Then, in `psql`:

```sql
CREATE ROLE travel_app LOGIN;
GRANT USAGE ON SCHEMA public TO travel_app;
GRANT SELECT ON articles, chunks, ingest_recipes TO travel_app;
GRANT SELECT, INSERT, UPDATE ON daily_usage TO travel_app;
\prompt 'travel_app password: ' pw
ALTER ROLE travel_app PASSWORD :'pw';
```

For the password, generate a URL-safe one (it goes into a URL as is) in another window with `py -3 -c "import secrets; print(secrets.token_urlsafe(24))"`, paste it at the `travel_app password:` prompt and keep it in your password manager until the backend is deployed. `ALTER ROLE` then sends it from the `pw` variable, so the password is never part of a typed SQL line. (`psql`'s `\password` command doesn't work on Neon: it sends a hash, and Neon only accepts the password itself, which it checks for strength.) Check the result while still in `psql`:

```sql
SELECT table_name, string_agg(privilege_type, ', ' ORDER BY privilege_type)
  FROM information_schema.role_table_grants WHERE grantee = 'travel_app' GROUP BY 1 ORDER BY 1;
SELECT rolsuper, rolcreaterole, rolcreatedb, pg_has_role('travel_app', 'neon_superuser', 'member')
  FROM pg_roles WHERE rolname = 'travel_app';
```

The first shows `articles`, `chunks` and `ingest_recipes` with `SELECT`, and `daily_usage` with `INSERT, SELECT, UPDATE`; the second `f | f | f | f`. `\q` leaves `psql`.

- `embed` empties the tables with `TRUNCATE` rather than dropping them, so reloads keep these grants.
- A later migration that adds a table the app reads needs its own `GRANT` to `travel_app` on Neon ([developer guide](development.md#adding-a-migration)).
- The app's URL is Neon's **pooled** URL with two parts swapped: the user name before the `:` becomes `travel_app`, and the password between the `:` and the `@` becomes `travel_app`'s. Keep the host (with `-pooler`), the database and the options after `?` as they are. It goes into AWS SSM when the backend is deployed.

### 5. Clean up

Remove the `DATABASE_URL` line from `backend/.env`, so `embed` can't reload Neon by mistake. Locally everything goes back to the Docker database.

### Limits on the free plan

- **Storage:** 1 GB per project. The guide takes about 185 MB; a reload briefly holds the old and the new copy, about 360 MB. Past the limit, writes (inserts, updates and deletes) fail until space is freed, but nothing is deleted. Neon shows the size under Monitoring.
- **Index build memory:** `embed` gives the index build 256 MB for its transaction (Neon's default is 64 MB on the smallest compute, and its limit is about 60% of the compute's memory, 1 GB at the smallest size). The index is about 85 MB, so the build fits in memory.
- **Compute:** 100 compute-hours a month, plenty for a 0.25 CU compute that sleeps when idle. Neon puts the database to sleep after 5 minutes without queries and wakes it on the next one, so the first question after a quiet spell takes a little longer.

## 9. The backend image: ECR

Terraform creates a private ECR repository, `travel-guide-backend`, where the backend's container image is stored ([ADR 0005](decisions/0005-serverless-deployment.md)). Terraform doesn't build or upload the image: `scripts/deploy_backend.py` does, and it also switches the Lambda to the new image (section 10). Each image is tagged with the first 12 characters of its git commit; a tag can never be reused, so a tag always names one build.

### Create it

Signed in, from `infra/`: `terraform plan` should show **2 to add, 0 to change, 0 to destroy** (the repository and its lifecycle policy) and `+ ecr_repository_url = (sensitive value)` under the outputs. Anything else: stop. Then `terraform apply`, and `terraform plan` once more: it should say **No changes**.

### Push an image

Signed in, with Docker Desktop running, from the repository root on an up-to-date `main`:

```powershell
$env:AWS_PROFILE = "[profile-name]"
py -3 -I scripts/deploy_backend.py --dry-run   # builds and checks the image, prints the push commands
py -3 -I scripts/deploy_backend.py             # builds, pushes and updates the Lambda
```

- The build is the same as CI's (`--pull`, `linux/amd64`), including the model check. The first one takes several minutes; later ones reuse Docker's cache, so a code-only change pushes a small layer.
- It refuses to run when `backend/` has uncommitted or untracked files, or git-ignored `.py`, `.sql` or `.toml` files under `backend/src` (a dry run only warns): the image would then hold code that isn't in the commit its tag names. Commit or remove them.
- If ECR already has the commit's image, it skips the build and push (and only updates the Lambda). That makes a rerun after a failure quick, and redeploying an older commit is: check it out, run the script.
- It prints `Image tag: [tag]`. Section 10's first `terraform apply` needs one.
- Once the API exists (section 11), every update is checked: `GET /api/health` (3 tries, 5 s apart), then `POST /api/warm` (3 tries, 10 s apart), which loads the model on the new copy so the first visitor doesn't wait for it. The address is read from the `api_url` output and never printed. Before section 11 the checks are skipped.
  - Health failing exits 1: the new image doesn't start, the function is stopped (section 11, "Stop it") or the throttle refused it. The message gives the logs command first and, if the new image is at fault, the commands to roll back to the tag the Lambda ran before (`git checkout [tag]`, the script, `git checkout main`).
  - Warm answering with an error (such as 503 `not_ready`) also exits 1; `not_ready` can be a setting (SSM parameter, Claude ids), which a rollback doesn't fix. A 404 means the commit has no `/api/warm`.
  - Warm getting no reply from the app in time (a timeout or a gateway error) only warns and exits 0, with no "Done": the first load may be slow. Check the logs and try the curl line it prints; a crash every time shows the same way, so look for `Runtime exited` or memory near the limit.
  - The checks prove the app starts and one copy is warm, not that Neon or Claude answer, nor that the next copy is warm.
- If the keep-warm ping is on, check it at least 15 minutes after the deploy (section 13 step 3): that log check is the only way a broken ping shows.
- The ECR login lasts while the script runs. It is saved in a throwaway Docker settings folder that the script deletes at the end, not in your own settings: Docker Desktop keeps logins in Windows Credential Manager, which refuses ECR's long password (`error storing credentials`). If the script is killed (for example the window is closed), delete any `deploy-backend-docker-*` folder in `%TEMP%`: it holds the login, valid for 12 hours. Output is masked; don't paste raw `aws` or `docker` output anywhere, as it holds the account id.
- Optional, the scan of an image's OS packages: `aws ecr describe-image-scan-findings --repository-name travel-guide-backend --image-id imageTag=[tag] --region [region] --query "imageScanFindings.findingSeverityCounts"`.

### Only the last 3 images are kept

ECR deletes all but the newest 3 images by push date, within a day of the fourth push (about 2 to 7 cents a month in storage). The running image can be the oldest of the three: after redeploying an older commit, or a commit that was already pushed. If a later push's Lambda update then fails and the running image expires, the app stops answering. Run the script again (on the commit you want live) and it recovers.

To see the newest pushed tag: `aws ecr describe-images --repository-name travel-guide-backend --region [region] --query "sort_by(imageDetails,&imagePushedAt)[-1].imageTags" --output text`. All kept tags: the same with `imageDetails[].imageTags`.

### If the build's model check fails

The build downloads the model and checks it against the embedding snapshot. Docker caches that step, so it downloads again only when the dependencies, the snapshot or the base image change (or on a machine without the cache). If the files on Hugging Face have changed by then, the build stops, possibly on a change that has nothing to do with the model: nothing is pushed, and the live app keeps running. Two ways on:

- **Ship code now, keep the current model:** take the model files from an image that is already pushed (one of the 3 kept tags, above):

  ```powershell
  py -3 -I scripts/deploy_backend.py --model-from [tag]
  ```

  The build reuses that image's model folder instead of downloading, and the check still runs against the snapshot. `--dry-run --model-from [tag]` tries it without pushing (it logs in to ECR to read the image). If the commit is already pushed, the flag isn't needed and the script says so.
- **Accept the new model files:** follow the [developer guide's embedding snapshot steps](development.md#ingest) (new snapshot, reload local and Neon), then deploy straight away.

## 10. The backend Lambda

Terraform creates the backend's Lambda function, the IAM role it runs as, its log group (kept 14 days) and the ECR permission that lets Lambda pull the image ([ADR 0005](decisions/0005-serverless-deployment.md)). The function signs in to Claude with its own role through workload identity federation, so there is no Anthropic key in AWS, and reads the pooled Neon URL from SSM on its first question ([ADR 0006](decisions/0006-terraform.md), [ADR 0015](decisions/0015-answer-endpoint.md)). Nothing here is public: section 11 adds the API Gateway address in front of it. Do the steps in order; every `aws` command names the region (`[region]`, the Neon database's region, as in `terraform.tfvars`).

### Before you start

- An image with the timing log lines is in ECR: on an up-to-date `main`, run `py -3 -I scripts/deploy_backend.py` (section 9) and note the `Image tag:` it prints.
- Signed in (`$env:AWS_PROFILE`, `aws sso login`), from the repository root unless a step says otherwise.

### 1. A Claude workspace with the $5 limit

The limit is the hard stop on Claude spending ([ADR 0008](decisions/0008-cost-and-abuse-guards.md)). Use a workspace of its own, not the default one: a default-workspace limit might not count all usage, and nothing else should share the app's $5.

1. In the Claude console, [Workspaces](https://platform.claude.com/settings/workspaces): **Create workspace**, for example `travel-guide`. Note its id (`wrkspc_…`, in the **ID** column).
2. [Spend limits](https://platform.claude.com/spending/spend-limits): under **Workspace limits** pick that workspace, **Set limit** next to **Monthly spend limit**, $5. Check it shows.

### 2. Outbound federation is on

The account-wide switch that lets roles ask STS for tokens meant for outside services. It is already on for this account; check, and note the issuer URL the console needs:

```powershell
aws iam get-outbound-web-identity-federation-info
```

It prints `JwtVendingEnabled` (should be `true`) and `IssuerIdentifier`, the issuer URL (`https://[id].tokens.sts.global.api.aws`). Only if it says `false`, or the command fails with `FeatureDisabled`: `aws iam enable-outbound-web-identity-federation`.

### 3. The Claude console: connect the workload

In the Claude console: **Workload identity** → **Connect workload** → **AWS**.

- **Issuer:** the URL from step 2.
- **Service account:** the wizard creates it: just name it, for example `travel-guide-lambda`. Afterwards check it is a member of the step 1 workspace ([Service accounts](https://platform.claude.com/keys/service-accounts)); if it isn't, **Add to workspace** (the docs don't say the wizard adds it).
- **Rule:** the subject is this exact role ARN, with no `*`: `arn:aws:iam::[account-id]:role/travel-guide-backend-lambda`. Your account id: `aws sts get-caller-identity --query Account --output text` (don't paste it anywhere else). The role needn't exist yet.
- **Audience:** `https://api.anthropic.com`.
- **Workspace:** the step 1 workspace only, not "all workspaces".
- **Scope:** `workspace:inference` (the wizard fills in `workspace:developer`: change it). **Token lifetime:** keep 600 s.

Note four ids for `terraform.tfvars`: the rule (`fdrl_…`), your organization (a UUID, under **Settings** → **Organization**), the service account (`svac_…`) and the workspace (`wrkspc_…`).

### 4. The database URL in SSM

The app's URL is the pooled `travel_app` URL from [section 8, step 4](#4-the-apps-role). It goes into SSM as an encrypted SecureString. It is typed at a hidden prompt, so it isn't shown or kept in your PowerShell history (it is briefly on the `aws` command line while it runs). First, on its own, the prompt:

```powershell
$secure = Read-Host "pooled travel_app URL" -AsSecureString
```

Paste the URL there and press Enter. Then store it, but only if it is the pooled `travel_app` URL (not the owner's or the direct one):

```powershell
$url = [System.Net.NetworkCredential]::new("", $secure).Password
if ($url -match '^postgres(ql)?://travel_app:[^@]+@[^/]*-pooler[^/]*/') {
  aws ssm put-parameter --name /travel-guide/database-url --type SecureString --value $url --tags Key=Project,Value=travel-rag-assistant --region [region] --query Version
} else { "Not the pooled travel_app URL: nothing stored" }
Remove-Variable url, secure
```

It prints `1` (the parameter's version).

**Changing the password later:** store the new URL first with the same two blocks, `--overwrite` instead of `--tags Key=Project,Value=travel-rag-assistant`; then run `ALTER ROLE` as in section 8 straight after. Each warm Lambda copy then fails one question (at the connection, so no daily place is spent) and reads the new URL on the next. If questions keep failing, change any setting in `terraform.tfvars` and apply: that replaces the copies.

### 5. Settings in terraform.tfvars

Add the new settings to `infra/terraform.tfvars` (the names and formats are in `terraform.tfvars.example`): `backend_image_tag` (the tag from "Before you start"; the newest pushed one is shown by section 9's `describe-images` command), `access_code`, and the four ids from step 3. `daily_question_cap` and `answer_model` are optional: leave them out for the app's defaults (200, Claude Haiku). `terraform plan` stops with a clear message if a value has the wrong format.

### 6. Create it

From `infra/`: `terraform plan` should show **5 to add, 0 to change, 0 to destroy**: the log group, the role, the role's policy, the ECR repository policy and the function, plus `+ lambda_function_name = "travel-guide-backend"` under the outputs. The image, the two policies and the environment's values (all but `DATABASE_URL_PARAMETER`) show as `(sensitive value)`, and the policies' content is reviewed in `infra/lambda.tf` and `infra/ecr.tf` instead. Anything else: stop. Plan and apply output can still name the account id (in ARNs after apply, for example): don't paste it anywhere. Then `terraform apply` (creating the function takes a minute), and `terraform plan` once more: **No changes**.

Then check the ECR permission holds only our statement (Lambda can add one of its own when the function is created; a second `plan` showing a change would mean it did):

```powershell
aws ecr get-repository-policy --repository-name travel-guide-backend --region [region] --query policyText --output text
```

One statement, `LambdaPullsTheBackendImage`. The output holds the account id: don't paste it.

### 7. Check the Claude side matches

Before the first question, so the $5 limit really guards what the function spends:

- The console's rule lists exactly one workspace, the step 1 one (not the default, not "all workspaces"), with scope `workspace:inference` and a 600 s token lifetime.
- Its id is the one the function uses (prints only that id): `aws lambda get-function-configuration --function-name travel-guide-backend --region [region] --query Environment.Variables.ANTHROPIC_WORKSPACE_ID --output text`
- That workspace's spend-limit page shows $5.
- The service account belongs to that workspace (and the default one, which every service account is in), no other.
- After the first question (step 8), its usage shows under that workspace.

Also note how many Lambda copies the account may run at once (new accounts often get 10): `aws lambda get-account-settings --region [region] --query AccountLimit.ConcurrentExecutions`.

### 8. Try it by invoking it directly

Nothing is public yet, so test by handing the function a request directly, shaped like the ones API Gateway will send. Write two request files (ASCII, so PowerShell adds no byte-order mark that breaks the JSON); put the access code from `terraform.tfvars` where it says (if it holds a `"` or `\`, put a `\` before each):

```powershell
@'
{"version":"2.0","routeKey":"$default","rawPath":"/api/health","rawQueryString":"","headers":{"host":"example.invalid"},"requestContext":{"http":{"method":"GET","path":"/api/health","protocol":"HTTP/1.1","sourceIp":"127.0.0.1","userAgent":"invoke-test"},"routeKey":"$default","stage":"$default","requestId":"test-1","timeEpoch":0},"isBase64Encoded":false}
'@ | Set-Content -Encoding ascii "$env:TEMP\health.json"
@'
{"version":"2.0","routeKey":"$default","rawPath":"/api/answer","rawQueryString":"","headers":{"host":"example.invalid","content-type":"application/json","x-access-code":"[access-code]"},"requestContext":{"http":{"method":"POST","path":"/api/answer","protocol":"HTTP/1.1","sourceIp":"127.0.0.1","userAgent":"invoke-test"},"routeKey":"$default","stage":"$default","requestId":"test-2","timeEpoch":0},"body":"{\"question\":\"What is there to do in Halifax?\"}","isBase64Encoded":false}
'@ | Set-Content -Encoding ascii "$env:TEMP\question.json"
```

Then, one at a time:

```powershell
aws lambda invoke --function-name travel-guide-backend --payload "fileb://$env:TEMP\health.json" --region [region] "$env:TEMP\health-out.json"; Get-Content "$env:TEMP\health-out.json"
aws lambda invoke --function-name travel-guide-backend --payload "fileb://$env:TEMP\question.json" --region [region] "$env:TEMP\answer-out.json"; Get-Content "$env:TEMP\answer-out.json"
```

- Each command first prints `"StatusCode": 200`: that is Lambda saying it ran the function, not the app's answer. The app's status is `"statusCode"` inside the output file, printed after it.
- The first prints `"statusCode":200` with `{\"status\":\"ok\"}` in the body. The first call after a deploy is a cold start and takes longer.
- The second prints `"statusCode":200` with an answer and citations in the body. A 503 or 500 says which part isn't ready (503 `database_unavailable`: SSM or Neon; 503 `upstream_unavailable` or 500 `server_error`: the Claude sign-in or Claude; see the logs).
- The logs (errors, timings and the zone ID only): `aws logs tail /aws/lambda/travel-guide-backend --since 10m --region [region]`. A sign-in refused by AWS shows `sts token failed: AccessDenied`. The question file's `"timeEpoch":0` makes it log `timings: before_app_ms=-`, as expected for a hand-written request; the health file logs no such line.
- If the invoke itself is rejected (the adapter doesn't accept the hand-written request), skip this test: section 11 tests through API Gateway with curl.
- Delete the files after: `Remove-Item "$env:TEMP\health.json", "$env:TEMP\question.json", "$env:TEMP\health-out.json", "$env:TEMP\answer-out.json"` (the question file holds the access code).

### From now on

- `scripts/deploy_backend.py` now also points the function at each image it pushes and waits for the update, and after section 11 checks `/api/health`, then warms with `/api/warm` (section 9).
- A changed setting (`terraform.tfvars`) needs `terraform apply`, which keeps the running code.
- A copy that has seen the daily cap full keeps refusing without the database until midnight UTC ([ADR 0008](decisions/0008-cost-and-abuse-guards.md)). After resetting or lowering `daily_usage` by hand in Neon, replace the copies (a deploy, or a settings change and apply) or wait for midnight.
- `backend_image_tag` is only used when the function is created. Before anything recreates it (a `-replace`, or a destroy and apply), set it to the newest pushed tag (section 9): ECR keeps only 3, and an old tag may be gone or deploy old code.
- A function idle for weeks goes **Inactive**: the first request after that fails while Lambda fetches the image again; a retry a little later works. The keep-warm ping (section 13) prevents this while it is on and the function isn't stopped.
- Don't paste the output of `aws lambda get-function-configuration` without a `--query`: it lists the environment, the access code and ids among it.

## 11. The API address

Terraform creates an API Gateway HTTP API in front of the Lambda: the backend's public address (`infra/api.tf`, [ADR 0005](decisions/0005-serverless-deployment.md)). It passes every request to the function unchanged and throttles all visitors together to **1 request a second, with bursts of up to 5**; the rest get a 429 ([ADR 0008](decisions/0008-cost-and-abuse-guards.md)). The access code and the daily cap still apply. The address is the `api_url` output, marked sensitive so it isn't printed after every apply. Section 14 puts it behind the site's CloudFront at `/api/*`; this direct address stays reachable too, with the same guards. At this traffic it costs nothing (about $1 per million requests).

### Before you start

- Section 10 is done and the direct invoke answered a question.
- Signed in (`$env:AWS_PROFILE`, `aws sso login`), in `infra/`.

### 1. Create it

`terraform plan` should show **5 to add, 0 to change, 0 to destroy**: `aws_apigatewayv2_api.backend`, `aws_apigatewayv2_integration.backend`, `aws_apigatewayv2_route.backend`, `aws_apigatewayv2_stage.default` and `aws_lambda_permission.api`, plus `+ api_url = (sensitive value)` under the outputs. Anything else: stop. Then `terraform apply`, and `terraform plan` once more: **No changes**. Don't paste plan or apply output from now on: the `[id=...]` on the API's lines is most of its address.

Put the address in a variable for the next steps, without printing it (don't paste it anywhere: it's the backend's direct address):

```powershell
$api = terraform output -raw api_url
$apiId = ([uri]$api).Host.Split('.')[0]
```

### 2. Try it with curl

`curl.exe`, not `curl` (in older PowerShell that is a different command). Write the question to a file first, so PowerShell doesn't mangle the JSON's quotes:

```powershell
'{"question":"What is there to do in Halifax?"}' | Set-Content -Encoding ascii "$env:TEMP\question.json"
```

and read the access code (from `terraform.tfvars`) at a prompt, so it stays out of your PowerShell history:

```powershell
$code = Read-Host "access code"
```

Then, one at a time:

```powershell
curl.exe -s -i "$api/api/health"
curl.exe -s -i -X POST "$api/api/answer" -H "content-type: application/json" -H "x-access-code: wrong" --data-binary "@$env:TEMP\question.json"
curl.exe -s -i -X POST "$api/api/answer" -H "content-type: application/json" -H "x-access-code: $code" --data-binary "@$env:TEMP\question.json"
```

- Health: `200` and `{"status":"ok"}`. The first call after a deploy or a quiet spell starts a new copy and is slow; if it fails with a 5xx and a short `{"message":...}` from API Gateway, try again.
- Wrong code: `401` with `"code":"access_denied"`, from the app.
- The right code: `200` with an answer and citations. It spends one of the day's questions. A 503 on the first question: run it once more, as a new copy loads the model on its first question and can run out of time. A body with only `{"message":...}` comes from API Gateway; one with a `"code"` comes from the app and says which part isn't ready (section 10 step 8). The logs: `aws logs tail /aws/lambda/travel-guide-backend --since 10m --region [region]`.

### 3. Check the throttle (required)

The throttle is what bounds a flood's cost, so check it before anyone has the address. Its settings:

```powershell
aws apigatewayv2 get-stage --api-id $apiId --stage-name '$default' --region [region] --query DefaultRouteSettings
```

`ThrottlingRateLimit` 1.0 and `ThrottlingBurstLimit` 5. Then 40 health calls at once (after a pause of 10 s, so the bucket is full), counting the status codes:

```powershell
curl.exe -s -Z --parallel-max 40 -o "$env:TEMP\burst-#1.txt" -w "%{http_code}`n" "$api/api/health?n=[1-40]" | Group-Object | Select-Object Name, Count
Remove-Item "$env:TEMP\burst-*.txt", "$env:TEMP\question.json"; Remove-Variable code
```

Expect mostly `429` and only a few `200` (about 5 or 6; AWS applies the limit best-effort, so somewhat more can pass). All `200`: the throttle isn't working; stop the API (below) and look at `infra/api.tf`.

### Stop it

To stop the backend at once (a flood, or a Claude bill climbing), stop the function from running:

```powershell
aws lambda put-function-concurrency --function-name travel-guide-backend --reserved-concurrent-executions 0 --region [region]
```

Every request then fails fast with a 5xx from API Gateway; no Lambda, Neon or Claude work happens. Try it once now: run it, check `curl.exe -s -i "$api/api/health"` no longer gives 200, then undo it:

```powershell
aws lambda delete-function-concurrency --function-name travel-guide-backend --region [region]
```

and check health gives 200 again (the first call may be slow).

- A `terraform apply` while it is stopped lifts the stop (`plan` shows the function's reserved concurrency changing back). Don't apply until you mean to restart it.
- While it is stopped, the keep-warm pings (section 13) are dropped, not queued or retried; they resume by themselves when you undo it.
- It doesn't stop API Gateway counting, and maybe billing, the requests themselves (about $1 per million; ADR 0008). If a flood keeps going for days, the last resort is deleting the API: `aws apigatewayv2 delete-api --api-id $apiId --region [region]`. `terraform apply` creates it again, at a new address, and points the site's `/api/*` at it; until that apply, questions through the site fail.
- It doesn't stop requests reaching the site's `/api/*` (section 14); to stop those too, disable the distribution (section 6, "Stop it"), which takes the site down.
- The $5 AWS Budgets alert only emails, and can lag hours behind the spending.

### From now on

- The address changes only if the API is replaced (deleted, or a change that recreates it); `terraform output -raw api_url` always gives the current one, and the same apply re-points the site's `/api/*`.
- The throttle's numbers live in `infra/api.tf`; changing them is a plan and apply.

## 12. The warm route

`POST /api/warm` does a new copy's one-time setup (loading the model, the SSM read, the Claude client) without calling Claude or Neon ([ADR 0005](decisions/0005-serverless-deployment.md)); it needs no access code ([ADR 0008](decisions/0008-cost-and-abuse-guards.md)). Events that aren't HTTP requests, such as a direct invoke or the keep-warm ping (section 13), reach it through the Lambda Web Adapter. Check both ways once, after the first image with it is deployed (`py -3 -I scripts/deploy_backend.py`, section 9).

### 1. A direct invoke

Write the ping's event to a file (ASCII, no byte-order mark), invoke, and print the output:

```powershell
'{"source":"keep-warm"}' | Set-Content -Encoding ascii "$env:TEMP\keep-warm.json"
```

```powershell
aws lambda invoke --function-name travel-guide-backend --payload "fileb://$env:TEMP\keep-warm.json" --region [region] "$env:TEMP\warm-out.json"; Get-Content "$env:TEMP\warm-out.json"
```

- Passing means the output file holds `{"status":"ok"}` **and** the logs show the three warm lines below. The `"StatusCode": 200` printed first is only Lambda saying it ran the function: it proves nothing about the app, and the adapter doesn't pass the app's status code back for these events.
- The logs: `aws logs tail /aws/lambda/travel-guide-backend --since 10m --region [region] | Select-String "warm|zone lookup|ssm read"`. Expect `warm: zone=use2-az…` (the data centre's ID), `warm: load_ms=N` (about 1,000 on a new copy, 0 after) and `warm: embed_ms=N`.
- `zone=-` doesn't fail the warm-up. With a `zone lookup failed: …` line (a status code or error class), the metadata endpoint didn't answer; that line appears only on a copy's first call, so later calls on the same copy show `zone=-` alone. On the very first call with no failure line, Lambda didn't set the endpoint's variables.
- `warm failed at <step>: <Class>` names the step that failed: `model`, `database_url` (SSM; an `ssm read failed: <code>` line just before gives AWS's error code) or `claude` (building the client; nothing is sent).
- A direct invoke shows no `before_app_ms` line: it doesn't come through the gateway.
- Once the keep-warm ping is on (section 13), the logs also hold its warm lines every 5 minutes; yours is the set just after your invoke.
- Delete the files after: `Remove-Item "$env:TEMP\keep-warm.json", "$env:TEMP\warm-out.json"`.

### 2. Through the API

From the repository root:

```powershell
$api = terraform -chdir=infra output -raw api_url
```

```powershell
curl.exe -sS -i -X POST "$api/api/warm"
```

It answers `200` with `{"status":"ok"}`, and the logs show the warm lines again (`load_ms=0` on the same copy). A `404` means the deployed image is older than the route. From then on `scripts/deploy_backend.py` makes this call itself after every update (section 9).

Through the API the logs also show `warm: before_app_ms=N` first: the time from the gateway to the app, by the gateway's clock. Passing is a number (a small negative one is clock drift and counts). No line: first check the deployed image includes this change (an older one with the warm route answers `200` and logs none); if it does, the adapter passed no request context. `before_app_ms=-`: the context has no usable time, so its shape may have changed. Tell Claude in either case. Then check that a visitor can't forge it. The adapter should replace the header with its own:

```powershell
curl.exe -sS -i --max-time 40 -X POST -H "content-length: 0" -H "x-amzn-request-context: x" "$api/api/warm"
```

It answers `200`. In the logs, a normal `warm: before_app_ms=N` means the adapter replaced the forged header; `before_app_ms=-` means it reached the app, so tell Claude (the number is only a log line: nothing else reads it).

### 3. The warmdb route

`POST /api/warmdb` needs the access code: it does the same setup, then reads today's question count from Neon and signs in to Claude, without taking a cap place or sending a message ([ADR 0005](decisions/0005-serverless-deployment.md)). Check it once, after the first image with it is deployed, with `$api` set as above. A wrong code first:

```powershell
curl.exe -sS -i -X POST -H "content-length: 0" -H "X-Access-Code: wrong" "$api/api/warmdb"
```

It answers `401` with `access_denied`. Then the README's code:

```powershell
curl.exe -sS -i -X POST -H "content-length: 0" -H "X-Access-Code: poutine-and-beavertails" "$api/api/warmdb"
```

- It answers `200` with `{"status":"ok"}` (a `404` means the image is older than the route).
- The logs: `aws logs tail /aws/lambda/travel-guide-backend --since 10m --region [region] | Select-String "warmdb|sts token|Status:"`. Expect `warmdb: before_app_ms=N`, `warmdb: zone=…`, `warmdb: load_ms=N`, `warmdb: embed_ms=N`, `warmdb: connect_ms=N` and `warmdb: signin_ms=N`. On a copy without a fresh token an `sts token ms=N` line comes just before `warmdb: signin_ms`.
- Passing needs the `warmdb: signin_ms` line. A 200 with `warmdb: signin skipped elapsed_ms=N` instead means the request ran too long to sign in: run the same curl again (the copy is warm now) and tell Claude if it skips again.
- `429` with `daily_limit` means today's cap is full; it works again after midnight UTC.
- A `503` or `500` gives its code: `database_unavailable` (SSM or Neon), `not_ready` (a setup step; `warmdb failed at <step>: <Class>`), `not_configured` (a missing setting), `upstream_unavailable` or `server_error` (the sign-in; the log line names the error class). Tell Claude.
- No log line holds the access code.

## 13. The keep-warm ping

Every 5 minutes EventBridge Scheduler invokes the function directly with `{"source":"keep-warm"}`, which reaches `POST /api/warm` (section 12): one copy stays loaded between visitors, so the first visitor after a quiet spell usually lands on a warm copy ([ADR 0005](decisions/0005-serverless-deployment.md)). It keeps one copy, not two, and a copy AWS recycles is replaced by the next ping, not before. It costs about $0 (about 8,900 pings a month, inside the Scheduler and Lambda free tiers). `infra/keep_warm.tf` holds it.

### 1. Create it

From `infra/`, `terraform plan` should show **5 to add, 0 to change, 0 to destroy**: `aws_scheduler_schedule_group.keep_warm` (`travel-guide`), `aws_iam_role.keep_warm` and `aws_iam_role_policy.keep_warm` (`travel-guide-keep-warm`), `aws_lambda_function_event_invoke_config.backend` and `aws_scheduler_schedule.keep_warm`. Values holding the account id show as sensitive or known after apply. Anything else: stop and ask. Then `terraform apply`, and `terraform plan` again: **No changes**.

### 2. Check the settings took

Keep the `--query`: the full output holds ARNs with the account id.

```powershell
aws scheduler get-schedule --name travel-guide-keep-warm --group-name travel-guide --region [region] --query "[State,ScheduleExpression,Target.RetryPolicy,Target.Input]"
```

```powershell
aws lambda get-function-event-invoke-config --function-name travel-guide-backend --region [region] --query "[MaximumRetryAttempts,MaximumEventAgeInSeconds]"
```

Expect `ENABLED`, `rate(5 minutes)`, retries 0 and age 60, the input `{"source":"keep-warm"}`; then `0` and `60`.

### 3. Check the pings arrive

A broken ping is silent: Lambda and Scheduler count the invoke as a success whatever the app answers. Check after the apply, and again after each deploy. Wait at least 15 minutes after a deploy or any manual warm call (section 12), then:

```powershell
aws logs tail /aws/lambda/travel-guide-backend --since 15m --region [region] | Select-String "warm|REPORT|Status:"
```

- Count only the warm sets with **no** `warm: before_app_ms` line: pings are direct invokes, so they have none (the deploy script and the section 12 curl do). Every line holds the logger name `travel_guide.api.warm:`, so read the message after it: lines whose message starts `warmdb:` are visitors' warm-ups (section 12, step 3), not pings; leave them out. Expect about 3 (at least 2), about 5 minutes apart, mostly `load_ms=0`, and no `warm failed` or `Status:`.
- REPORT lines but no warm lines: the event isn't reaching the route (check the image's `AWS_LWA_PASS_THROUGH_PATH`).
- Nothing at all: Scheduler isn't invoking. Read its metrics for the last 30 minutes:

```powershell
$end = [DateTime]::UtcNow; $start = $end.AddMinutes(-30)
"InvocationAttemptCount","TargetErrorCount","InvocationDroppedCount" | ForEach-Object { aws cloudwatch get-metric-statistics --namespace AWS/Scheduler --metric-name $_ --dimensions Name=ScheduleGroup,Value=travel-guide --start-time ($start.ToString("s") + "Z") --end-time ($end.ToString("s") + "Z") --period 1800 --statistics Sum --region [region] --query "[Label,Datapoints[0].Sum]" }
```

  No attempts: the schedule is off or missing. Attempts with target errors or drops: the role or its policy (section 1's resources).

### 4. Ping or question?

Lambda's `START`, `END` and `REPORT` lines don't name the route. One copy handles one request at a time, so everything between a `START` and its `REPORT` in the same log stream (the name before each line in `aws logs tail`) belongs to one request: `timings:` or `answer:` lines mean a question; `warm:` lines without `before_app_ms` mean a ping; `warmdb:` lines mean a visitor's warm-up (section 12, step 3). An `INIT_REPORT` (a new copy failing to start) comes before the `START`, so read the stream around it.

### Turn it off

Set `keep_warm_enabled = false` in `terraform.tfvars`; `plan` shows **1 to change** (the schedule's state), then apply. Set it back to turn it on. This pauses the ping; it isn't a way to stop the backend (section 11, "Stop it").

## 14. The API through the site

CloudFront sends `/api/*` on the site's own address to the API (section 11), path unchanged and never cached, so the page and its questions share one address and need no CORS (`infra/cdn.tf`, [ADR 0005](decisions/0005-serverless-deployment.md)). It forwards only `Content-Type` and `X-Access-Code`, no cookies and no query strings, and waits 35 s for an answer, so API Gateway's own 30 s limit always answers first. The direct API address keeps working, with the same access code, throttle and cap. It costs about $0 at this traffic.

### 1. Create it

- The function isn't stopped on purpose: an apply lifts a stop (section 11).
- The live page is a build of current `main`; if not, run `py -3 -I scripts/deploy_site.py` first (section 6).

From `infra/`, `terraform plan` should show **1 to add, 2 to change, 0 to destroy**:

- add `aws_cloudfront_origin_request_policy.api`
- change `aws_cloudfront_distribution.site` in place: one more `origin` (`api`) and one `ordered_cache_behavior` (`/api/*`)
- change `aws_s3_bucket_policy.site` in place, its `policy` shown as known after apply (it reads the distribution's ARN; it comes out the same)

Any `-/+` or anything else: stop and ask. Don't paste the output: the new origin's domain is the API's address. Then `terraform apply` (5 to 15 minutes while CloudFront deploys; the site stays up), and `terraform plan` again: **No changes**.

### 2. Check it

From the repository root, write `question.json` and read `$code` as in section 11 step 2, then:

```powershell
$site = terraform -chdir=infra output -raw site_url
```

One at a time:

```powershell
curl.exe -s -i "$site/api/health"
curl.exe -s -i -X POST -H "content-length: 0" "$site/api/warm"
curl.exe -s -i "$site/api/nothing-here" "$site/api/nothing-here"
curl.exe -s -i -X POST "$site/api/answer" -H "content-type: application/json" -H "x-access-code: wrong" --data-binary "@$env:TEMP\question.json"
curl.exe -s -i -X POST "$site/api/answer" -H "content-type: application/json" -H "x-access-code: $code" --data-binary "@$env:TEMP\question.json"
curl.exe -s -i "http://[site-domain]/api/health"
```

- Health: `200` and `{"status":"ok"}`, with `x-cache: Miss from cloudfront`, `strict-transport-security` and `content-security-policy`.
- Warm: `200`; run it twice. The logs (section 12) show a new set of warm lines each time, with `warm: before_app_ms=N`.
- `nothing-here`, twice in one command (the same connection, so the same edge): both the app's `404`, with different `apigw-requestid` values, so CloudFront didn't hold the error. The same id twice: tell Claude, so ADR 0005 can say GET errors may be held a few seconds (the page only POSTs, so visitors aren't affected).
- Wrong code: `401` with `"code":"access_denied"` as JSON, not an HTML page.
- The right code: `200` with an answer and citations. It spends one of the day's questions.
- `http://`: `403`. The API path never redirects, so a code is never sent in clear.

In a browser, on a computer and on a phone: open the site, enter the code printed in the README (so you know it matches `terraform.tfvars`), ask a question and then a follow-up, and try a wrong code once. The developer tools' Console shows no "Refused to…" messages. That's two more of the day's questions.

### 3. Check the throttle through the site

After a pause of 10 s, 40 health calls at once:

```powershell
curl.exe -s -Z --parallel-max 40 -o "$env:TEMP\burst-#1.txt" -w "%{http_code}`n" "$site/api/health?n=[1-40]" | Group-Object | Select-Object Name, Count
Remove-Item "$env:TEMP\burst-*.txt", "$env:TEMP\question.json"; Remove-Variable code
```

Expect mostly `429` (API Gateway's `{"message":"Too Many Requests"}`) and a few `200`. CloudFront spreads the calls over its own connections, so the split can differ from section 11's. If it's mostly or all `200`, set `$api = terraform -chdir=infra output -raw api_url` and run section 11 step 3's direct burst before stopping anything: 429s there mean the throttle works.

Finally, `$site` still loads the page and `$site/nothing-here` still answers 403.

### Undo

Delete the `api` origin, the `/api/*` behaviour and `aws_cloudfront_origin_request_policy.api` from `infra/cdn.tf`, and apply. Nothing holds data.

## 15. The page's code check

After Continue, the page sends the code once to `POST /api/warmdb` (section 12, step 3) and shows "Checking code…" under the question box until it answers ([ADR 0017](decisions/0017-chat-page-rendering-and-state.md)). The box stays usable; a question sent meanwhile waits for the check, at most 20 s. Check it once, after `py -3 -I scripts/deploy_site.py` (section 6) with a backend that has the route (section 12, step 3 passed).

In a browser, with the developer tools' Network tab open:

1. Enter the code from the README and Continue. One `POST /api/warmdb` answers `200`; "Checking code…" shows, then goes.
2. Ask a question: one `POST /api/answer`, answered as before.
3. Reload, enter a wrong code and Continue without typing: the code field comes back focused with "That access code didn't work", and no `POST /api/answer` is sent.
4. Set the Network tab's throttling to a slow profile (a warm guide refuses a wrong code faster than you can type), reload, enter a wrong code, Continue and start typing at once: when the check answers `401`, the cursor stays in the question box, the code field comes back under it, and Send stays off until a good code.
5. Set the throttling to 3G (about 2 s of latency per request; "Slow 3G" in older Chrome), reload, enter the README code, Continue and send a question at once: "Waking up the guide…" shows under "Looking through the guide…" and goes when the question is sent. Set the throttling back after.

The logs (section 12) show a `warmdb:` set for each Continue; it takes no place in the daily cap. Steps 2 and 5 each use one of the day's questions.
