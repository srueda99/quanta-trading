# --- SCHEDULER ZIP ---

data "archive_file" "lambda_zip" {
  type        = "zip"
  source_file = "${path.module}/elements/scheduler.py"
  output_path = "${path.module}/elements/scheduler.zip"
}

# --- IAM ROLES ---

resource "aws_iam_role" "lambda_scheduler_role" {
  name = "quanta_lambda_scheduler_role"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action    = "sts:AssumeRole"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_iam_policy" "lambda_ec2_policy" {
  name        = "quanta_lambda_ec2_policy"
  description = "Allows Lambda to start and stop EC2"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ec2:StartInstances",
          "ec2:StopInstances",
          "ec2:DescribeInstances"
        ]
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "arn:aws:logs:*:*:*"
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "lambda_attach" {
  role       = aws_iam_role.lambda_scheduler_role.name
  policy_arn = aws_iam_policy.lambda_ec2_policy.arn
}

# --- LAMBDA ---

resource "aws_lambda_function" "ec2_scheduler" {
  filename         = data.archive_file.lambda_zip.output_path
  function_name    = "quanta_ec2_scheduler"
  role             = aws_iam_role.lambda_scheduler_role.arn
  handler          = "scheduler.lambda_handler"
  runtime          = "python3.10"
  source_code_hash = data.archive_file.lambda_zip.output_base64sha256
  timeout          = 15
  environment {
    variables = {
      INSTANCE_ID = aws_instance.quanta_server.id
    }
  }
}

# --- EVENTBRIDGE ---

resource "aws_cloudwatch_event_rule" "start_ec2_rule" {
  name                = "quanta_start_ec2_rule"
  description         = "Starts the EC2 on Monday morning"
  schedule_expression = "cron(0 5 ? * MON *)"
}

resource "aws_cloudwatch_event_target" "start_ec2_target" {
  rule      = aws_cloudwatch_event_rule.start_ec2_rule.name
  target_id = "StartEC2Target"
  arn       = aws_lambda_function.ec2_scheduler.arn
  input     = jsonencode({ "action" : "start" })
}

resource "aws_cloudwatch_event_rule" "stop_ec2_rule" {
  name                = "quanta_stop_ec2_rule"
  description         = "Stops the EC2 on Friday afternoon"
  schedule_expression = "cron(0 21 ? * FRI *)"
}

resource "aws_cloudwatch_event_target" "stop_ec2_target" {
  rule      = aws_cloudwatch_event_rule.stop_ec2_rule.name
  target_id = "StopEC2Target"
  arn       = aws_lambda_function.ec2_scheduler.arn
  input     = jsonencode({ "action" : "stop" })
}

resource "aws_lambda_permission" "allow_eventbridge_start" {
  statement_id  = "AllowExecutionFromEventBridgeStart"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.ec2_scheduler.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.start_ec2_rule.arn
}

resource "aws_lambda_permission" "allow_eventbridge_stop" {
  statement_id  = "AllowExecutionFromEventBridgeStop"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.ec2_scheduler.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.stop_ec2_rule.arn
}

resource "aws_cloudwatch_log_group" "lambda_log_group" {
  name              = "/aws/lambda/quanta_ec2_scheduler"
  retention_in_days = 3
}

# --- LOG CLEANUP POLICY ---

resource "aws_s3_bucket_lifecycle_configuration" "log_cleanup" {
  provider = aws.ohio
  bucket = var.s3_bucket_name
  rule {
    id     = "cleanup-old-logs"
    status = "Enabled"
    filter {
      prefix = "quanta-bot/logs/"
    }
    expiration {
      days = 20
    }
  }
}