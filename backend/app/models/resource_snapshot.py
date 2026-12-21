"""SQLAlchemy model for local hardware/resource telemetry snapshots."""

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Double,
    Index,
    Text,
    Uuid,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base

JSONB_VARIANT = JSON().with_variant(JSONB(astext_type=Text()), "postgresql")


class ResourceSnapshot(Base):
    """Point-in-time host/container resource observation."""

    __tablename__ = "resource_snapshots"
    __table_args__ = (
        Index("ix_resource_snapshots_captured_at_desc", desc("captured_at")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    cpu_percent: Mapped[float | None] = mapped_column(Double, nullable=True)
    memory_used_mb: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    memory_available_mb: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    gpu_available: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    gpu_utilization_percent: Mapped[float | None] = mapped_column(Double, nullable=True)
    gpu_memory_used_mb: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    gpu_memory_total_mb: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source: Mapped[dict[str, Any]] = mapped_column(
        JSONB_VARIANT,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
