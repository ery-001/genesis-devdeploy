"""Releases stay with their own environment, and production needs a second person."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from test_pipeline import _auth, _project_with_repo, client  # noqa: F401

from devdeploy_api import k8s_engine, pipeline
from devdeploy_api.config import Settings
from devdeploy_api.main import app
from devdeploy_api.redis_client import get_redis
from devdeploy_api.workloads import MAX_LENGTH, environment_workload, workload_name


@pytest.fixture()
def cluster(monkeypatch):
    """What each workload is running, as the cluster would see it."""
    running: dict[str, str] = {}
    deploy, rollback = k8s_engine.deploy_to_cluster, k8s_engine.rollback_workload

    def record(real):
        def call(settings, **kwargs):
            running[kwargs["project_slug"]] = kwargs["image_tag"]
            return real(settings, **kwargs)

        return call

    monkeypatch.setattr(k8s_engine, "deploy_to_cluster", record(deploy))
    monkeypatch.setattr(k8s_engine, "rollback_workload", record(rollback))
    return running


def _deploy(client, pid: str, environment: str = "development") -> dict:  # noqa: F811
    r = client.post(f"/api/v1/projects/{pid}/deploy", json={"environment": environment})
    assert r.status_code == 201, r.text
    return r.json()


def _approve(client, pid: str, job: dict):  # noqa: F811
    return client.post(f"/api/v1/projects/{pid}/deployments/{job['id']}/approve")


def _current(client, pid: str) -> dict[str, str]:  # noqa: F811
    releases = client.get(f"/api/v1/projects/{pid}/releases").json()
    live = [r for r in releases if r["is_current"]]
    assert len({r["runtime_slug"] for r in live}) == len(live)
    return {r["environment_name"]: r["image_tag"] for r in live}


def _slug(client, pid: str) -> str:  # noqa: F811
    return client.get(f"/api/v1/projects/{pid}").json()["slug"]


def _add_member(client, role: str) -> TestClient:  # noqa: F811
    member = TestClient(app)
    email = f"member-{uuid.uuid4().hex[:8]}@example.com"
    r = member.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": "Member"},
    )
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/orgs/me/members", json={"email": email, "role": role})
    assert r.status_code == 201, r.text
    return member


def test_rollback_never_picks_a_preview(client, cluster):  # noqa: F811
    _auth(client)
    pid = _project_with_repo(client)
    slug = _slug(client, pid)
    good = _deploy(client, pid)
    preview = client.post(f"/api/v1/projects/{pid}/previews", json={"pr_number": 42})
    assert preview.json()["status"] == "ready"
    assert _current(client, pid)["development"] == good["image_tag"]

    _deploy(client, pid)
    unmerged = cluster[f"{slug}-pr-42"]
    rolled = client.post(f"/api/v1/projects/{pid}/rollback")
    assert rolled.status_code == 200, rolled.text
    assert cluster[slug] == good["image_tag"] != unmerged
    assert cluster[f"{slug}-pr-42"] == unmerged


def test_development_never_touches_production(client, cluster):  # noqa: F811
    _auth(client)
    pid = _project_with_repo(client)
    slug = _slug(client, pid)
    prod = _approve(client, pid, _deploy(client, pid, "production")).json()
    assert prod["status"] == "succeeded"

    first = _deploy(client, pid)
    _deploy(client, pid)
    assert cluster[f"{slug}--production"] == prod["image_tag"]

    # Each environment rolls back on its own history.
    assert client.post(f"/api/v1/projects/{pid}/rollback").status_code == 200
    only_one = client.post(f"/api/v1/projects/{pid}/rollback?environment=production")
    assert only_one.status_code == 400
    assert _current(client, pid) == {
        "development": first["image_tag"],
        "production": prod["image_tag"],
    }


def test_unknown_environment_is_refused(client):  # noqa: F811
    _auth(client)
    pid = _project_with_repo(client)
    for name in ("prod", "preview"):
        r = client.post(f"/api/v1/projects/{pid}/deploy", json={"environment": name})
        assert r.status_code == 400


def test_sole_owner_approval_is_audited(client):  # noqa: F811
    _auth(client)
    pid = _project_with_repo(client)
    job = _deploy(client, pid, "production")
    assert job["status"] == "pending_approval"  # on by default
    assert _approve(client, pid, job).status_code == 200
    entry = next(
        a
        for a in client.get("/api/v1/orgs/me/audit").json()
        if a["action"] == "deployment.approve"
    )
    assert "Self-approved" in entry["detail"]


def test_second_approver_is_required_when_there_is_one(client):  # noqa: F811
    _auth(client)
    pid = _project_with_repo(client)
    admin = _add_member(client, "admin")
    job = _deploy(client, pid, "production")

    refused = _approve(client, pid, job)
    assert refused.status_code == 403
    still = client.get(f"/api/v1/projects/{pid}/deployments/{job['id']}").json()
    assert still["status"] == "pending_approval"

    approved = _approve(admin, pid, job)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "succeeded"


def test_developer_cannot_switch_off_approval(client):  # noqa: F811
    _auth(client)
    pid = _project_with_repo(client)
    developer = _add_member(client, "developer")
    url = f"/api/v1/projects/{pid}"
    assert developer.patch(url, json={"approval_required_prod": False}).status_code == 403
    assert developer.patch(url, json={"description": "ok"}).status_code == 200
    assert _deploy(developer, pid, "production")["status"] == "pending_approval"


def test_deleted_jobs_do_not_block_the_queue(client):  # noqa: F811
    _auth(client)
    pid = _project_with_repo(client)
    redis = get_redis()
    try:
        redis.lpush("devdeploy:deployments", json.dumps({"id": str(uuid.uuid4())}))
        assert _deploy(client, pid)["status"] == "succeeded"
        redis.lpush("devdeploy:deployments", json.dumps({"id": str(uuid.uuid4())}))
    finally:
        redis.close()
    pipeline.worker_loop(once=True, step_delay=0)


def test_rollback_fails_loudly_when_the_cluster_is_down(monkeypatch):
    monkeypatch.setattr(k8s_engine, "kubectl_available", lambda _: False)
    with pytest.raises(RuntimeError, match="unreachable"):
        k8s_engine.rollback_workload(
            Settings(k8s_mock_mode=False), project_slug="app", image_tag="app:1"
        )


def test_workload_names_are_distinct_and_fit():
    long = "a" * 80
    names = [
        environment_workload(slug, env)
        for slug in ("app", "app-production", long, long[:-1])
        for env in ("development", "staging", "production")
    ] + [workload_name(slug, f"-pr-{n}") for slug in ("app", long) for n in (1, 12)]
    assert len(set(names)) == len(names)
    assert max(map(len, names)) <= MAX_LENGTH


def test_running_apps_never_share_a_host_port(monkeypatch):
    class Running:
        def poll(self):
            return None

    usual = k8s_engine.host_port_for_slug("app-pr-12")
    assert k8s_engine.host_port_for_slug("app-pr-21") == usual  # same letters
    monkeypatch.setitem(k8s_engine._PORT_FORWARDS, "app-pr-12", Running())
    monkeypatch.setitem(k8s_engine._PORT_FORWARD_PORTS, "app-pr-12", usual)
    assert k8s_engine.host_port_for_slug("app-pr-12") == usual
    assert k8s_engine.host_port_for_slug("app-pr-21") != usual
