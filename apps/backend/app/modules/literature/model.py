from datetime import datetime

from sqlalchemy import CheckConstraint, String, UniqueConstraint, text
from sqlalchemy.dialects.mysql import BIGINT, DATETIME, JSON, TINYINT
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

_OPTIONS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin", "mysql_engine": "InnoDB"}


class _Versioned:
    id: Mapped[int] = mapped_column(BIGINT, primary_key=True, autoincrement=True)
    version: Mapped[int] = mapped_column(server_default=text("1"))
    updated_by: Mapped[int | None] = mapped_column(BIGINT)
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), server_default=text("(UTC_TIMESTAMP(6))")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), server_default=text("(UTC_TIMESTAMP(6))")
    )


class LiteratureSource(_Versioned, Base):
    __tablename__ = "literature_source"
    __table_args__ = (
        UniqueConstraint("source_type", name="uq_literature_source_type"),
        CheckConstraint("enabled IN (0,1)", name="ck_literature_source_enabled"),
        CheckConstraint("JSON_TYPE(config) = 'OBJECT'", name="ck_literature_source_config"),
        _OPTIONS,
    )

    source_type: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[int] = mapped_column(TINYINT(1), server_default=text("0"))
    config: Mapped[dict[str, object]] = mapped_column(JSON)


class LiteratureDisease(_Versioned, Base):
    __tablename__ = "literature_disease"
    __table_args__ = (
        UniqueConstraint("name_zh", name="uq_literature_disease_name"),
        CheckConstraint("enabled IN (0,1)", name="ck_literature_disease_enabled"),
        CheckConstraint("JSON_TYPE(aliases) = 'OBJECT'", name="ck_literature_aliases"),
        CheckConstraint(
            "JSON_TYPE(keywords) = 'ARRAY' AND JSON_LENGTH(keywords) > 0",
            name="ck_literature_keywords",
        ),
        _OPTIONS,
    )

    name_zh: Mapped[str] = mapped_column(String(100, collation="utf8mb4_0900_as_ci"))
    name_en: Mapped[str | None] = mapped_column(String(255))
    aliases: Mapped[dict[str, list[str]]] = mapped_column(JSON)
    keywords: Mapped[list[str]] = mapped_column(JSON)
    enabled: Mapped[int] = mapped_column(TINYINT(1), server_default=text("1"))
