terraform {
  # S3-native state locking (use_lockfile) is stable from 1.11 (experimental in 1.10).
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0" # any 6.x; .terraform.lock.hcl pins the exact version
    }
  }

  # A partial backend: bucket and region are personal, so they come from the git-ignored
  # s3.tfbackend at `terraform init "-backend-config=s3.tfbackend"` (see s3.tfbackend.example).
  backend "s3" {
    key          = "travel-guide/terraform.tfstate"
    encrypt      = true
    use_lockfile = true
  }
}
