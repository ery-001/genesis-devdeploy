"""Build Flutter projects for the web when the repo has no Dockerfile of its own."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

import yaml

# Project variables with this prefix become --dart-define values.
DART_DEFINE_PREFIX = "DART_DEFINE_"

_EXACT_VERSION = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?$")
_CHANNELS = {"stable", "beta"}
_HEALTH_PATH = re.compile(r"^/[A-Za-z0-9._~/-]*$")

_DOCKERFILE = r"""FROM debian:bookworm-slim AS build
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl git unzip xz-utils \
 && rm -rf /var/lib/apt/lists/*
ENV PATH=/opt/flutter/bin:$PATH CI=true
RUN git clone --quiet --depth 1 --branch @VERSION@ https://github.com/flutter/flutter.git /opt/flutter \
 && flutter config --no-analytics \
 && flutter precache --web --no-android --no-ios
WORKDIR /app
COPY . .
RUN test -d web || flutter create --platforms=web .
RUN flutter pub get
ARG DART_DEFINES_B64=e30=
RUN echo "$DART_DEFINES_B64" | base64 -d > /tmp/defines.json \
 && flutter build web --release --dart-define-from-file=/tmp/defines.json

FROM nginxinc/nginx-unprivileged:stable-alpine
COPY <<'NGINX' /etc/nginx/conf.d/default.conf
@NGINX@
NGINX
COPY --from=build /app/build/web /usr/share/nginx/html
EXPOSE @PORT@
"""

# The share proxy serves apps under /apps/<slug>/ and sends that as
# X-Forwarded-Prefix, so the base path is set per request rather than at build time.
_NGINX = r"""map $http_x_forwarded_prefix $app_base {
  default "/";
  "~^(?<prefix>(/[A-Za-z0-9._-]+)+)/?$" "$prefix/";
}
server {
  listen @PORT@;
  root /usr/share/nginx/html;
@HEALTH@
  location / {
    try_files $uri $uri/ /index.html;
    add_header Cache-Control "no-cache";
    sub_filter '<base href="/">' '<base href="$app_base">';
  }
}"""


def _load_mapping(path: Path) -> dict[str, Any]:
    # Repo content is untrusted: never follow a symlink out of the checkout.
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))  # JSON is valid YAML
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def is_flutter_project(context: Path) -> bool:
    deps = _load_mapping(context / "pubspec.yaml").get("dependencies")
    flutter = deps.get("flutter") if isinstance(deps, dict) else None
    return isinstance(flutter, dict) and flutter.get("sdk") == "flutter"


def flutter_version(context: Path) -> str:
    """Exact version from .fvmrc or pubspec.yaml, otherwise the stable channel."""
    env = _load_mapping(context / "pubspec.yaml").get("environment")
    for pinned in (
        _load_mapping(context / ".fvmrc").get("flutter"),
        env.get("flutter") if isinstance(env, dict) else None,
    ):
        if isinstance(pinned, str) and (pinned in _CHANNELS or _EXACT_VERSION.match(pinned)):
            return pinned
    return "stable"


def render_dockerfile(*, version: str, port: int, health_path: str) -> str:
    if not _HEALTH_PATH.match(health_path):
        raise ValueError(f"Health path can't be used for a Flutter build: {health_path!r}")
    # "/" is already answered by the app itself.
    health = "" if health_path == "/" else (
        f"  location = {health_path} {{\n"
        "    access_log off;\n"
        "    default_type text/plain;\n"
        '    return 200 "ok\\n";\n'
        "  }"
    )
    return (
        _DOCKERFILE.replace("@NGINX@", _NGINX)
        .replace("@HEALTH@", health)
        .replace("@VERSION@", version)
        .replace("@PORT@", str(int(port)))
    )


def encode_defines(defines: dict[str, str] | None) -> str:
    return base64.b64encode(json.dumps(defines or {}).encode()).decode()
