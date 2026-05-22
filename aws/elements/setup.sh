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
# Create directory and files for the bot
mkdir -p /quanta/logs
touch /quanta/stocks_log.csv
touch /quanta/crypto_trades.csv
touch /quanta/crypto_results.csv
cat > /quanta/state.json << 'EOF'
{
  "open_positions": {},
  "highest_pnl": {},
  "active_cooldowns": {}
}
EOF
# Set server timezone to New York
timedatectl set-timezone America/New_York
# Schedule daily backup of the Trading CSV to S3 at 3:55 PM (Server local time)
(crontab -l 2>/dev/null; echo "55 15 * * 1-5 /usr/local/bin/aws s3 cp /quanta/stocks_log.csv s3://srueda-private-content/quanta-bot/stocks_log.csv") | crontab -
# Schedule daily backup of the Crypto CSV to S3 at Midnight (Server local time)
(crontab -l 2>/dev/null; echo "0 0 * * * /usr/local/bin/aws s3 cp /quanta/crypto_trades.csv s3://srueda-private-content/quanta-bot/crypto_trades.csv") | crontab -
(crontab -l 2>/dev/null; echo "0 0 * * * /usr/local/bin/aws s3 cp /quanta/crypto_results.csv s3://srueda-private-content/quanta-bot/crypto_results.csv") | crontab -
# Schedule daily backup of the Logs to S3 at Midnight (Server local time)
(crontab -l 2>/dev/null; echo "0 */8 * * * cd /quanta && docker-compose logs bybit-bot --tail=1500 > /quanta/logs/\$(date +\%Y-\%m-\%d-\%H).log && aws s3 cp /quanta/logs/\$(date +\%Y-\%m-\%d-\%H).log s3://srueda-private-content/quanta-bot/logs/") | crontab -
# Clean logs folder weekly
(crontab -l 2>/dev/null; echo "10 0 * * 1 /usr/bin/find /quanta/logs -name '*.log' -type f -mtime +3 -delete") | crontab -
# Create a 2GB Swap file
fallocate -l 2G /swapfile
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
# Make it persistent after reboots
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab