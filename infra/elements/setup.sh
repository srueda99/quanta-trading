#!/bin/bash

# Install Docker
apt-get update -y
apt-get install -y docker.io
# Install Docker Compose
apt-get install -y docker-compose
# Start and enable Docker
systemctl start docker
systemctl enable docker
# Add ubuntu user to docker group
usermod -aG docker ubuntu
# Install AWS CLI
apt-get install -y unzip curl
curl "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o "awscliv2.zip"
unzip awscliv2.zip
./aws/install
# Create directory for the bot
mkdir ~/quanta
# Set server timezone to Colombia
timedatectl set-timezone America/Bogota
# Schedule daily backup of the CSV to S3 at 2:55 PM (Server local time)
(crontab -l 2>/dev/null; echo "55 14 * * 1-5 /usr/local/bin/aws s3 cp /home/ubuntu/quanta/trade_log.csv s3://srueda-private-content/trading-bot/trade_log.csv") | crontab -