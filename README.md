# KubeHeal

![CI](https://github.com/adityasingh307/kubeheal-auto-remediation/actions/workflows/ci.yml/badge.svg)

An event-driven Kubernetes auto-remediation setup built with Prometheus, Alertmanager, and a custom Python FastAPI service.

Kubernetes probes only restart pods when a process crashes or stops answering `/healthz`. If a bad release starts returning HTTP 500s on `/checkout` while `/healthz` still returns `200 OK`, Kubernetes leaves it running. And if a pod has a memory leak, waiting for an OOMKill drops active requests mid-flight.

This project watches app and container metrics through Prometheus, grabs pod logs before changing anything, and triggers guarded Kubernetes fixes automatically.

## What It Does

- **5xx auto-rollback (`High5xxErrorRate`):** When 5xx errors stay above 5% for 30s, the remediator pulls the last 20 lines of logs from a failing pod and rolls the Deployment back to the previous ReplicaSet (`v1`).
- **Memory leak restart (`HighMemoryUsage`):** When container RAM stays above 75% of its 128Mi limit for 30s, the remediator triggers a rolling restart so fresh pods come up before an OOMKill happens.
- **Circuit breaker:** Keeps a 60s cooldown between actions and allows at most 2 auto-fixes per deployment within 15 minutes. On the 3rd incident, it stops touching the cluster and sends an escalation notice so a broken dependency does not cause an infinite restart loop.
- **Scoped RBAC:** Runs under a dedicated `ServiceAccount` in the `remediation` namespace with a `Role` and `RoleBinding` limited to reading pod logs and patching Deployments/ReplicaSets inside `app` only.

## Architecture

```mermaid
flowchart LR
    subgraph app["Namespace: app"]
        TA["target-app (FastAPI)<br/>/checkout, /leak, /metrics"]
    end

    subgraph mon["Namespace: monitoring"]
        PROM["Prometheus<br/>ServiceMonitor + PrometheusRule"]
        AM["Alertmanager<br/>AlertmanagerConfig"]
    end

    subgraph rem["Namespace: remediation"]
        BOT["remediator (FastAPI)<br/>/webhook + Circuit Breaker"]
    end

    API["Kubernetes API<br/>(Scoped RBAC)"]
    OUT["Logs / Discord / Slack"]

    PROM -->|"1. Scrape /metrics (15s)"| TA
    PROM -->|"2. Alert fires (30s)"| AM
    AM -->|"3. POST /webhook"| BOT
    BOT -->|"4. Fetch logs + patch"| API
    API -->|"5. Rollback / restart"| TA
    BOT -->|"6. Incident report"| OUT
```

## Project Layout

```text
.
├── .github/workflows/ci.yml   # Ruff, bash syntax check, kubeconform, Docker builds
├── cluster/kind-config.yaml   # 3-node kind cluster (1 control-plane, 2 workers)
├── target-app/                # FastAPI test app + non-root Dockerfile
├── remediator/                # Webhook server, circuit breaker, K8s actions, notifier
├── k8s/
│   ├── target-app/            # v1 healthy, v2 buggy Deployments and Service
│   ├── monitoring/            # ServiceMonitor, PrometheusRule, AlertmanagerConfig
│   └── remediator/            # ServiceAccount, Role, RoleBinding, Deployment, Service
└── scripts/chaos-test.sh      # 5xx spike and single-pod memory leak tests
```

## Local Setup

Requires `docker`, `kind`, `kubectl`, and `helm`.

### 1. Create the cluster and namespaces
```bash
kind create cluster --name kubeheal --config cluster/kind-config.yaml
kubectl create namespace app
kubectl create namespace monitoring
kubectl create namespace remediation
```

### 2. Build and deploy `target-app` (`v1`)
```bash
docker build -t target-app:v1 ./target-app
docker tag target-app:v1 target-app:v2
kind load docker-image target-app:v1 target-app:v2 --name kubeheal
kubectl apply -f k8s/target-app/deployment-v1.yaml -f k8s/target-app/service.yaml
```

### 3. Install `kube-prometheus-stack` and monitoring CRDs
```bash
helm repo add prometheus-community [https://prometheus-community.github.io/helm-charts](https://prometheus-community.github.io/helm-charts)
helm repo update
helm install monitoring prometheus-community/kube-prometheus-stack \
  --namespace monitoring \
  --set alertmanager.alertmanagerSpec.alertmanagerConfigMatcherStrategy.type=None

kubectl apply -f k8s/monitoring/
```

### 4. Build and deploy `remediator`
```bash
docker build -t remediator:v1 ./remediator
kind load docker-image remediator:v1 --name kubeheal
kubectl apply -f k8s/remediator/
```

Optional: create a Secret if you want incident reports sent to a Discord or Slack webhook (without it, reports are written to pod logs):
```bash
kubectl create secret generic remediator-webhook-secret \
  --from-literal=url="YOUR_WEBHOOK_URL" -n remediation
kubectl rollout restart deployment/remediator -n remediation
```

## Running the Tests

Tail the remediator logs in a second terminal while running either test:
```bash
kubectl logs -n remediation deploy/remediator -f
```

### 1. Automated rollback on 5xx errors
```bash
./scripts/chaos-test.sh 5xx
```
Deploys `v2` (where `/checkout` returns HTTP 500 while `/healthz` stays `200 OK`) and sends requests for 90 seconds. Once `High5xxErrorRate` fires, the bot captures the error logs, rolls back to `v1`, and the loop output switches from `HTTP 500` back to `HTTP 200`.

### 2. Memory leak rolling restart
```bash
./scripts/chaos-test.sh memory
```
Sends 5 requests to `/leak` directly against a single pod IP so Service load balancing does not split the leak unevenly. This pushes the pod to roughly 85% of its 128Mi limit and triggers a rolling restart before an OOMKill occurs.

### 3. Circuit breaker escalation
Run `./scripts/chaos-test.sh 5xx` three times within 15 minutes (waiting 60s between runs for the cooldown to expire). On the 3rd trigger, the circuit breaker opens, skips the rollback, and logs an escalation message instead.

### Sample remediator output
~~~text
============================================================
**AUTO-REMEDIATED: High5xxErrorRate on app/target-app**
Action: Rolled back app/target-app from revision 2 to revision 1.
Circuit Breaker: 1/2 attempts in last 15m.
```
Pod: target-app-7d9f8c6b4-x2k9p
2026-12-02 18:10:12 [ERROR] CRITICAL: Payment DB connection pool exhausted in release v2
```
============================================================
~~~

## RBAC Check

Confirm the bot can only touch `app` and has no permissions in cluster namespaces:
```bash
kubectl auth can-i patch deployments -n app --as=system:serviceaccount:remediation:kubeheal-remediator
# yes

kubectl auth can-i delete pods -n kube-system --as=system:serviceaccount:remediation:kubeheal-remediator
# no
```

## Known Limitations

- **In-memory circuit breaker:** Attempt counters reset if the `remediator` pod restarts. For a multi-replica production setup, this state should live in Redis.
- **Direct Deployment patching:** Patching a Deployment directly will conflict with GitOps controllers like ArgoCD if auto-sync/self-heal is enabled; in a GitOps workflow, the bot would open a revert PR instead.

## Cleanup

```bash
kind delete cluster --name kubeheal
```
