"""Fetch the source a deployment should build: the attached repo at its exact commit."""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from devdeploy_api.config import Settings

_REPO_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$")
_FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
_DEFAULT_SAMPLE = "sample-fastapi-app"


@dataclass
class Source:
    path: Path
    commit_sha: str | None = None


def _examples_dir() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "examples"
        if (candidate / _DEFAULT_SAMPLE).is_dir():
            return candidate
    return None


def _sample_source(repo_full_name: str | None) -> Path:
    """Mock repos have no real code, so they build the matching bundled example."""
    examples = _examples_dir()
    if examples is None:
        raise RuntimeError("Bundled examples not found. Set BUILD_CONTEXT_DIR to an app folder.")
    name = (repo_full_name or "").rsplit("/", 1)[-1]
    # Match against real folder names so the repo name never becomes a path.
    for candidate in examples.iterdir():
        if candidate.is_dir() and candidate.name == name:
            return candidate
    return examples / _DEFAULT_SAMPLE


def _git_env(repo_token: str | None) -> dict[str, str]:
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    if repo_token:
        # Passed by environment so the token is never in argv, logs or .git/config.
        basic = base64.b64encode(f"x-access-token:{repo_token}".encode()).decode()
        env |= {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
        }
    return env


def _git(args: list[str], *, cwd: Path, env: dict[str, str]) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {proc.stderr.strip()[-500:]}")
    return proc.stdout.strip()


def fetch_commit(
    url: str, dest: Path, *, git_ref: str, commit_sha: str | None, token: str | None = None
) -> str:
    """Shallow-fetch one commit into dest and return its SHA."""
    env = _git_env(token)
    # A known commit wins: the branch may have moved since the deploy was queued.
    if commit_sha and _FULL_SHA.match(commit_sha):
        target = commit_sha
    else:
        target = f"refs/heads/{git_ref}"
    _git(["init", "--quiet"], cwd=dest, env=env)
    _git(["fetch", "--quiet", "--depth=1", "--no-tags", url, target], cwd=dest, env=env)
    _git(["checkout", "--quiet", "--detach", "FETCH_HEAD"], cwd=dest, env=env)
    return _git(["rev-parse", "HEAD"], cwd=dest, env=env)


@contextmanager
def checkout_source(
    settings: Settings,
    *,
    repo_full_name: str | None,
    git_ref: str,
    commit_sha: str | None,
    installation_id: int | None,
    logs: list[str],
) -> Iterator[Source]:
    """Yield a folder holding the code to build; clones are removed afterwards."""
    if settings.build_context_dir:
        path = Path(settings.build_context_dir).expanduser()
        if not path.is_dir():
            raise RuntimeError(f"BUILD_CONTEXT_DIR is not a folder: {path}")
        logs.append(f"Source: {path} (BUILD_CONTEXT_DIR overrides the attached repo)")
        yield Source(path)
        return

    if not repo_full_name or repo_full_name.startswith("mock-org/"):
        path = _sample_source(repo_full_name)
        logs.append(f"Source: bundled example {path.name} (mock repo {repo_full_name})")
        yield Source(path)
        return

    if not _REPO_NAME.match(repo_full_name):
        raise RuntimeError(f"Invalid GitHub repository name: {repo_full_name}")
    if shutil.which("git") is None:
        raise RuntimeError("git not found on PATH; it is needed to fetch the repository")

    token = None
    if installation_id is not None and not settings.effective_github_mock:
        from devdeploy_api.github_app_auth import create_installation_token

        token = create_installation_token(settings, installation_id)["token"]

    with tempfile.TemporaryDirectory(prefix="devdeploy-src-") as tmp:
        path = Path(tmp)
        sha = fetch_commit(
            f"https://github.com/{repo_full_name}.git",
            path,
            git_ref=git_ref,
            commit_sha=commit_sha,
            token=token,
        )
        logs.append(f"Source: {repo_full_name}@{sha[:12]} ({git_ref})")
        yield Source(path, commit_sha=sha)
