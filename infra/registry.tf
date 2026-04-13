# --- ECR ---

resource "aws_ecr_repository" "bot_image" {
  name                 = "quanta-bot"
  image_tag_mutability = "MUTABLE"
  force_delete         = true
  image_scanning_configuration {
    scan_on_push = true
  }
}

# --- LIFECYCLE POLICY ---

resource "aws_ecr_lifecycle_policy" "repo_cleanup" {
  repository = aws_ecr_repository.bot_image.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keeps only the last 3 images to save space"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 3
      }
      action = {
        type = "expire"
      }
    }]
  })
}
