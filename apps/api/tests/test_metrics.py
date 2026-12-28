"""Prometheus metrics: real counters fed by requests and pipeline runs."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from devdeploy_api import metrics
from test_pipeline import _auth, client  # noqa: F401 - shared fixture


def _value(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_metrics_endpoint_reports_dependencies(client: TestClient):  # noqa: F811
    body = client.get("/metrics")
    assert body.status_code == 200
    assert body.headers["content-type"].startswith("text/plain")
    assert 'devdeploy_dependency_up{dependency="postgres"} 1.0' in body.text
    assert 'devdeploy_dependency_up{dependency="redis"} 1.0' in body.text
    assert "devdeploy_queue_depth" in body.text
    assert 'devdeploy_deployment_jobs{status="queued"}' in body.text


def test_requests_use_route_templates(client: TestClient):  # noqa: F811
    _auth(client)
    missing = str(uuid.uuid4())
    labels = {
        "method": "GET",
        "route": "/api/v1/projects/{project_id}/metrics",
        "status": "404",
    }
    before = _value("devdeploy_http_requests_total", **labels)
    assert client.get(f"/api/v1/projects/{missing}/metrics").status_code == 404
    assert _value("devdeploy_http_requests_total", **labels) == before + 1

    client.get(f"/no-such-page-{missing}")
    assert missing not in client.get("/metrics").text


def test_deployment_outcomes_are_counted(client: TestClient):  # noqa: F811
    _auth(client)
    from test_v1_v2_features import _project_with_repo

    pid = _project_with_repo(client)
    count = "devdeploy_deployments_total"
    timed = "devdeploy_deployment_duration_seconds_count"
    ok, bad = _value(count, status="succeeded"), _value(count, status="failed")
    timed_ok = _value(timed, status="succeeded")

    assert client.post(f"/api/v1/projects/{pid}/deploy", json={}).status_code < 300
    assert _value(count, status="succeeded") == ok + 1
    assert _value(timed, status="succeeded") == timed_ok + 1

    failed = client.post(
        f"/api/v1/projects/{pid}/deploy", json={"simulate_failure": True}
    )
    assert failed.status_code < 300
    assert _value(count, status="failed") == bad + 1


def test_scrape_survives_redis_outage(client: TestClient, monkeypatch):  # noqa: F811
    def _down():
        raise ConnectionError("redis down")

    monkeypatch.setattr("devdeploy_api.redis_client.get_redis", _down)
    body = client.get("/metrics")
    assert body.status_code == 200
    assert 'devdeploy_dependency_up{dependency="redis"} 0.0' in body.text


def test_job_timing_state_is_released():
    job_id = uuid.uuid4()
    metrics.record_job_status(job_id, "building")
    metrics.forget_job(job_id)
    assert job_id not in metrics._started
