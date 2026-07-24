"""Add persistent processing jobs.

Revision ID: 20260724_0002
Revises: 20260724_0001
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260724_0002"
down_revision: str | None = "20260724_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(sa.Column("content", sa.LargeBinary(), nullable=True))
        batch_op.add_column(sa.Column("webhook_url", sa.String(length=2048), nullable=True))

    op.create_table(
        "processing_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("queue_job_id", sa.String(length=100), nullable=True),
        sa.Column("active_key", sa.String(length=36), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "QUEUED",
                "PROCESSING",
                "RETRY_SCHEDULED",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
                name="jobstatus",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_processing_jobs_document_created",
        "processing_jobs",
        ["document_id", "created_at"],
    )
    op.create_index(
        "ix_processing_jobs_status_heartbeat",
        "processing_jobs",
        ["status", "heartbeat_at"],
    )
    op.create_index(
        "ix_processing_jobs_document_id", "processing_jobs", ["document_id"]
    )
    op.create_index(
        "ux_processing_jobs_active_key", "processing_jobs", ["active_key"], unique=True
    )
    op.create_index(
        "ix_processing_jobs_queue_job_id",
        "processing_jobs",
        ["queue_job_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_processing_jobs_queue_job_id", table_name="processing_jobs")
    op.drop_index("ux_processing_jobs_active_key", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_document_id", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_status_heartbeat", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_document_created", table_name="processing_jobs")
    op.drop_table("processing_jobs")
    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_column("webhook_url")
        batch_op.drop_column("content")
