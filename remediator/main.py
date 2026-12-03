import logging

from circuit_breaker import CircuitBreaker
from fastapi import FastAPI, Request
from k8s_actions import (
    get_recent_pod_logs,
    init_k8s_clients,
    restart_deployment,
    rollback_deployment,
)
from notifier import send_notification

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("kubeheal.main")

app = FastAPI(title="KubeHeal Auto-Remediation Engine")
core_v1, apps_v1 = init_k8s_clients()
breaker = CircuitBreaker(max_retries=2, window_seconds=900, cooldown_seconds=60)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/webhook")
async def alertmanager_webhook(request: Request):
    payload = await request.json()
    alerts = payload.get("alerts", [])
    logger.info(f"Received webhook with {len(alerts)} alert(s)")

    results = []
    for alert in alerts:
        status = alert.get("status", "unknown")
        labels = alert.get("labels", {})
        alertname = labels.get("alertname", "UnknownAlert")
        namespace = labels.get("target_namespace", "app")
        deployment = labels.get("deployment", "target-app")
        key = f"{namespace}/{deployment}"
        # Alert cleared—just log the recovery, no K8s action needed
        if status == "resolved":
            send_notification(
                title=f"RESOLVED: {alertname} on {key}",
                details="Alertmanager confirmed metrics are back to healthy levels.",
            )
            results.append({"alert": alertname, "action": "resolved_logged"})
            continue

        if status != "firing":
            continue
        # Check circuit breaker before touching the cluster
        state, count = breaker.check(key)
        if state == "COOLDOWN":
            logger.info(f"Skipping duplicate alert for {key} (within 60s cooldown)")
            results.append({"alert": alertname, "action": "skipped_cooldown"})
            continue

        if state == "OPEN":
            send_notification(
                title=f"ESCALATION (Circuit Breaker OPEN): {alertname} on {key}",
                details=(
                    f"Auto-remediation paused after {count} attempts in 15 minutes. "
                    "Human intervention required to prevent a restart loop."
                ),
            )
            results.append({"alert": alertname, "action": "escalated_circuit_breaker"})
            continue

        # Capture logs BEFORE modifying pods
        pod_logs = get_recent_pod_logs(core_v1, apps_v1, namespace, deployment)

        if alertname == "High5xxErrorRate":
            ok, action_msg = rollback_deployment(apps_v1, namespace, deployment)
        elif alertname == "HighMemoryUsage":
            ok, action_msg = restart_deployment(apps_v1, namespace, deployment)
        else:
            ok, action_msg = False, f"No playbook mapped for alert '{alertname}'."

        new_count = breaker.record(key) if ok else count
        send_notification(
            title=f"AUTO-REMEDIATED: {alertname} on {key}",
            details=f"Action: {action_msg}\nCircuit Breaker: {new_count}/{breaker.max_retries} attempts in last 15m.",
            logs=pod_logs,
        )
        results.append({"alert": alertname, "success": ok, "detail": action_msg})

    return {"status": "processed", "results": results}
