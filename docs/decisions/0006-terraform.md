# 0006. Terraform for infrastructure

- Status: Accepted
- Date: 2026-12-10
- Amended: 2026-12-18 (partial backend configuration)

## Context

The AWS resources in [0005](0005-serverless-deployment.md) should be reproducible, reviewable and easy to tear down, rather than created by hand in the console.

## Decision

Manage AWS infrastructure with Terraform in `infra/`:

- S3 + CloudFront, ECR, Lambda, API Gateway (with throttling), IAM roles and the budget alert.
- Every change is reviewed with `terraform plan` before `terraform apply`, which the project owner runs.
- Docker images are built and pushed outside Terraform: by a script the owner runs at first, by GitHub Actions after launch.
- **State lives in an S3 backend from the start,** in a bucket created by hand once, with versioning on so a damaged state can be rolled back and S3-native locking so two runs can't collide. It is never committed.
- Neon is configured by hand at first.
- **Secrets** (Anthropic API key, database URL) are created by hand in SSM Parameter Store as SecureStrings (free standard tier). Terraform passes only their names to Lambda and grants it read access to exactly those parameters; Lambda reads them at startup.

## Alternatives considered

- **AWS SAM:** the simplest for Lambda-only apps, but AWS-specific and narrower in scope.
- **Local state:** no setup, but the only record of what Terraform created would sit on one machine.
- **AWS CDK (Python):** infrastructure in the same language as the backend, but AWS-specific.

## Consequences

- One declarative tool covers every AWS resource, and the same approach carries over to other clouds.
- `terraform plan` gives a reviewable diff for infrastructure, like a PR for code.
- Secret values never appear in Terraform code, variables or state. State and `*.tfvars` still stay out of git, since state holds resource details; variables are documented in `terraform.tfvars.example`.

## Amendment (2026-12-18)

The state bucket's name and region are personal values, so they stay out of the repository: the `backend "s3"` block in `infra/versions.tf` holds only the key, encryption and locking, and the bucket and region come from a git-ignored `infra/s3.tfbackend` passed at `terraform init -backend-config=s3.tfbackend` (a backend block can't read variables). The region the app runs in is likewise a variable set in the git-ignored `terraform.tfvars`. The committed `*.example` files show the shape, and the secret scan flags the real bucket name if it is ever added to a committed file.
