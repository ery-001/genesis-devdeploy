"""Docker/BuildKit build + local registry publish (with mock fallback)."""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from devdeploy_api import flutter_build
from devdeploy_api.config import Settings
from devdeploy_api.source_engine import checkout_source

log = logging.getLogger(__name__)

@dataclass
class BuildResult:
    digest: str
    image_tag: str
    logs: list[str] = field(default_factory=list)
    mocked: bool = False
    commit_sha: str | None = None


class BuildError(RuntimeError):
    """A failed build, carrying the output needed to see why."""

    def __init__(self, message: str, logs: list[str]) -> None:
        super().__init__(message)
        self.logs = logs


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        r = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def effective_build_mock(settings: Settings) -> bool:
    """True → mock builder. False → require real Docker (error if unavailable)."""
    if settings.build_mock_mode:
        return True
    return False


def resolve_dockerfile(
    context: Path,
    dockerfile: str,
    *,
    generated_dir: Path,
    container_port: int,
    health_path: str,
    logs: list[str],
) -> tuple[Path, bool]:
    """Return (Dockerfile, generated?): the repo's own, or one made for Flutter."""
    root = context.resolve()
    path = (root / dockerfile).resolve()
    if not path.is_relative_to(root):
        raise RuntimeError(f"Dockerfile path is outside the repository: {dockerfile}")
    if path.is_file():
        logs.append(f"Dockerfile: {dockerfile}")
        return path, False

    # Only the default path falls back, so a mistyped custom path is still reported.
    if dockerfile == "Dockerfile" and flutter_build.is_flutter_project(root):
        version = flutter_build.flutter_version(root)
        logs.append(f"Flutter project without a Dockerfile: building for web (Flutter {version})")
        generated = generated_dir / "Dockerfile"
        generated.write_text(
            flutter_build.render_dockerfile(
                version=version, port=container_port, health_path=health_path
            ),
            encoding="utf-8",
        )
        return generated, True

    raise RuntimeError(
        f"No Dockerfile at '{dockerfile}', and this isn't a Flutter project. "
        "Add a Dockerfile or correct the path in Runtime settings."
    )


def _run(
    cmd: list[str], *, cwd: Path | None = None, timeout: int = 600
) -> tuple[int, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
        check=False,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out


def _docker_build(args: list[str], *, context: Path, timeout: int, logs: list[str]) -> None:
    # Prefer buildx; use plain docker build only where buildx isn't installed.
    has_buildx = _run(["docker", "buildx", "version"], timeout=30)[0] == 0
    base = ["docker", "buildx", "build", "--load"] if has_buildx else ["docker", "build"]
    logs.append(f"$ {' '.join(base)} .")
    try:
        code, out = _run([*base, *args, "."], cwd=context, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Docker build timed out after {timeout}s") from exc
    logs.extend(out.splitlines()[-80 if code == 0 else -200 :])
    if code != 0:
        raise RuntimeError(f"Docker build failed (exit {code}); see build logs")


def _mock_digest(slug: str, job_id: str, git_ref: str) -> str:
    raw = f"{slug}:{job_id}:{git_ref}:{secrets.token_hex(8)}"
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def build_and_publish(
    settings: Settings,
    *,
    project_slug: str,
    job_id: str,
    git_ref: str,
    repo_full_name: str | None,
    dockerfile_path: str | None = "Dockerfile",
    commit_sha: str | None = None,
    installation_id: int | None = None,
    container_port: int = 8000,
    health_path: str = "/health",
    dart_defines: dict[str, str] | None = None,
) -> BuildResult:
    """Build an image and return an immutable digest.

    When BUILD_MOCK_MODE=true → faithful mock.
    When BUILD_MOCK_MODE=false → real docker buildx/build; raises if Docker missing.
    """
    logs: list[str] = []
    dockerfile = dockerfile_path or "Dockerfile"
    tag_local = f"devdeploy/{project_slug}:{job_id[:8]}"
    registry = settings.local_registry.strip().rstrip("/")
    publish_tag = f"{registry}/devdeploy/{project_slug}:{job_id[:8]}" if registry else tag_local

    if effective_build_mock(settings):
        logs.append("Using mock BuildKit (BUILD_MOCK_MODE=true)")
        logs.append(f"Dockerfile: {dockerfile}")
        logs.append(f"Context: repo={repo_full_name} ref={git_ref}")
        logs.append("Build completed successfully (mock)")
        digest = _mock_digest(project_slug, job_id, git_ref)
        if settings.aws_mock_mode:
            logs.append(f"Mock ECR push → {publish_tag}@{digest[:19]}…")
        else:
            logs.append(f"ECR push configured (real path) → {publish_tag}")
        return BuildResult(
            digest=digest,
            image_tag=publish_tag,
            logs=logs,
            mocked=True,
        )

    if not docker_available():
        raise RuntimeError(
            "BUILD_MOCK_MODE=false but Docker is unavailable. "
            "Start the daemon (dockerd) or set BUILD_MOCK_MODE=true."
        )

    logs.append("Using real Docker/BuildKit")
    try:
        with (
            checkout_source(
                settings,
                repo_full_name=repo_full_name,
                git_ref=git_ref,
                commit_sha=commit_sha,
                installation_id=installation_id,
                logs=logs,
            ) as source,
            tempfile.TemporaryDirectory(prefix="devdeploy-build-") as generated_dir,
        ):
            dockerfile_file, generated = resolve_dockerfile(
                source.path,
                dockerfile,
                generated_dir=Path(generated_dir),
                container_port=container_port,
                health_path=health_path,
                logs=logs,
            )
            args = ["-f", str(dockerfile_file), "-t", tag_local, "--progress=plain"]
            if generated:
                encoded = flutter_build.encode_defines(dart_defines)
                args += ["--build-arg", f"DART_DEFINES_B64={encoded}"]
                if dart_defines:
                    logs.append(f"Dart defines: {', '.join(sorted(dart_defines))}")
            _docker_build(
                args, context=source.path, timeout=settings.build_timeout_seconds, logs=logs
            )
            built_sha = source.commit_sha
    except Exception as exc:
        raise BuildError(str(exc), logs) from exc

    # Immutable digest from image inspect
    code, out = _run(["docker", "image", "inspect", tag_local, "--format", "{{json .RepoDigests}}"])
    digest = ""
    if code == 0 and out.strip():
        try:
            digests = json.loads(out.strip())
            if digests:
                digest = digests[0].split("@", 1)[-1]
        except json.JSONDecodeError:
            digest = ""
    if not digest:
        code, out = _run(["docker", "image", "inspect", tag_local, "--format", "{{.Id}}"])
        image_id = out.strip()
        if image_id.startswith("sha256:"):
            digest = image_id
        else:
            digest = "sha256:" + hashlib.sha256(image_id.encode()).hexdigest()

    logs.append(f"Build completed successfully — digest {digest[:19]}…")

    # Tag + push to local registry when configured
    if registry:
        code, out = _run(["docker", "tag", tag_local, publish_tag])
        logs.extend((out or "").splitlines()[-20:])
        if code != 0:
            raise RuntimeError(f"docker tag failed: {out}")
        code, out = _run(["docker", "push", publish_tag])
        logs.append(f"$ docker push {publish_tag}")
        logs.extend((out or "").splitlines()[-40:])
        if code != 0:
            # kind load still works without registry push
            logs.append(
                f"Registry push failed (exit {code}); will load image into kind directly"
            )
            publish_tag = tag_local
        else:
            # Prefer registry digest if present
            code, out = _run(
                ["docker", "image", "inspect", publish_tag, "--format", "{{index .RepoDigests 0}}"]
            )
            if code == 0 and "@" in out:
                digest = out.strip().split("@", 1)[-1]
            logs.append(f"Published {publish_tag}@{digest[:19]}…")
    else:
        publish_tag = tag_local
        logs.append(f"No local registry configured; using local tag {publish_tag}")

    if settings.aws_mock_mode:
        logs.append("AWS_MOCK_MODE=true — skipped real ECR (local registry / kind load)")
    elif settings.ecr_registry:
        ecr_tag = f"{settings.ecr_registry.rstrip('/')}/devdeploy/{project_slug}:{job_id[:8]}"
        logs.append(f"ECR push configured → {ecr_tag} (run docker push with AWS creds)")

    return BuildResult(
        digest=digest if digest.startswith("sha256:") else f"sha256:{digest}",
        image_tag=publish_tag,
        logs=logs,
        mocked=False,
        commit_sha=built_sha,
    )


def kind_load_image(image_tag: str, cluster_name: str) -> list[str]:
    """Load a local image into kind so pods can use imagePullPolicy: Never/IfNotPresent.

    Raises if the kind CLI is missing or load fails — callers that run with
    K8S_MOCK_MODE=false need the image on the node (registry push is optional).
    """
    lines: list[str] = []
    if shutil.which("kind") is None:
        raise RuntimeError(
            "kind CLI not found on PATH. Install kind "
            "(https://kind.sigs.k8s.io/) or set K8S_MOCK_MODE=true."
        )
    code, out = _run(["kind", "load", "docker-image", image_tag, "--name", cluster_name])
    lines.append(f"$ kind load docker-image {image_tag} --name {cluster_name}")
    lines.extend((out or "").splitlines()[-30:])
    if code != 0:
        raise RuntimeError(f"kind load failed: {out}")
    lines.append("Image loaded into kind node")
    return lines
