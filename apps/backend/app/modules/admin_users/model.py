from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.mysql import CHAR, DATETIME, INTEGER, TINYINT
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utc_now() -> datetime:
    # MySQL DATETIME does not retain the time zone. Values in this table are UTC.
    return datetime.now(UTC).replace(tzinfo=None)


class AdminUser(Base):
    __tablename__ = "admin_users"
    __table_args__ = (
        UniqueConstraint("username", name="uq_admin_users_username"),
        UniqueConstraint("phone", name="uq_admin_users_phone"),
        UniqueConstraint("email", name="uq_admin_users_email"),
        Index("ix_admin_users_created_by", "created_by"),
        Index("ix_admin_users_active_admin", "is_admin", "status", "id"),
        CheckConstraint("is_admin IN (0,1)", name="ck_admin_users_is_admin"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin", "mysql_engine": "InnoDB"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50))
    real_name: Mapped[str] = mapped_column(String(50))
    phone: Mapped[str] = mapped_column(CHAR(11))
    email: Mapped[str | None] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255))
    password_version: Mapped[int] = mapped_column(INTEGER(unsigned=True), server_default=text("1"))
    status: Mapped[int] = mapped_column(TINYINT, server_default=text("1"))
    is_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("0"))
    version: Mapped[int] = mapped_column(INTEGER(unsigned=True), server_default=text("1"))
    must_change_password: Mapped[bool] = mapped_column(Boolean, server_default=text("0"))
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("admin_users.id", name="fk_admin_users_created_by")
    )
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), default=_utc_now, onupdate=_utc_now
    )
    password_updated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6), default=_utc_now)
