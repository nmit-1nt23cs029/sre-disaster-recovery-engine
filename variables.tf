variable "aws_region" {
  description = "AWS region to deploy resources in"
  type        = string
  default     = "us-east-1"
}

variable "instance_type" {
  description = "EC2 instance type"
  type        = string
  default     = "t2.micro"
}

variable "route53_zone_id" {
  description = "The Route 53 Hosted Zone ID to update for failover"
  type        = string
}

variable "route53_record_name" {
  description = "The DNS record name to update (e.g., dr.example.com)"
  type        = string
}

variable "s3_bucket" {
  description = "S3 bucket for remote Terraform state"
  type        = string
}

variable "s3_key" {
  description = "S3 key (path) for remote Terraform state file"
  type        = string
}

variable "s3_region" {
  description = "Region for S3 backend bucket"
  type        = string
  default     = "us-east-1"
}
