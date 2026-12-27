"""Redis queue worker for deployment jobs.

Usage:
  uv run python -m devdeploy_api.worker
"""

from __future__ import annotations

from devdeploy_api.config import get_settings
from devdeploy_api.metrics import start_worker_metrics
from devdeploy_api.pipeline import worker_loop


def main() -> None:
    settings = get_settings()
    if settings.metrics_enabled:
        start_worker_metrics(settings.worker_metrics_port)
    print("DevDeploy worker listening on Redis list devdeploy:deployments", flush=True)
    worker_loop(once=False, step_delay=0.2)


if __name__ == "__main__":
    main()
