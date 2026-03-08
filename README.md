# Local DR Automation Lab

This project is a local disaster-recovery (DR) simulation for a web service. It combines:
- Local observability stack (Nginx + Prometheus + Blackbox Exporter) via Docker Compose
- Automated failover logic in Python
- Optional Terraform-based DR provisioning on AWS
- A Streamlit dashboard to operate failover/rollback and inspect incidents

## What It Does
- Monitors primary service health using Prometheus `probe_http_status_code`.
- Triggers failover after consecutive health check failures.
- Supports policy guards (cooldown, rate limit, lock file) to prevent repeated failovers.
- Sends webhook alerts (Slack/Discord-compatible).
- Persists incident timeline and failover metadata in `.dr_failover_state.json`.
- Offers manual controls and timeline visibility through `dashboard.py`.

## Project Structure
- `docker-compose.yml`: Local Nginx + exporters + Prometheus stack.
- `prometheus.yml`: Scrape and blackbox probe configuration.
- `dr_failover.py`: Monitoring + failover logic (mock mode or Terraform mode).
- `dr_rollback.py`: Rollback/destroy workflow.
- `dashboard.py`: Streamlit UI for health checks, failover, rollback, and incident data.
- `main.tf`, `variables.tf`, `outputs.tf`: Terraform DR infrastructure (EC2 + Route53 + S3 backend).
- `user_data.sh`: EC2 bootstrap script.
- `chaos_test.sh`: Stops Nginx to simulate outage.

## Prerequisites
- Python 3.10+
- Docker + Docker Compose
- Terraform (if you enable real failover/rollback actions)
- AWS credentials configured (for Terraform apply/destroy)

Install Python deps:
```bash
pip install -r requirements.txt
```

## Quick Start
1. Start local observability stack:
```bash
docker compose up -d
```

2. Launch dashboard:
```bash
streamlit run dashboard.py
```

3. Optional: run failover monitor directly:
```bash
python dr_failover.py
```

4. Simulate outage:
```bash
bash chaos_test.sh
```

## Environment Variables
Important runtime knobs used by `dr_failover.py`:
- `DR_WEBHOOK_URL`: Webhook for alerts.
- `DR_ENABLE_TERRAFORM_FAILOVER`: `true` to run Terraform failover, otherwise mock mode.
- `DR_TERRAFORM_BIN`: Terraform binary path (default: `terraform`).
- `DR_AUTO_ROLLBACK_ON_FAILED_VALIDATION`: Auto destroy if recovery validation fails.
- `DR_COOLDOWN_SECONDS`: Minimum interval between failovers.
- `DR_MAX_FAILOVERS_PER_HOUR`: Rate limit for failovers.
- `DR_RECOVERY_HEALTHCHECK_URL`: Endpoint validated post-failover.

## Terraform Notes
Terraform is configured to:
- Create an EC2 DR instance and security group.
- Update a Route53 A record to point to the DR instance.
- Store state in S3 backend (configure `s3_bucket`, `s3_key`, and `s3_region`).

Before apply, provide required variables (especially Route53 + S3 backend values).

## Dashboard Features
- Runtime config for Prometheus host and webhook URL.
- Manual health check button.
- Manual failover trigger.
- Rollback destroy action.
- Incident timeline view.
- Dummy incident data load/clear for demo.

## Current Default Behavior
- Failover script runs in mock failover mode unless `DR_ENABLE_TERRAFORM_FAILOVER=true`.
- State and timeline are persisted in `.dr_failover_state.json`.

## Suggested Improvements
- Align rollback Terraform working directory with your repo layout (`dr_rollback.py` uses `cloud-infra` by default).
- Add automated tests for policy guards and state transitions.
- Add `.env` support for local config management.
