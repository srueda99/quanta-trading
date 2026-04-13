variable "region" {
  type    = string
  default = "us-east-1"
}

variable "vpc_cidr" {
  type    = string
  default = "10.11.0.0/16"
}

variable "priv_subnet_1_cidr" {
  type    = string
  default = "10.11.1.0/24"
}

variable "priv_subnet_2_cidr" {
  type    = string
  default = "10.11.2.0/24"
}

variable "pub_subnet_1_cidr" {
  type    = string
  default = "10.11.3.0/24"
}

variable "pub_subnet_2_cidr" {
  type    = string
  default = "10.11.4.0/24"
}

variable "ami_id" {
  type    = string
  default = "ami-07062e2a343acc423"
}

variable "s3_bucket_name" {
  type = string
}