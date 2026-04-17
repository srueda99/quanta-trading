# --- ECR ---

variable "bot_names" {
  type    = list(string)
  default = ["stocks", "crypto"]
}

resource "aws_ecr_repository" "quanta_repos" {
  for_each             = toset(var.bot_names)
  name                 = "quanta-${each.value}"
  image_tag_mutability = "MUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

# --- LIFECYCLE POLICY ---

resource "aws_ecr_lifecycle_policy" "cleanup_policy" {
  for_each   = aws_ecr_repository.quanta_repos
  repository = each.value.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep last 3 images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 3
      }
      action = { type = "expire" }
    }]
  })
}
