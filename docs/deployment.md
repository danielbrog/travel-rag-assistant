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
- `terraform.tfvars`: the app's `[region]` and the email that receives the budget alerts.

Sign in and check the account as in section 3, then:

```powershell
cd infra
Copy-Item s3.tfbackend.example s3.tfbackend           # fill in [state-bucket-name] and [region]
Copy-Item terraform.tfvars.example terraform.tfvars   # fill in [region] and your email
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
