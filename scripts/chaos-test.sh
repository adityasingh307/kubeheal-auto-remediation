#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-5xx}"

if [ "$MODE" = "5xx" ]; then
  echo ">>> [1/3] Deploying buggy v2 release (causes HTTP 500 on /checkout)..."
  kubectl apply -f k8s/target-app/deployment-v2-buggy.yaml
  kubectl rollout status deployment/target-app -n app

  echo ">>> [2/3] Sending 90 seconds of traffic to /checkout from inside the cluster..."
  kubectl run chaos-curl --rm -i --restart=Never --image=curlimages/curl -n app -- sh -c '
    for i in $(seq 1 90); do
      code=$(curl -s -o /dev/null -w "%{http_code}" http://target-app.app.svc.cluster.local/checkout)
      echo "Request $i -> HTTP $code"
      sleep 1
    done
  '
  echo ">>> [3/3] Traffic test complete. Check rollout history:"
  kubectl rollout history deployment/target-app -n app

elif [ "$MODE" = "memory" ]; then
  echo ">>> Triggering memory leak on target-app (/leak x 8 calls)..."
  kubectl run chaos-mem --rm -i --restart=Never --image=curlimages/curl -n app -- sh -c '
    for i in $(seq 1 8); do
      curl -s http://target-app.app.svc.cluster.local/leak
      echo ""
      sleep 1
    done
  '
else
  echo "Usage: ./scripts/chaos-test.sh [5xx|memory]"
  exit 1
fi
