import logging
import os

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("target-app")

APP_VERSION = os.getenv("APP_VERSION", "v1")
app = FastAPI(title="KubeHeal Target App", version=APP_VERSION)

# Tally counter in memory that Prometheus reads at /metrics every 15s
HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests processed",
    ["method", "endpoint", "status", "version"],
)

leaked_memory = []


@app.middleware("http")
async def record_metrics(request: Request, call_next):
    response = await call_next(request)
    if request.url.path != "/metrics":
        HTTP_REQUESTS.labels(
            method=request.method,
            endpoint=request.url.path,
            status=str(response.status_code),
            version=APP_VERSION,
        ).inc()
    return response


@app.get("/")
def root():
    return {"service": "target-app", "version": APP_VERSION, "status": "healthy"}


# Stays 200 OK even in buggy v2 so native K8s thinks the pod is fine (proving why we need our bot)
@app.get("/healthz")
def healthz():
    return {"status": "ok"}


# Works in v1, throws 500 errors in v2 to simulate a broken release
@app.get("/checkout")
def checkout():
    if APP_VERSION == "v2":
        logger.error("CRITICAL: Payment DB connection pool exhausted in release v2")
        return Response(
            content='{"error": "Internal checkout failure in v2"}',
            status_code=500,
            media_type="application/json",
        )
    logger.info("Checkout processed successfully")
    return {"status": "order_confirmed", "version": APP_VERSION}


# Grabs 15MB of RAM per call to trigger our high-memory alert on demand
@app.get("/leak")
def leak():
    leaked_memory.append(bytearray(15 * 1024 * 1024))
    approx_mb = len(leaked_memory) * 15
    logger.warning(f"Memory leak simulated: ~{approx_mb}MB retained in memory")
    return {"status": "leaked", "retained_mb": approx_mb}


@app.get("/metrics")
def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
