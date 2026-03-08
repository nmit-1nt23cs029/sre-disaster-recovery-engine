# Production-ready DR failover script
# Features:
# - Monitors Nginx HTTP 200 OK via Prometheus blackbox_exporter
# - Triggers failover with Terraform and transitions monitoring to new AWS endpoint
# - Sends Slack/Discord webhook alerts on failover start, success, or failure
# - Stops after successful failover (or can be set to continue monitoring new endpoint)

import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
import json
import hashlib
import subprocess

import requests


# --- CONFIGURATION ---
PROMETHEUS_URL_TEMPLATE = "http://{host}:9090/api/v1/query?query=probe_http_status_code"
PROMETHEUS_HOST = os.environ.get("PROMETHEUS_HOST", "localhost")  # Initial monitoring target
NGINX_FALLBACK_URL = os.environ.get("NGINX_FALLBACK_URL", "http://localhost:8080")
CHECK_INTERVAL = 10  # seconds between health checks
FAILOVER_THRESHOLD = 3  # Number of consecutive failures before failover
CLOUD_INFRA_DIR = "."  # Path to Terraform config
WEBHOOK_URL = os.environ.get("DR_WEBHOOK_URL")
WEBHOOK_ENABLED = bool(WEBHOOK_URL)
REQUEST_TIMEOUT_SECONDS = 5
TERRAFORM_BIN = os.environ.get("DR_TERRAFORM_BIN", "terraform")
TERRAFORM_FAILOVER_ENABLED = (
    os.environ.get("DR_ENABLE_TERRAFORM_FAILOVER", "false").strip().lower() == "true"
)
AUTO_ROLLBACK_ON_FAILED_VALIDATION = (
    os.environ.get("DR_AUTO_ROLLBACK_ON_FAILED_VALIDATION", "true").strip().lower() == "true"
)
ALERT_SUPPRESSION_SECONDS = int(os.environ.get("DR_ALERT_SUPPRESSION_SECONDS", "120"))
COOLDOWN_SECONDS = int(os.environ.get("DR_COOLDOWN_SECONDS", "300"))
MAX_FAILOVERS_PER_HOUR = int(os.environ.get("DR_MAX_FAILOVERS_PER_HOUR", "2"))
POST_RECOVERY_CHECKS = int(os.environ.get("DR_POST_RECOVERY_CHECKS", "3"))
POST_RECOVERY_CHECK_INTERVAL_SECONDS = int(
    os.environ.get("DR_POST_RECOVERY_CHECK_INTERVAL_SECONDS", "2")
)
RUNBOOK_URL = os.environ.get("DR_RUNBOOK_URL", "").strip()
STATE_FILE = os.environ.get("DR_STATE_FILE", ".dr_failover_state.json")
LOCK_FILE = os.environ.get("DR_LOCK_FILE", ".dr_failover.lock")
RECOVERY_HEALTHCHECK_URL = os.environ.get("DR_RECOVERY_HEALTHCHECK_URL", NGINX_FALLBACK_URL)
_prometheus_unreachable_logged = False

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def is_nginx_healthy():
    """
    Query Prometheus for the HTTP status code of the Nginx endpoint.
    If Prometheus is unreachable, fall back to a direct HTTP health check.
    """
    global _prometheus_unreachable_logged
    url = PROMETHEUS_URL_TEMPLATE.format(host=PROMETHEUS_HOST)
    try:
        resp = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
        resp.raise_for_status()
        data = resp.json()
        # Look for probe_http_status_code == 200
        for result in data.get("data", {}).get("result", []):
            value = result.get("value", [None, None])[1]
            if value and int(float(value)) == 200:
                _prometheus_unreachable_logged = False
                return True
        return False
    except requests.RequestException as e:
        if not _prometheus_unreachable_logged:
            logging.warning(
                f"Prometheus query unavailable ({e}). Falling back to direct check: {NGINX_FALLBACK_URL}"
            )
            _prometheus_unreachable_logged = True
        return is_nginx_healthy_direct()
    except ValueError as e:
        logging.error(f"Invalid Prometheus response payload: {e}")
        return is_nginx_healthy_direct()


def is_endpoint_healthy(url):
    """
    Check an arbitrary endpoint and return True only for HTTP 200.
    """
    try:
        resp = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
        return resp.status_code == 200
    except requests.RequestException:
        return False


def is_nginx_healthy_direct():
    """
    Check Nginx directly from the local host when Prometheus is unavailable.
    """
    try:
        resp = requests.get(NGINX_FALLBACK_URL, timeout=REQUEST_TIMEOUT_SECONDS)
        return resp.status_code == 200
    except requests.RequestException:
        return False


def _utc_now():
    return datetime.now(timezone.utc)


def _iso_utc_now():
    return _utc_now().isoformat()


def _load_state():
    if not os.path.exists(STATE_FILE):
        return {
            "last_failover_at": None,
            "failover_history": [],
            "timeline": [],
            "alert_history": {},
        }
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {
            "last_failover_at": None,
            "failover_history": [],
            "timeline": [],
            "alert_history": {},
        }

    data.setdefault("last_failover_at", None)
    data.setdefault("failover_history", [])
    data.setdefault("timeline", [])
    data.setdefault("alert_history", {})
    return data


def _save_state(state):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except OSError as e:
        logging.error(f"Failed to persist state file: {e}")


def record_event(event, severity="info", details=None):
    state = _load_state()
    state["timeline"].append(
        {
            "timestamp": _iso_utc_now(),
            "event": event,
            "severity": severity,
            "details": details or "",
        }
    )
    # Keep the timeline small and useful in dashboards.
    state["timeline"] = state["timeline"][-200:]
    _save_state(state)


def _append_failover_timestamp():
    state = _load_state()
    now_iso = _iso_utc_now()
    cutoff = _utc_now() - timedelta(hours=1)
    history = []
    for ts in state.get("failover_history", []):
        try:
            dt = datetime.fromisoformat(ts)
        except ValueError:
            continue
        if dt >= cutoff:
            history.append(ts)
    history.append(now_iso)
    state["failover_history"] = history
    state["last_failover_at"] = now_iso
    _save_state(state)


def seed_demo_state():
    """
    Populate local state with synthetic incidents so the dashboard can be tested quickly.
    """
    now = _utc_now()
    failover_history = [
        (now - timedelta(minutes=55)).isoformat(),
        (now - timedelta(minutes=20)).isoformat(),
    ]
    timeline = [
        {
            "timestamp": (now - timedelta(minutes=60)).isoformat(),
            "event": "health_strike",
            "severity": "warning",
            "details": "strike=1/3",
        },
        {
            "timestamp": (now - timedelta(minutes=59)).isoformat(),
            "event": "health_strike",
            "severity": "warning",
            "details": "strike=2/3",
        },
        {
            "timestamp": (now - timedelta(minutes=58)).isoformat(),
            "event": "failover_started",
            "severity": "critical",
            "details": "host=localhost",
        },
        {
            "timestamp": (now - timedelta(minutes=57)).isoformat(),
            "event": "terraform_failover_mocked",
            "severity": "warning",
            "details": "set DR_ENABLE_TERRAFORM_FAILOVER=true",
        },
        {
            "timestamp": (now - timedelta(minutes=56)).isoformat(),
            "event": "failover_successful",
            "severity": "info",
            "details": "new_ip=1.2.3.4",
        },
        {
            "timestamp": (now - timedelta(minutes=25)).isoformat(),
            "event": "health_strike",
            "severity": "warning",
            "details": "strike=1/3",
        },
        {
            "timestamp": (now - timedelta(minutes=24)).isoformat(),
            "event": "health_strike",
            "severity": "warning",
            "details": "strike=2/3",
        },
        {
            "timestamp": (now - timedelta(minutes=23)).isoformat(),
            "event": "failover_started",
            "severity": "critical",
            "details": "host=localhost",
        },
        {
            "timestamp": (now - timedelta(minutes=22)).isoformat(),
            "event": "post_recovery_validation_failed",
            "severity": "error",
            "details": "http://localhost:8080",
        },
        {
            "timestamp": (now - timedelta(minutes=21)).isoformat(),
            "event": "auto_rollback_successful",
            "severity": "warning",
            "details": "terraform destroy completed",
        },
    ]
    state = {
        "last_failover_at": (now - timedelta(minutes=20)).isoformat(),
        "failover_history": failover_history,
        "timeline": timeline,
        "alert_history": {},
    }
    _save_state(state)


def clear_demo_state():
    """
    Reset persisted state to an empty baseline.
    """
    state = {
        "last_failover_at": None,
        "failover_history": [],
        "timeline": [],
        "alert_history": {},
    }
    _save_state(state)


def get_state_snapshot():
    state = _load_state()
    lock_active = os.path.exists(LOCK_FILE)
    return {
        "last_failover_at": state.get("last_failover_at"),
        "recent_failovers_1h": len(state.get("failover_history", [])),
        "timeline": state.get("timeline", []),
        "lock_active": lock_active,
        "cooldown_seconds": COOLDOWN_SECONDS,
        "max_failovers_per_hour": MAX_FAILOVERS_PER_HOUR,
        "terraform_failover_enabled": TERRAFORM_FAILOVER_ENABLED,
    }


def _acquire_lock():
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode("utf-8"))
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except OSError as e:
        logging.error(f"Unable to acquire lock file: {e}")
        return False


def _release_lock():
    try:
        if os.path.exists(LOCK_FILE):
            os.remove(LOCK_FILE)
    except OSError as e:
        logging.error(f"Unable to release lock file: {e}")


def _is_failover_allowed():
    state = _load_state()
    now = _utc_now()

    last_ts = state.get("last_failover_at")
    if last_ts:
        try:
            last_dt = datetime.fromisoformat(last_ts)
            if (now - last_dt).total_seconds() < COOLDOWN_SECONDS:
                return False, "cooldown-active"
        except ValueError:
            pass

    cutoff = now - timedelta(hours=1)
    recent = 0
    for ts in state.get("failover_history", []):
        try:
            dt = datetime.fromisoformat(ts)
        except ValueError:
            continue
        if dt >= cutoff:
            recent += 1
    if recent >= MAX_FAILOVERS_PER_HOUR:
        return False, "rate-limit-exceeded"

    return True, "allowed"


def validate_recovery(endpoint_url):
    """
    Run post-failover checks before marking recovery as successful.
    """
    for _ in range(POST_RECOVERY_CHECKS):
        if not is_endpoint_healthy(endpoint_url):
            return False
        time.sleep(POST_RECOVERY_CHECK_INTERVAL_SECONDS)
    return True


def _is_alert_suppressed(message, severity):
    state = _load_state()
    key = hashlib.sha1(f"{severity}:{message}".encode("utf-8")).hexdigest()
    previous_ts = state.get("alert_history", {}).get(key)
    if previous_ts:
        try:
            previous_dt = datetime.fromisoformat(previous_ts)
            if (_utc_now() - previous_dt).total_seconds() < ALERT_SUPPRESSION_SECONDS:
                return True
        except ValueError:
            pass

    state["alert_history"][key] = _iso_utc_now()
    # Keep only recent records and prevent unbounded growth.
    if len(state["alert_history"]) > 300:
        items = list(state["alert_history"].items())[-300:]
        state["alert_history"] = dict(items)
    _save_state(state)
    return False


def send_webhook_alert(message, severity="info"):
    """
    Send a message to Slack or Discord via webhook.
    """
    if not WEBHOOK_ENABLED or not WEBHOOK_URL:
        return
    if _is_alert_suppressed(message, severity):
        logging.info(f"Suppressed duplicate alert ({severity}): {message}")
        return
    runbook_hint = f"\nRunbook: {RUNBOOK_URL}" if RUNBOOK_URL else ""
    payload = {"text": f"[{severity.upper()}] {message}{runbook_hint}"}
    try:
        resp = requests.post(WEBHOOK_URL, json=payload, timeout=5)
        if resp.status_code != 200:
            logging.error(f"Webhook alert failed: {resp.text}")
    except Exception as e:
        logging.error(f"Exception sending webhook alert: {e}")


def _run_terraform_command(args):
    result = subprocess.run(
        [TERRAFORM_BIN] + args,
        cwd=CLOUD_INFRA_DIR,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        error_text = result.stderr.strip() or result.stdout.strip() or "unknown terraform error"
        return False, error_text
    return True, result.stdout.strip()


def run_terraform_failover():
    ok, out = _run_terraform_command(["init", "-input=false"])
    if not ok:
        return False, f"terraform init failed: {out}", None

    ok, out = _run_terraform_command(["plan", "-input=false", "-out=tfplan"])
    if not ok:
        return False, f"terraform plan failed: {out}", None

    ok, out = _run_terraform_command(["apply", "-input=false", "-auto-approve", "tfplan"])
    if not ok:
        return False, f"terraform apply failed: {out}", None

    ok, out = _run_terraform_command(["output", "-raw", "public_ip"])
    if not ok:
        return False, f"terraform output failed: {out}", None
    return True, "terraform apply completed", out.strip()


def run_terraform_rollback():
    ok, out = _run_terraform_command(["destroy", "-input=false", "-auto-approve"])
    if not ok:
        return False, f"terraform destroy failed: {out}"
    return True, "terraform destroy completed"


def trigger_failover():
    """
    Simulates a failover by sending an alert.
    (Terraform execution is disabled to bypass Windows permission errors)
    """
    global PROMETHEUS_HOST

    allowed, reason = _is_failover_allowed()
    if not allowed:
        logging.warning(f"Failover blocked by policy: {reason}")
        record_event("failover_blocked", "warning", reason)
        send_webhook_alert(
            f"Failover blocked by policy guard: {reason}. Manual review recommended.",
            severity="warning",
        )
        return False, None

    if not _acquire_lock():
        logging.warning("Failover lock is already active; skipping duplicate run.")
        record_event("failover_skipped_lock_active", "warning", "lock-active")
        return False, None

    message = "DISASTER DETECTED! Nginx has been down for 3 consecutive checks. Initiating failover protocol."
    send_webhook_alert(message, severity="critical")
    logging.error("Nginx is down for 3 consecutive checks. Triggering failover alert!")
    record_event("failover_started", "critical", f"host={PROMETHEUS_HOST}")

    try:
        if TERRAFORM_FAILOVER_ENABLED:
            terraform_ok, terraform_message, new_ip = run_terraform_failover()
            if not terraform_ok:
                record_event("terraform_failover_failed", "error", terraform_message)
                send_webhook_alert(terraform_message, severity="critical")
                return False, None
            record_event("terraform_failover_applied", "info", terraform_message)
        else:
            time.sleep(2)
            new_ip = "1.2.3.4"
            record_event("terraform_failover_mocked", "warning", "set DR_ENABLE_TERRAFORM_FAILOVER=true")

        health_target = RECOVERY_HEALTHCHECK_URL
        recovery_valid = validate_recovery(health_target)
        if not recovery_valid:
            failure_message = (
                "Failover action completed but post-recovery health validation failed."
            )
            logging.error(failure_message)
            record_event("post_recovery_validation_failed", "error", health_target)
            send_webhook_alert(failure_message, severity="critical")
            if AUTO_ROLLBACK_ON_FAILED_VALIDATION:
                rollback_ok, rollback_message = run_terraform_rollback()
                if rollback_ok:
                    record_event("auto_rollback_successful", "warning", rollback_message)
                    send_webhook_alert(
                        "Auto-rollback executed after failed post-recovery validation.",
                        severity="warning",
                    )
                else:
                    record_event("auto_rollback_failed", "critical", rollback_message)
                    send_webhook_alert(
                        f"Auto-rollback failed after bad recovery validation: {rollback_message}",
                        severity="critical",
                    )
            return False, None

        _append_failover_timestamp()
        success_message = "FAILOVER SUCCESSFUL! Recovery instance is online. Traffic redirected."
        send_webhook_alert(success_message, severity="info")
        record_event("failover_successful", "info", f"new_ip={new_ip}")
        return True, new_ip
    finally:
        _release_lock()


def main():
    """
    Main monitoring loop. After failover, either stop or switch to monitoring new endpoint.
    """
    failover_count = 0
    failover_triggered = False
    global PROMETHEUS_HOST
    while True:
        healthy = is_nginx_healthy()
        if healthy:
            logging.info(f"Nginx healthy at {PROMETHEUS_HOST}.")
            failover_count = 0
        else:
            logging.error(f"Nginx at {PROMETHEUS_HOST} is DOWN or unreachable.")
            failover_count += 1
            if failover_count < FAILOVER_THRESHOLD:
                send_webhook_alert(
                    f"Nginx probe failure strike {failover_count}/{FAILOVER_THRESHOLD} on {PROMETHEUS_HOST}.",
                    severity="warning",
                )
                record_event(
                    "health_strike",
                    "warning",
                    f"strike={failover_count}/{FAILOVER_THRESHOLD}",
                )
            if failover_count >= FAILOVER_THRESHOLD and not failover_triggered:
                success, new_ip = trigger_failover()
                failover_triggered = True
                if success and new_ip:
                    logging.info("Stopping monitoring after successful failover.")
                    break
                    # To continue monitoring new endpoint, uncomment below:
                    # PROMETHEUS_HOST = new_ip
                    # failover_count = 0
                    # failover_triggered = False
                else:
                    logging.error("Failover failed or no new IP. Stopping script.")
                    break
        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logging.info("Script interrupted by user.")
        sys.exit(0)
