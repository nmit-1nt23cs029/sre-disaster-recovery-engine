terraform {
  backend "s3" {
    bucket = var.s3_bucket
    key    = var.s3_key
    region = var.s3_region
    encrypt = true
    # Optionally add dynamodb_table for state locking
  }
}

provider "aws" {
  region = var.aws_region
}

resource "aws_security_group" "dr_sg" {
  name        = "dr-instance-sg"
  description = "Allow HTTP and SSH access"

  ingress {
    description = "HTTP"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  ingress {
    description = "SSH"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# Find latest Amazon Linux 2023 or Ubuntu 22.04 AMI
# Default to Amazon Linux 2023

data "aws_ami" "linux" {
  most_recent = true
  owners      = ["137112412989", "099720109477"] # Amazon, Canonical
  filter {
    name   = "name"
    values = [
      "al2023-ami-*-x86_64",
      "ubuntu/images/hvm-ssd/ubuntu-jammy-22.04-amd64-server-*"
    ]
  }
  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_instance" "dr" {
  ami           = data.aws_ami.linux.id
  instance_type = var.instance_type
  vpc_security_group_ids = [aws_security_group.dr_sg.id]
  user_data     = file("${path.module}/user_data.sh")
  tags = {
    Name = "dr-instance"
  }
}

# Route 53 DNS failover: update A record to new instance public IP
resource "aws_route53_record" "dr_failover" {
  zone_id = var.route53_zone_id
  name    = var.route53_record_name
  type    = "A"
  ttl     = 60
  records = [aws_instance.dr.public_ip]
}
