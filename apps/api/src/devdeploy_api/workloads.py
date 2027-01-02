"""Names for the running copies of a project.

Each environment and each pull request preview is its own workload, with its own
namespace, so deploying one never replaces another.
"""

from __future__ import annotations

import hashlib

DEFAULT_ENVIRONMENT = "development"
# "dd-{name}" and "{name}-svc" must both fit Kubernetes' 63-character limit.
MAX_LENGTH = 59


def workload_name(project_slug: str, suffix: str = "") -> str:
    """Join slug and suffix. Long slugs are shortened, with a hash to keep them distinct."""
    slug = "".join(c if c.isalnum() else "-" for c in project_slug.lower()).strip("-")
    if len(slug) + len(suffix) > MAX_LENGTH:
        digest = hashlib.sha256(slug.encode()).hexdigest()[:8]
        keep = MAX_LENGTH - len(suffix) - len(digest) - 1
        slug = f"{slug[:keep].rstrip('-')}-{digest}"
    return f"{slug}{suffix}"


def environment_workload(project_slug: str, environment_name: str) -> str:
    """Development keeps the plain slug; other environments add "--{environment}".

    Slugs never contain a double hyphen, so this can't match another project's slug.
    """
    if environment_name == DEFAULT_ENVIRONMENT:
        return workload_name(project_slug)
    return workload_name(project_slug, f"--{environment_name}")
