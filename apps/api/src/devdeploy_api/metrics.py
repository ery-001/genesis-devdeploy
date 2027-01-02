"""Prometheus instrumentation for the API and the deployment worker.

Labels are kept low-cardinality on purpose: route templates instead of raw
paths, and no project, user or organization names. That also means /metrics
exposes no tenant data.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterator

from prometheus_client import Counter, Gauge, Histogram, start_http_server
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import REGISTRY, Collector
from sqlalchemy import func, select
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger(__name__)

QUEUE_KEY = "devdeploy:deployments"
FINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled", "rolled_back"})

HTTP_REQUESTS = Counter(
    "devdeploy_http_requests_total",
    "HTTP requests handled by the control-plane API.",
    ["method", "route", "status"],
)
HTTP_DURATION = Histogram(
    "devdeploy_http_request_duration_seconds",
    "HTTP request latency by route template.",
    ["method", "route"],
)
HTTP_IN_PROGRESS = Gauge(
    "devdeploy_http_requests_in_progress",
    "HTTP requests currently being handled.",
)
DEPLOYMENTS = Counter(
    "devdeploy_deployments_total",
    "Deployment jobs that reached a final status in this process.",
    ["status"],
)
DEPLOYMENT_DURATION = Histogram(
    "devdeploy_deployment_duration_seconds",
    "Time from build start to success or failure.",
    ["status"],
    buckets=(1, 5, 10, 20, 30, 60, 120, 300, 600, 1200),
)

# Publish zero-valued series up front so rate() and alerts work before the first event.
for _status in sorted(FINAL_STATUSES):
    DEPLOYMENTS.labels(_status)

_started: dict[uuid.UUID, float] = {}


def record_job_status(job_id: uuid.UUID, status: str) -> None:
    """Track a job's lifecycle. Call once per status transition."""
    if status == "building":
        _started[job_id] = time.monotonic()
        return
    if status not in FINAL_STATUSES:
        return
    DEPLOYMENTS.labels(status).inc()
    started = _started.pop(job_id, None)
    if started is not None and status in {"succeeded", "failed"}:
        DEPLOYMENT_DURATION.labels(status).observe(time.monotonic() - started)


def forget_job(job_id: uuid.UUID) -> None:
    """Drop timing state for a job that ended without a final transition here."""
    _started.pop(job_id, None)


class PlatformCollector(Collector):
    """Reads shared state at scrape time, so it is right whichever process deploys."""

    def describe(self) -> list[GaugeMetricFamily]:
        # Avoids touching the database when the collector is registered.
        return []

    def collect(self) -> Iterator[GaugeMetricFamily]:
        from devdeploy_api.db import SessionLocal
        from devdeploy_api.models import DeploymentJob, Release
        from devdeploy_api.pipeline import LIFECYCLE
        from devdeploy_api.redis_client import get_redis

        up = GaugeMetricFamily(
            "devdeploy_dependency_up",
            "Whether a backing service answered during this scrape.",
            labels=["dependency"],
        )

        try:
            with SessionLocal() as db:
                counts = dict(
                    db.execute(
                        select(DeploymentJob.status, func.count()).group_by(
                            DeploymentJob.status
                        )
                    ).all()
                )
                healthy = db.execute(
                    select(func.count())
                    .select_from(Release)
                    .where(Release.is_current.is_(True))
                ).scalar_one()
            jobs = GaugeMetricFamily(
                "devdeploy_deployment_jobs",
                "Deployment jobs in the database by status.",
                labels=["status"],
            )
            for status in LIFECYCLE:
                jobs.add_metric([status], counts.get(status, 0))
            yield jobs
            yield GaugeMetricFamily(
                "devdeploy_current_releases",
                "Live releases across all environments and previews.",
                value=healthy,
            )
            up.add_metric(["postgres"], 1)
        except Exception:  # noqa: BLE001 - a scrape must not fail with the database
            log.warning("metrics: database unavailable", exc_info=True)
            up.add_metric(["postgres"], 0)

        try:
            redis = get_redis()
            try:
                depth = redis.llen(QUEUE_KEY)
            finally:
                redis.close()
            yield GaugeMetricFamily(
                "devdeploy_queue_depth",
                "Deployment jobs waiting in Redis.",
                value=depth,
            )
            up.add_metric(["redis"], 1)
        except Exception:  # noqa: BLE001
            log.warning("metrics: redis unavailable", exc_info=True)
            up.add_metric(["redis"], 0)

        yield up


def register_platform_collector() -> None:
    """Register the collector once, even if the app module is imported twice."""
    if not getattr(REGISTRY, "_devdeploy_registered", False):
        REGISTRY.register(PlatformCollector())
        REGISTRY._devdeploy_registered = True  # type: ignore[attr-defined]


def start_worker_metrics(port: int) -> None:
    """Expose the worker's own counters; it has no HTTP server otherwise."""
    if port > 0:
        start_http_server(port)


class PrometheusMiddleware:
    """Pure ASGI middleware, so streaming responses (deploy logs) are not buffered."""

    def __init__(self, app: ASGIApp, *, skip: frozenset[str] = frozenset({"/metrics"})):
        self.app = app
        self.skip = skip

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in self.skip:
            await self.app(scope, receive, send)
            return

        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        started = time.perf_counter()
        HTTP_IN_PROGRESS.inc()
        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            HTTP_IN_PROGRESS.dec()
            route = route_template(scope)
            HTTP_REQUESTS.labels(scope["method"], route, str(status)).inc()
            HTTP_DURATION.labels(scope["method"], route).observe(
                time.perf_counter() - started
            )


def route_template(scope: Scope) -> str:
    """Return the matched template, or one shared label for unknown paths."""
    if scope.get("route") is None:
        return "unmatched"
    path = scope["path"]
    # Longest values first, so one id that contains another is replaced whole.
    params = sorted(
        scope.get("path_params", {}).items(), key=lambda kv: -len(str(kv[1]))
    )
    template = getattr(scope["route"], "path", None)
    if template and (not params or "{" in template) and path.count("/") == template.count("/"):
        return template
    for name, value in params:
        path = path.replace(str(value), "{" + name + "}")
    return path
