# KubeHeal — Event-Driven Kubernetes Auto-Remediation System

![CI](https://github.com/adityasingh307/kubeheal-auto-remediation/actions/workflows/ci.yml/badge.svg)
![Kubernetes](https://img.shields.io/badge/Kubernetes-kind%203--node-326CE5?logo=kubernetes&logoColor=white)
![Prometheus](https://img.shields.io/badge/Monitoring-Prometheus%20%26%20Alertmanager-E6522C?logo=prometheus&logoColor=white)
![Python](https://img.shields.io/badge/Remediator-Python%203.12%20%2F%20FastAPI-3776AB?logo=python&logoColor=white)

**KubeHeal** is a closed-loop Kubernetes self-healing platform that detects application-level regressions and resource leaks via Prometheus metrics, captures diagnostic pod logs before taking action, and executes safe, guarded remediation playbooks through the Kubernetes API.

---

## Why KubeHeal?

Native Kubernetes liveness probes only detect crashed processes. When a buggy release (`v2`) returns HTTP `500` errors on `/checkout` while `/healthz` stays `200 OK`, Kubernetes continues serving broken traffic. Similarly, waiting for a memory leak to trigger an `OOMKill` drops active user connections.

KubeHeal bridges this gap with **metric-driven, guarded automation**:
- **Automated Rollback (`High5xxErrorRate`):** Detects sustained 5xx spikes (>5% for 30s), captures failing pod logs, and rolls the Deployment back to the previous healthy ReplicaSet (`v1`).
- **Proactive Memory Containment (`HighMemoryUsage`):** Catches memory leaks at >75% of container limits and triggers a zero-downtime rolling restart before an OOMKill occurs.
- **Circuit Breaker Guardrail:** Enforces a 60s cooldown and a sliding window of max 2 auto-fixes per 15 minutes—automatically escalating to humans (`Circuit Breaker OPEN`) to prevent infinite restart loops.
- **Least-Privilege RBAC:** Scoped `ServiceAccount` + `Role` + `RoleBinding` granting access *only* to read pod logs and patch Deployments inside the `app` namespace.

---

## Architecture

```mermaid
flowchart LR
    subgraph app["Namespace: app"]
        TA["target-app (FastAPI)<br/>/checkout · /leak · /metrics"]
    end

    subgraph mon["Namespace: monitoring"]
        PROM["Prometheus<br/>(ServiceMonitor + PrometheusRule)"]
        AM["Alertmanager<br/>(AlertmanagerConfig)"]
    end

    subgraph rem["Namespace: remediation"]
        BOT["Remediator Bot (FastAPI)<br/>/webhook + Circuit Breaker"]
    end

    API["Kubernetes API Server<br/>(Least-Privilege RBAC)"]
    CHAT["Incident Report<br/>(Logs / Discord / Slack)"]

    PROM -- "1. Scrapes /metrics (15s)" --> TA
    PROM -- "2. Fires Alert (30s)" --> AM
    AM -- "3. Webhook POST" --> BOT
    BOT -- "4. Capture Logs &<br/>Rollback / Restart" --> API
    API -- "5. Heals Deployment" --> TA
    BOT -- "6. Summary + Logs<br/>(or Escalation)" --> CHAT
```

---

## Project Structure

```text
kubeheal-auto-remediation/
├── .github/workflows/ci.yml        # Ruff linting, Bash check, kubeconform, Docker builds
├── cluster/kind-config.yaml        # 3-node kind cluster (1 control-plane + 2 workers)
├── target-app/                     # Chaos-ready FastAPI app + non-root Dockerfile
├── remediator/                     # Auto-remediation engine (main, circuit_breaker, k8s_actions, notifier)
├── k8s/
│   ├── target-app/                 # v1 healthy, v2 buggy Deployments & Service
│   ├── monitoring/                 # ServiceMonitor, PrometheusRule, AlertmanagerConfig CRDs
│   └── remediator/                 # Least-privilege RBAC, Deployment, Service
├── scripts/chaos-test.sh           # Automated 5xx and single-pod memory chaos tests
└── docs/INTERVIEW_NOTES.md         # Deep-dive architecture & SRE design notes
```

---

## Quickstart

### Prerequisites
`docker`, `kind`, `kubectl`, `helm`

### 1. Spin Up Cluster & Namespaces
```bash
kind create cluster --name kubeheal --config cluster/kind-config.yaml
kubectl create namespace app
kubectl create namespace monitoring
kubectl create namespace remediation
```

### 2. Build & Deploy `target-app` (`v1`)
```bash
docker build -t target-app:v1 ./target-app
docker tag target-app:v1 target-app:v2
kind load docker-image target-app:v1 target-app:v2 --name kubeheal
kubectl apply -f k8s/target-app/deployment-v1.yaml -f k8s/target-app/service.yaml
```

### 3. Install Monitoring Stack & CRDs
```bash
helm repo add prometheus-community [https://prometheus-community.github.io/helm-charts](https://prometheus-community.github.io/helm-charts)
helm repo update
helm install monitoring prometheus-community/kube-prometheus-stack \
  --namespace monitoring \
  --set alertmanager.alertmanagerSpec.alertmanagerConfigMatcherStrategy.type=None

kubectl apply -f k8s/monitoring/
```

### 4. Build & Deploy `remediator`
```bash
docker build -t remediator:v1 ./remediator
kind load docker-image remediator:v1 --name kubeheal
kubectl apply -f k8s/remediator/
```

*(Optional)* Enable live Discord or Slack incident cards:
```bash
kubectl create secret generic remediator-webhook-secret \
  --from-literal=url="YOUR_WEBHOOK_URL" -n remediation
kubectl rollout restart deployment/remediator -n remediation
```

---

## Running Chaos Demos

Stream remediation logs in a second terminal:
```bash
kubectl logs -n remediation deploy/remediator -f
```

### Demo 1: Automated Rollback on 5xx Spike
```bash
./scripts/chaos-test.sh 5xx
```
Deploys buggy `v2`, streams requests to `/checkout`, and shows responses flipping live from `HTTP 500` back to `HTTP 200` after KubeHeal rolls back to `v1`.

### Demo 2: Proactive Memory Leak Containment
```bash
./scripts/chaos-test.sh memory
```
Injects a deterministic memory leak into a single pod (~85% of `128Mi`) and triggers a zero-downtime rolling restart before OOMKill.

### Demo 3: Circuit Breaker Escalation
Run `./scripts/chaos-test.sh 5xx` three times within 15 minutes (waiting 60s between runs for the cooldown to clear). On the 3rd incident, the circuit breaker opens (`2/2` reached), pauses auto-healing, and escalates to a human.

---

## Sample Incident Output

```text
============================================================
**AUTO-REMEDIATED: High5xxErrorRate on app/target-app**
Action: Rolled back app/target-app from revision 2 to revision 1.
Circuit Breaker: 1/2 attempts in last 15m.
```
Pod: target-app-7d9f8c6b4-x2k9p
2026-12-02 18:10:12 [ERROR] CRITICAL: Payment DB connection pool exhausted in release v2
```
============================================================
```

---

## Security Verification (Least-Privilege RBAC)

```bash
# Allowed: patch deployments inside 'app'
kubectl auth can-i patch deployments -n app --as=system:serviceaccount:remediation:kubeheal-remediator
# Output: yes

# Denied: delete pods inside 'kube-system'
kubectl auth can-i delete pods -n kube-system --as=system:serviceaccount:remediation:kubeheal-remediator
# Output: no
```

---

## Cleanup

Tear down the local cluster when finished:
```bash
kind delete cluster --name kubeheal
```

---

## Roadmap
- [x] Step 0: Multi-node `kind` cluster & namespace isolation
- [x] Step 1: Chaos-ready FastAPI `target-app` (`v1` & `v2`)
- [x] Step 2: `kube-prometheus-stack` with `ServiceMonitor`, `PrometheusRule`, & `AlertmanagerConfig`
- [x] Step 3: Python auto-remediation engine, circuit breaker, & least-privilege RBAC
- [x] Step 4: Live chaos testing & end-to-end verification
- [x] Step 5: GitHub Actions CI, architecture diagram, polished README, & interview prep docs
