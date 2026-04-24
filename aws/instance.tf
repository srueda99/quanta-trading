# --- KEY PAIR ---

resource "aws_key_pair" "quanta_key_pair" {
  key_name   = "quanta-bot-key"
  public_key = file("${path.module}/elements/quanta-bot-key.pub")
}

# --- IAM ROLES ---

resource "aws_iam_role" "ec2_ssm_role" {
  name = "quanta_ec2_ssm_role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm_attach" {
  role       = aws_iam_role.ec2_ssm_role.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy_attachment" "ecr_readonly_attach" {
  role       = aws_iam_role.ec2_ssm_role.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
}

resource "aws_iam_instance_profile" "ec2_ssm_profile" {
  name = "quanta_ec2_ssm_profile"
  role = aws_iam_role.ec2_ssm_role.name
}

resource "aws_iam_role_policy" "ec2_s3_readonly" {
  name = "quanta_ec2_s3_readonly"
  role = aws_iam_role.ec2_ssm_role.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = ["s3:GetObject", "s3:ListBucket", "s3:PutObject"]
        Resource = [
          "arn:aws:s3:::${var.s3_bucket_name}/*",
          "arn:aws:s3:::${var.s3_bucket_name}"
        ]
      }
    ]
  })
}

# --- INSTANCE ---

resource "aws_instance" "quanta_server" {
  ami                         = var.ami_id
  instance_type               = "t3.micro"
  key_name                    = aws_key_pair.quanta_key_pair.key_name
  iam_instance_profile        = aws_iam_instance_profile.ec2_ssm_profile.name
  subnet_id                   = aws_subnet.priv_subnet_1.id
  vpc_security_group_ids      = [aws_security_group.default_sg.id]
  associate_public_ip_address = false
  user_data                   = file("${path.module}/elements/setup.sh")
  instance_market_options {
    market_type = "spot"
    spot_options {
      max_price                      = "0.0104"
      spot_instance_type             = "persistent"
      instance_interruption_behavior = "stop"
    }
  }
  root_block_device {
    volume_size = 15
    volume_type = "gp3"
  }
  lifecycle {
    ignore_changes = [ami]
  }
  tags = {
    "Name"    = "Quanta King"
    "Project" = "trading-bot"
  }
}
