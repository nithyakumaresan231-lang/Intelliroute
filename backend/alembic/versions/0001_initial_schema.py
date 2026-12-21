"""Initial IntelliRoute database schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-20

Creates:
- model_configs
- request_logs
- routing_decisions
- resource_snapshots
- provider_health

Null semantics for provider_health:
- PostgreSQL UNIQUE constraints treat NULL values as distinct by default, which would
  allow duplicate provider-level rows where model_name IS NULL.
- In addition to uq_provider_health_provider_model_name on (provider, model_name),
  this migration creates a partial unique index uq_provider_health_provider_null_model
  on (provider) WHERE model_name IS NULL so at most one provider-level row exists.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "model_configs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("provider_model_name", sa.String(length=160), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("priority", sa.Integer(), server_default=sa.text("100"), nullable=False),
        sa.Column(
            "capability_tags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("context_window", sa.Integer(), nullable=True),
        sa.Column("estimated_memory_mb", sa.Integer(), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_configs")),
        sa.UniqueConstraint("name", name=op.f("uq_model_configs_name")),
    )
    op.create_index(
        "ix_model_configs_enabled_priority",
        "model_configs",
        ["enabled", "priority"],
        unique=False,
    )

    op.create_table(
        "provider_health",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("model_name", sa.String(length=120), nullable=True),
        sa.Column("state", sa.String(length=24), server_default=sa.text("'unknown'"), nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_latency_ms", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_health")),
        sa.UniqueConstraint(
            "provider",
            "model_name",
            name="uq_provider_health_provider_model_name",
        ),
    )
    op.create_index(
        "uq_provider_health_provider_null_model",
        "provider_health",
        ["provider"],
        unique=True,
        postgresql_where=sa.text("model_name IS NULL"),
    )

    op.create_table(
        "request_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("requested_model", sa.String(length=120), nullable=False),
        sa.Column("selected_model", sa.String(length=120), nullable=True),
        sa.Column("provider", sa.String(length=40), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "request_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("policy_name", sa.String(length=60), nullable=True),
        sa.Column("policy_version", sa.String(length=40), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_request_logs")),
    )
    op.create_index(
        "ix_request_logs_created_at_desc",
        "request_logs",
        [sa.literal_column("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_request_logs_selected_model_created_at_desc",
        "request_logs",
        ["selected_model", sa.literal_column("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_request_logs_status_created_at_desc",
        "request_logs",
        ["status", sa.literal_column("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "resource_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("cpu_percent", sa.Double(), nullable=True),
        sa.Column("memory_used_mb", sa.BigInteger(), nullable=True),
        sa.Column("memory_available_mb", sa.BigInteger(), nullable=True),
        sa.Column("gpu_available", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("gpu_utilization_percent", sa.Double(), nullable=True),
        sa.Column("gpu_memory_used_mb", sa.BigInteger(), nullable=True),
        sa.Column("gpu_memory_total_mb", sa.BigInteger(), nullable=True),
        sa.Column(
            "source",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resource_snapshots")),
    )
    op.create_index(
        "ix_resource_snapshots_captured_at_desc",
        "resource_snapshots",
        [sa.literal_column("captured_at DESC")],
        unique=False,
    )

    op.create_table(
        "routing_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("policy_name", sa.String(length=60), nullable=False),
        sa.Column("policy_version", sa.String(length=40), nullable=False),
        sa.Column("selected_model_id", sa.Uuid(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("decision_trace", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["request_logs.id"],
            name=op.f("fk_routing_decisions_request_id_request_logs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["selected_model_id"],
            ["model_configs.id"],
            name=op.f("fk_routing_decisions_selected_model_id_model_configs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_routing_decisions")),
    )
    op.create_index(
        "ix_routing_decisions_created_at_desc",
        "routing_decisions",
        [sa.literal_column("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_routing_decisions_request_id",
        "routing_decisions",
        ["request_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_routing_decisions_request_id", table_name="routing_decisions")
    op.drop_index("ix_routing_decisions_created_at_desc", table_name="routing_decisions")
    op.drop_table("routing_decisions")

    op.drop_index("ix_resource_snapshots_captured_at_desc", table_name="resource_snapshots")
    op.drop_table("resource_snapshots")

    op.drop_index("ix_request_logs_status_created_at_desc", table_name="request_logs")
    op.drop_index("ix_request_logs_selected_model_created_at_desc", table_name="request_logs")
    op.drop_index("ix_request_logs_created_at_desc", table_name="request_logs")
    op.drop_table("request_logs")

    op.drop_index(
        "uq_provider_health_provider_null_model",
        table_name="provider_health",
        postgresql_where=sa.text("model_name IS NULL"),
    )
    op.drop_table("provider_health")

    op.drop_index("ix_model_configs_enabled_priority", table_name="model_configs")
    op.drop_table("model_configs")
