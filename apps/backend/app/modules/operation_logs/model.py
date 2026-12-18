from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, Index, String, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class OperationLog(Base):
    __tablename__ = "operation_logs"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_operation_logs_event_id"),
        Index("ix_operation_logs_time", "created_at", "id"),
        Index("ix_operation_logs_operator", "operator_id", "created_at", "id"),
        Index("ix_operation_logs_action", "action", "created_at", "id"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin", "mysql_engine": "InnoDB"},
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(36))
    operator_id: Mapped[int] = mapped_column(BigInteger)
    operator_name: Mapped[str] = mapped_column(String(50))
    ip_address: Mapped[str | None] = mapped_column(String(45))
    action: Mapped[str] = mapped_column(String(80))
    success: Mapped[bool] = mapped_column(Boolean)
    details: Mapped[dict[str, object] | None] = mapped_column(JSON(none_as_null=True))
    request_id: Mapped[str] = mapped_column(String(32))
    # Event time in UTC. Never default to the consumer's clock.
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6))
