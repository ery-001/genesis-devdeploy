"""Record which workload each release runs on, and default approvals to on.

Revision ID: 20270102_0010
Revises: 20261017_0009
Create Date: 2027-01-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20270102_0010"
down_revision = "20261017_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("releases", sa.Column("environment_name", sa.String(64), nullable=True))
    op.add_column("releases", sa.Column("runtime_slug", sa.String(80), nullable=True))

    # Until now every environment ran on the plain project slug, which is the
    # development workload from here on. Previews already had their own.
    op.execute(
        """
        UPDATE releases r
        SET runtime_slug = COALESCE(j.runtime_slug, p.slug),
            environment_name =
                CASE WHEN j.runtime_slug IS NULL THEN 'development' ELSE 'preview' END
        FROM projects p, releases r2
        LEFT JOIN deployment_jobs j ON j.id = r2.deployment_job_id
        WHERE r.id = r2.id AND p.id = r.project_id
        """
    )
    # A preview used to take over the project's "current" marker. Give each
    # workload without one its newest good release back.
    op.execute(
        """
        UPDATE releases r
        SET is_current = true, status = 'healthy'
        FROM (
            SELECT DISTINCT ON (project_id, runtime_slug) id, project_id, runtime_slug
            FROM releases
            WHERE status IN ('healthy', 'superseded')
            ORDER BY project_id, runtime_slug, created_at DESC
        ) newest
        WHERE r.id = newest.id
          AND NOT EXISTS (
            SELECT 1 FROM releases c
            WHERE c.project_id = newest.project_id
              AND c.runtime_slug = newest.runtime_slug
              AND c.is_current
          )
        """
    )
    op.alter_column("releases", "environment_name", nullable=False)
    op.alter_column("releases", "runtime_slug", nullable=False)
    op.create_index("ix_releases_project_runtime", "releases", ["project_id", "runtime_slug"])

    # New projects only; existing projects keep the setting they have.
    op.alter_column("projects", "approval_required_prod", server_default=sa.text("true"))


def downgrade() -> None:
    op.alter_column("projects", "approval_required_prod", server_default=sa.text("false"))
    op.drop_index("ix_releases_project_runtime", table_name="releases")
    op.drop_column("releases", "runtime_slug")
    op.drop_column("releases", "environment_name")
