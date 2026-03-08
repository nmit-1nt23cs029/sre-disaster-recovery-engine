import logging
import os
import subprocess
import sys
import time

import requests


# --- CONFIGURATION ---
PROMETHEUS_URL = "http://localhost:9090/api/v1/query?query=probe_http_status_code"
CHECK_INTERVAL = 10  # seconds between health checks
HEALTHY_THRESHOLD = 30  # 5 minutes = 30 checks at 10s interval

CLOUD_INFRA_DIR = "cloud-infra"  # Path to Terraform config
WEBHOOK_URL = os.environ.get("DR_WEBHOOK_URL")
WEBHOOK_ENABLED = bool(WEBHOOK_URL)


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def send_webhook_alert(message):
    """
    Send a message to Slack or Discord via webhook.
    """
    if not WEBHOOK_ENABLED or not WEBHOOK_URL:
        return
    payload = {"text": message}
    try:
        resp = requests.post(WEBHOOK_URL, json=payload, timeout=5)
        if resp.status_code != 200:
            logging.error(f"Webhook alert failed: {resp.text}")
    except Exception as e:
        logging.error(f"Exception sending webhook alert: {e}")


def is_nginx_healthy():
    """
    Query Prometheus for the HTTP status code of the local Nginx endpoint.
    Returns True if status code is 200, else False.
    """
    try:
        resp = requests.get(PROMETHEUS_URL, timeout=5)
        resp.raise_for_status()
        data = resp.json()
        for result in data.get("data", {}).get("result", []):
            value = result.get("value", [None, None])[1]
            if value and int(float(value)) == 200:
                return True
        return False
    except Exception as e:
        logging.error(f"Error querying Prometheus: {e}")
        return False


def destroy_dr():
    """
    Run Terraform destroy to tear down DR infra and send webhook alert.
    Returns (success, message).
    """
    logging.warning("Primary Nginx healthy for 5 minutes. Destroying DR environment...")
    try:
        result = subprocess.run(
            ["terraform", "destroy", "-auto-approve"],
            cwd=CLOUD_INFRA_DIR,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            logging.info("DR environment destroyed successfully.")
            send_webhook_alert("[OK] Rollback complete. DR environment destroyed.")
            return True, "DR environment destroyed successfully."

        error_message = result.stderr.strip() or "Terraform destroy failed with no stderr output."
        logging.error(f"Terraform destroy failed: {error_message}")
        send_webhook_alert(f"[ERROR] Rollback failed: {error_message}")
        return False, error_message
    except Exception as e:
        logging.error(f"Exception during destroy: {e}")
        send_webhook_alert(f"[ERROR] Exception during rollback: {e}")
        return False, str(e)


def main():
    healthy_count = 0
    while True:
        if is_nginx_healthy():
            healthy_count += 1
            logging.info(f"Primary Nginx healthy ({healthy_count}/{HEALTHY_THRESHOLD})")
            if healthy_count >= HEALTHY_THRESHOLD:
                destroy_dr()
                healthy_count = 0  # Reset counter after destroy
        else:
            logging.warning("Primary Nginx is not healthy. Resetting counter.")
            healthy_count = 0
        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logging.info("Script interrupted by user.")
        sys.exit(0)
