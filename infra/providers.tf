# Credentials come from AWS_PROFILE (docs/deployment.md); no profile or account id in code.
provider "aws" {
  region = var.aws_region

  # Tags every resource this provider creates, so none can be forgotten.
  default_tags {
    tags = {
      Project   = "travel-rag-assistant"
      ManagedBy = "terraform"
    }
  }
}
