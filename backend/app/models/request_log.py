"""SQLAlchemy model for gateway request logs."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    JSON,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

if TYPE_CHECKING:
    from app.models.routing_decision import RoutingDecision

JSONB_VARIANT = JSON().with_variant(JSONB(astext_type=Text()), "postgresql")


class RequestLog(Base):
    """Durable record of gateway requests without raw prompts by default."""

    __tablename__ = "request_logs"
    __table_args__ = (
        Index("ix_request_logs_created_at_desc", desc("created_at")),
        Index("ix_request_logs_status_created_at_desc", "status", desc("created_at")),
        Index(
            "ix_request_logs_selected_model_created_at_desc",
            "selected_model",
            desc("created_at"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    requested_model: Mapped[str] = mapped_column(String(120), nullable=False)
    selected_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB_VARIANT,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    policy_name: Mapped[str | None] = mapped_column(String(60), nullable=True)
    policy_version: Mapped[str | None] = mapped_column(String(40), nullable=True)

    routing_decision: Mapped["RoutingDecision | None"] = relationship(
        back_populates="request_log",
        uselist=False,
        cascade="all, delete-orphan",
    )
