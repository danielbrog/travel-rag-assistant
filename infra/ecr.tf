# The private registry for the backend's Lambda image. scripts/deploy_backend.py builds the
# image and pushes it here (docs/deployment.md section 9); Terraform only owns the repository.
resource "aws_ecr_repository" "backend" {
  # The script and slice 12d refer to this name. Changing it replaces the repository and,
  # with force_delete, deletes its images.
  name = "travel-guide-backend"

  # Each image is tagged with its git commit; a tag can never be pointed at other content.
  image_tag_mutability = "IMMUTABLE"

  # Images are rebuilt from git, so Terraform may delete a repository that still holds some.
  force_delete = true

  # Basic scanning: free, lists known CVEs in OS packages. AWS is moving this setting to the
  # registry level; switch to aws_ecr_registry_scanning_configuration if this block stops working.
  image_scanning_configuration {
    scan_on_push = true
  }

  # Encryption is the free default (AES256); it can't be changed after creation.
}

# Keep the newest 3 images by push date. Expiry runs within 24 hours. The running image can be
# the oldest (after a rollback or redeploying a pushed commit): if it expires, the Lambda fails
# every request until deploy_backend.py runs again.
resource "aws_ecr_lifecycle_policy" "backend" {
  repository = aws_ecr_repository.backend.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 3 images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 3
      }
      action = { type = "expire" }
    }]
  })
}

# Lets Lambda pull this function's image, now and when it fetches it again later (after weeks
# idle, for example). Lambda can add a statement of its own when the function is created; owning
# it here keeps it reviewed and limited to this function. ArnLike with a trailing * as AWS's
# example does; the account holds only this app.
resource "aws_ecr_repository_policy" "backend" {
  repository = aws_ecr_repository.backend.name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "LambdaPullsTheBackendImage"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
      Condition = { ArnLike = { "aws:sourceArn" = "${local.backend_function_arn}*" } }
    }]
  })
}
