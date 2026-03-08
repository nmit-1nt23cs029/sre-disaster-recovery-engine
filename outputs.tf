output "public_ip" {
  description = "The public IP address of the DR instance"
  value       = aws_instance.dr.public_ip
}

output "dr_dns_name" {
  description = "The DNS name for the DR instance (A record)"
  value       = aws_route53_record.dr_failover.fqdn
}
