provider "aws" {
  region = var.region
}

provider "aws" {
  alias  = "ohio"
  region = "us-east-2"
}

terraform {
  backend "s3" {
    bucket       = "srueda-private-content"
    key          = "quanta-bot/terraform.tfstate"
    region       = "us-east-2"
    use_lockfile = true
    encrypt      = true
  }
}