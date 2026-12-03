import copy
import logging
from datetime import UTC, datetime

from kubernetes import client, config

logger = logging.getLogger("kubeheal.k8s")


def init_k8s_clients() -> tuple[client.CoreV1Api, client.AppsV1Api]:
    """Authenticate using the mounted ServiceAccount token inside the cluster."""
    try:
        # Auth to K8s using the ServiceAccount token mounted inside the pod
        config.load_incluster_config()
        logger.info("Loaded in-cluster Kubernetes configuration")
    except config.ConfigException:
        config.load_kube_config()
        logger.info("Loaded local kubeconfig")
    return client.CoreV1Api(), client.AppsV1Api()


# Grab the last 20 lines of logs BEFORE rolling back so error evidence isn't lost
def get_recent_pod_logs(
    core_v1: client.CoreV1Api,
    apps_v1: client.AppsV1Api,
    namespace: str,
    deployment_name: str,
    tail_lines: int = 20,
) -> str:
    """Capture the last N lines of logs from a pod belonging to the target deployment."""
    try:
        dep = apps_v1.read_namespaced_deployment(
            name=deployment_name, namespace=namespace
        )
        match_labels = dep.spec.selector.match_labels or {}
        label_selector = ",".join(f"{k}={v}" for k, v in match_labels.items())

        pods = core_v1.list_namespaced_pod(
            namespace=namespace, label_selector=label_selector
        )
        if not pods.items:
            return "(no running pods found to capture logs)"

        pod_name = pods.items[0].metadata.name
        logs = core_v1.read_namespaced_pod_log(
            name=pod_name,
            namespace=namespace,
            tail_lines=tail_lines,
        )
        return (
            f"Pod: {pod_name}\n{logs.strip()}"
            if logs
            else f"Pod: {pod_name}\n(empty logs)"
        )
    except (client.ApiException, OSError) as exc:
        logger.warning(f"Failed to capture pod logs: {exc}")
        return f"(log capture failed: {exc})"


def rollback_deployment(
    apps_v1: client.AppsV1Api,
    namespace: str,
    deployment_name: str,
) -> tuple[bool, str]:
    """Roll a Deployment back to its previous ReplicaSet revision."""
    rs_list = apps_v1.list_namespaced_replica_set(namespace=namespace).items
    owned_rs = []

    for rs in rs_list:
        owners = rs.metadata.owner_references or []
        if any(o.kind == "Deployment" and o.name == deployment_name for o in owners):
            rev = int(
                (rs.metadata.annotations or {}).get(
                    "deployment.kubernetes.io/revision", "0"
                )
            )
            owned_rs.append((rev, rs))
    # Sort ReplicaSets newest-first; index [1] is the previous healthy version
    owned_rs.sort(key=lambda item: item[0], reverse=True)
    if len(owned_rs) < 2:
        return False, "No previous ReplicaSet revision available for rollback."

    current_rev, _ = owned_rs[0]
    prev_rev, prev_rs = owned_rs[1]

    # Convert Kubernetes model to clean JSON dict and strip pod-template-hash before patching
    api_client = client.ApiClient()
    template_dict = api_client.sanitize_for_serialization(
        copy.deepcopy(prev_rs.spec.template)
    )
    if "metadata" in template_dict and "labels" in template_dict["metadata"]:
        # Strip K8s's internal tracking hash so the Deployment controller accepts the rollback patch
        template_dict["metadata"]["labels"].pop("pod-template-hash", None)

    apps_v1.patch_namespaced_deployment(
        name=deployment_name,
        namespace=namespace,
        body={"spec": {"template": template_dict}},
    )
    return (
        True,
        f"Rolled back {namespace}/{deployment_name} from revision {current_rev} to revision {prev_rev}.",
    )


def restart_deployment(
    apps_v1: client.AppsV1Api,
    namespace: str,
    deployment_name: str,
) -> tuple[bool, str]:
    """Trigger a rolling restart (same mechanism as kubectl rollout restart)."""
    restarted_at = datetime.now(UTC).isoformat()
    patch_body = {
        "spec": {
            "template": {
                "metadata": {
                    "annotations": {
                        # Updating this timestamp triggers a clean rolling restart (same as 'kubectl rollout restart')
                        "kubectl.kubernetes.io/restartedAt": restarted_at,
                    }
                }
            }
        }
    }
    apps_v1.patch_namespaced_deployment(
        name=deployment_name,
        namespace=namespace,
        body=patch_body,
    )
    return (
        True,
        f"Triggered rolling restart on {namespace}/{deployment_name} at {restarted_at}.",
    )
