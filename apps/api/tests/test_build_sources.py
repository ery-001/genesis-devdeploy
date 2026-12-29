"""Builds use the attached repo, and Flutter repos need no Dockerfile."""

from __future__ import annotations

import base64
import json
import subprocess
import uuid
from pathlib import Path

import pytest
import yaml
from sqlalchemy import delete

from devdeploy_api import build_engine, flutter_build, github_service, k8s_engine, pipeline
from devdeploy_api import source_engine
from devdeploy_api.config import Settings
from devdeploy_api.crypto_util import encrypt_secret
from devdeploy_api.db import SessionLocal
from devdeploy_api.models import Organization, Project, ProjectVariable, User

FLUTTER_PUBSPEC = "name: demo\ndependencies:\n  flutter:\n    sdk: flutter\n"


def _git(cwd: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(
        ["git", *identity, *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _resolve(context: Path, tmp_path: Path, dockerfile: str = "Dockerfile"):
    generated = tmp_path / "generated"
    generated.mkdir(exist_ok=True)
    return build_engine.resolve_dockerfile(
        context,
        dockerfile,
        generated_dir=generated,
        container_port=8123,
        health_path="/healthz",
        logs=[],
    )


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "--quiet", "-b", "main")
    (path / "file.txt").write_text("one")
    _git(path, "add", ".")
    _git(path, "commit", "--quiet", "-m", "one")
    return path


@pytest.fixture()
def project():
    with SessionLocal() as db:
        user = User(email=f"src-{uuid.uuid4().hex[:8]}@example.com")
        org = Organization(name="Src", slug=f"src-{uuid.uuid4().hex[:8]}")
        db.add_all([user, org])
        db.flush()
        row = Project(
            organization_id=org.id,
            owner_user_id=user.id,
            name="Src",
            slug=f"src-{uuid.uuid4().hex[:8]}",
            github_repo_full_name=f"acme/{uuid.uuid4().hex[:8]}",
        )
        db.add(row)
        db.commit()
        yield db, row
        db.rollback()
        db.execute(delete(Organization).where(Organization.id == org.id))
        db.execute(delete(User).where(User.id == user.id))
        db.commit()


def test_fetch_prefers_the_queued_commit_over_a_moved_branch(repo: Path, tmp_path: Path):
    first = _git(repo, "rev-parse", "HEAD")
    (repo / "file.txt").write_text("two")
    _git(repo, "commit", "--quiet", "-am", "two")

    pinned, latest = tmp_path / "pinned", tmp_path / "latest"
    pinned.mkdir()
    latest.mkdir()
    url = repo.as_uri()
    assert source_engine.fetch_commit(url, pinned, git_ref="main", commit_sha=first) == first
    assert (pinned / "file.txt").read_text() == "one"
    source_engine.fetch_commit(url, latest, git_ref="main", commit_sha=None)
    assert (latest / "file.txt").read_text() == "two"


def test_attached_repo_is_cloned_not_the_sample(monkeypatch, tmp_path: Path):
    seen = {}

    def fake_fetch(url, dest, **kwargs):
        seen.update(url=url, **kwargs)
        return "a" * 40

    monkeypatch.setattr(source_engine, "fetch_commit", fake_fetch)
    logs: list[str] = []
    with source_engine.checkout_source(
        Settings(build_context_dir=""),
        repo_full_name="acme/sample-fastapi-app",
        git_ref="main",
        commit_sha=None,
        installation_id=None,
        logs=logs,
    ) as source:
        clone = source.path
        assert clone.is_dir()
        assert source.commit_sha == "a" * 40
    assert seen["url"] == "https://github.com/acme/sample-fastapi-app.git"
    assert not clone.exists()


@pytest.mark.parametrize("name", ["acme/../x", "acme/x/y", "--upload-pack=x/y", "acme/x y"])
def test_bad_repo_names_are_rejected(name: str):
    with pytest.raises(RuntimeError, match="Invalid GitHub repository"):
        with source_engine.checkout_source(
            Settings(build_context_dir=""),
            repo_full_name=name,
            git_ref="main",
            commit_sha=None,
            installation_id=None,
            logs=[],
        ):
            pass


def test_token_stays_out_of_git_errors(tmp_path: Path):
    with pytest.raises(RuntimeError) as exc:
        source_engine.fetch_commit(
            (tmp_path / "missing").as_uri(),
            tmp_path,
            git_ref="main",
            commit_sha=None,
            token="ghs_topsecret",
        )
    assert "ghs_topsecret" not in str(exc.value)
    assert "ghs_topsecret" not in (tmp_path / ".git" / "config").read_text()


def test_flutter_repo_gets_a_generated_dockerfile(tmp_path: Path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "pubspec.yaml").write_text(FLUTTER_PUBSPEC)
    (app / ".fvmrc").write_text('{"flutter": "3.24.0"}')
    path, generated = _resolve(app, tmp_path)
    text = path.read_text()
    assert generated and not (app / "Dockerfile").exists()
    assert "--branch 3.24.0 " in text
    assert "listen 8123;" in text and "location = /healthz " in text
    assert "@" not in text.replace("@example", "")


def test_own_dockerfile_wins_and_missing_ones_are_explained(tmp_path: Path):
    app = tmp_path / "app"
    app.mkdir()
    with pytest.raises(RuntimeError, match="isn't a Flutter project"):
        _resolve(app, tmp_path)
    (app / "pubspec.yaml").write_text(FLUTTER_PUBSPEC)
    with pytest.raises(RuntimeError, match="No Dockerfile at 'docker/web'"):
        _resolve(app, tmp_path, "docker/web")
    with pytest.raises(RuntimeError, match="outside the repository"):
        _resolve(app, tmp_path, "../secret")
    (app / "Dockerfile").write_text("FROM scratch\n")
    assert _resolve(app, tmp_path) == ((app / "Dockerfile").resolve(), False)


def test_flutter_detection_and_version_ignore_unsafe_input(tmp_path: Path):
    (tmp_path / "pubspec.yaml").write_text("name: x\ndependencies:\n  path: ^1.0.0\n")
    assert not flutter_build.is_flutter_project(tmp_path)  # plain Dart package
    (tmp_path / ".fvmrc").write_text('{"flutter": "stable; curl evil"}')
    assert flutter_build.flutter_version(tmp_path) == "stable"
    with pytest.raises(ValueError):
        flutter_build.render_dockerfile(version="stable", port=80, health_path="/x { }")


def test_dart_defines_leave_secrets_out(project):
    db, row = project
    for key, value, secret in [
        ("DART_DEFINE_API_URL", "https://api.example.com", False),
        ("DART_DEFINE_KEY", "hidden", True),
        ("OTHER", "x", False),
    ]:
        db.add(
            ProjectVariable(
                project_id=row.id,
                key=key,
                value_encrypted=encrypt_secret(value),
                is_secret=secret,
                environment_name="development",
            )
        )
    db.commit()
    defines = pipeline._load_dart_defines(db, row.id, "development")
    assert defines == {"API_URL": "https://api.example.com"}
    assert json.loads(base64.b64decode(flutter_build.encode_defines(defines))) == defines


def test_fork_pull_requests_are_not_deployed(project):
    db, row = project
    repo = row.github_repo_full_name

    def event(head_repo):
        head = {"ref": "feature", "sha": "b" * 40, "repo": head_repo}
        return {
            "action": "opened",
            "repository": {"full_name": repo},
            "pull_request": {"number": 7, "head": head},
        }

    for fork in ({"full_name": "stranger/fork"}, None):
        assert github_service.handle_pull_request_event(db, event(fork), "d") is None
    job = github_service.handle_pull_request_event(db, event({"full_name": repo}), "d")
    assert job is not None and job.commit_sha == "b" * 40
    pipeline.cancel_job(db, job)


def test_failed_build_keeps_docker_output(monkeypatch):
    def fail(args, *, context, timeout, logs):
        logs.append("error: something specific")
        raise RuntimeError("Docker build failed (exit 1); see build logs")

    monkeypatch.setattr(build_engine, "docker_available", lambda: True)
    monkeypatch.setattr(build_engine, "_docker_build", fail)
    with pytest.raises(build_engine.BuildError) as exc:
        build_engine.build_and_publish(
            Settings(build_mock_mode=False, build_context_dir=""),
            project_slug="x",
            job_id=uuid.uuid4().hex,
            git_ref="main",
            repo_full_name="mock-org/sample-fastapi-app",
        )
    assert "error: something specific" in exc.value.logs


def test_env_values_survive_the_manifest():
    value = 'line1\nC:\\temp "quoted"'
    text = k8s_engine.render_manifests(
        project_slug="x", namespace="dd-x", image="x:1", env={"KEY": value}
    )
    deployment = next(d for d in yaml.safe_load_all(text) if d["kind"] == "Deployment")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert container["env"] == [{"name": "KEY", "value": value}]
