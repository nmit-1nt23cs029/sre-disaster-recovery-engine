#!/bin/bash
set -e

# Install Nginx
if [ -f /etc/os-release ]; then
  . /etc/os-release
  if [[ "$ID" == "amzn" || "$ID_LIKE" == *"amzn"* ]]; then
    yum update -y
    amazon-linux-extras install nginx1 -y || yum install nginx -y
    systemctl enable nginx
    systemctl start nginx
  elif [[ "$ID" == "ubuntu" ]]; then
    apt-get update -y
    apt-get install nginx -y
    systemctl enable nginx
    systemctl start nginx
  fi
fi

echo 'Emergency DR Cloud Instance Active' > /usr/share/nginx/html/index.html
