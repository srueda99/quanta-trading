provider "aws" {
  region = var.region
}

terraform {
  backend "s3" {
    bucket       = "srueda-private-content"
    key          = "trading-bot/terraform.tfstate"
    region       = "us-east-2"
    use_lockfile = true
    encrypt      = true
  }
}