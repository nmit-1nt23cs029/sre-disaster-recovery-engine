import os
from datetime import datetime

import streamlit as st

import dr_failover
import dr_rollback


st.set_page_config(page_title="DR Dashboard", page_icon=":satellite:", layout="wide")
st.title("Disaster Recovery Dashboard")
st.caption("Operate failover/rollback actions and check service health from one UI.")


def apply_runtime_config(prometheus_host: str, webhook_url: str, rollback_prom_url: str) -> None:
    dr_failover.PROMETHEUS_HOST = prometheus_host.strip() or "localhost"
    dr_failover.WEBHOOK_URL = webhook_url.strip() or None
    dr_failover.WEBHOOK_ENABLED = bool(dr_failover.WEBHOOK_URL)

    dr_rollback.PROMETHEUS_URL = rollback_prom_url.strip() or dr_rollback.PROMETHEUS_URL
    dr_rollback.WEBHOOK_URL = webhook_url.strip() or None
    dr_rollback.WEBHOOK_ENABLED = bool(dr_rollback.WEBHOOK_URL)


with st.sidebar:
    st.header("Configuration")
    prometheus_host = st.text_input("Failover Prometheus host", value=dr_failover.PROMETHEUS_HOST)
    rollback_prom_url = st.text_input("Rollback Prometheus query URL", value=dr_rollback.PROMETHEUS_URL)
    webhook_url = st.text_input(
        "Webhook URL (optional)",
        value=os.environ.get("DR_WEBHOOK_URL", ""),
        type="password",
        help="Leave empty to disable alerts.",
    )

    if st.button("Apply Config", use_container_width=True):
        apply_runtime_config(prometheus_host, webhook_url, rollback_prom_url)
        st.success("Runtime config applied.")

    st.divider()
    st.subheader("Demo Data")
    if st.button("Load Dummy Incidents", use_container_width=True):
        dr_failover.seed_demo_state()
        st.success("Dummy DR incidents loaded.")
    if st.button("Clear Dummy Incidents", use_container_width=True):
        dr_failover.clear_demo_state()
        st.success("Dummy DR incidents cleared.")


apply_runtime_config(prometheus_host, webhook_url, rollback_prom_url)

if hasattr(dr_failover, "get_state_snapshot"):
    state = dr_failover.get_state_snapshot()
else:
    state = {
        "last_failover_at": None,
        "recent_failovers_1h": 0,
        "timeline": [],
        "lock_active": False,
        "cooldown_seconds": getattr(dr_failover, "COOLDOWN_SECONDS", 0),
        "max_failovers_per_hour": getattr(dr_failover, "MAX_FAILOVERS_PER_HOUR", 0),
        "terraform_failover_enabled": getattr(dr_failover, "TERRAFORM_FAILOVER_ENABLED", False),
    }
    st.warning(
        "Loaded dr_failover module does not expose get_state_snapshot(). "
        "Restart Streamlit to load the latest code."
    )

if state["lock_active"]:
    st.warning("Failover lock is active.")
else:
    st.info("System idle.")

col1, col2, col3 = st.columns(3)
with col1:
    st.metric("Prometheus Host", dr_failover.PROMETHEUS_HOST)
with col2:
    st.metric("Webhook", "Enabled" if dr_failover.WEBHOOK_ENABLED else "Disabled")
with col3:
    st.metric("Last Refresh", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

meta1, meta2, meta3, meta4 = st.columns(4)
with meta1:
    st.metric("Failover Lock", "Active" if state["lock_active"] else "Idle")
with meta2:
    st.metric("Cooldown (s)", state["cooldown_seconds"])
with meta3:
    st.metric("Failovers (1h)", state["recent_failovers_1h"])
with meta4:
    st.metric("Terraform Failover", "Enabled" if state["terraform_failover_enabled"] else "Mock")

st.divider()
left, right = st.columns(2)

with left:
    st.subheader("Health Check")
    if st.button("Check Primary Health", use_container_width=True):
        healthy = dr_failover.is_nginx_healthy()
        if healthy:
            st.success("Primary Nginx is healthy (HTTP 200 detected).")
        else:
            st.error("Primary Nginx appears down/unreachable.")

with right:
    st.subheader("Failover Action")
    if st.button("Trigger Failover", type="primary", use_container_width=True):
        with st.spinner("Triggering failover flow..."):
            success, new_ip = dr_failover.trigger_failover()
        if success:
            st.success(f"Failover completed successfully. New endpoint: {new_ip}")
        else:
            st.error("Failover reported failure.")

st.divider()
st.subheader("Incident Timeline")
timeline = list(reversed(state.get("timeline", [])))
if timeline:
    severity_icons = {"info": "INFO", "warning": "WARN", "error": "ERROR", "critical": "CRITICAL"}
    enriched = []
    for item in timeline[:25]:
        row = dict(item)
        row["severity"] = severity_icons.get(str(item.get("severity", "")).lower(), str(item.get("severity", "")))
        enriched.append(row)
    st.dataframe(enriched, use_container_width=True)
else:
    st.info("No incident timeline entries yet.")


st.divider()
st.subheader("Rollback Action")
st.caption("Runs Terraform destroy via `dr_rollback.destroy_dr()`.")

if st.button("Run Rollback Destroy", use_container_width=True):
    with st.spinner("Running rollback destroy..."):
        success, message = dr_rollback.destroy_dr()
    if success:
        st.success(message)
    else:
        st.error(message)
