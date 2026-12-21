"""SQLAlchemy model for explainable routing decision records."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
    desc,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

if TYPE_CHECKING:
    from app.models.model_config import ModelConfig
    from app.models.request_log import RequestLog

JSONB_VARIANT = JSON().with_variant(JSONB(astext_type=Text()), "postgresql")


class RoutingDecision(Base):
    """Explainable candidate evaluation record linked to a gateway request."""

    __tablename__ = "routing_decisions"
    __table_args__ = (
        Index("ix_routing_decisions_request_id", "request_id", unique=True),
        Index("ix_routing_decisions_created_at_desc", desc("created_at")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("request_logs.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    policy_name: Mapped[str] = mapped_column(String(60), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(40), nullable=False)
    selected_model_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("model_configs.id", ondelete="SET NULL"),
        nullable=True,
    )
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    decision_trace: Mapped[dict[str, Any]] = mapped_column(
        JSONB_VARIANT,
        nullable=False,
    )

    request_log: Mapped["RequestLog"] = relationship(
        back_populates="routing_decision",
    )
    selected_model: Mapped["ModelConfig | None"] = relationship(
        back_populates="routing_decisions",
    )
