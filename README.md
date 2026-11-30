# KubeHeal: Event-Driven Kubernetes Auto-Remediation Engine

An event-driven Site Reliability Engineering (SRE) remediation system that detects application and resource anomalies via Prometheus/Alertmanager, captures failing pod logs, executes automated Kubernetes recovery playbooks (rollbacks & memory-pressure containment), and enforces a circuit breaker to prevent infinite remediation loops.

## Architecture
*(Diagram coming in Step 5)*

1. **Target Workload (`app` namespace):** FastAPI microservice exposing Prometheus metrics (`/metrics`) and chaos endpoints (`/checkout`, `/leak`).
2. **Observability (`monitoring` namespace):** `kube-prometheus-stack` with `ServiceMonitor`, `PrometheusRule`, and `AlertmanagerConfig` CRDs.
3. **Remediation Engine (`remediation` namespace):** FastAPI webhook receiver using least-privilege RBAC and a sliding-window circuit breaker.

## Build Progress
- [x] Step 0: Multi-node `kind` cluster (1 control-plane, 2 workers) & namespace isolation
- [x] Step 1: Chaos-ready target microservice (`v1` stable & `v2` buggy)
- [ ] Step 2: Prometheus, Alertmanager & custom `PrometheusRule` CRDs
- [ ] Step 3: Python auto-remediation engine with RBAC & circuit breaker
- [ ] Step 4: Slack/Discord incident reporting & chaos testing
- [ ] Step 5: GitHub Actions CI, architecture diagram & demo recording
