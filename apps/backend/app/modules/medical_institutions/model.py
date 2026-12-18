from datetime import datetime

from sqlalchemy import CheckConstraint, String, UniqueConstraint, text
from sqlalchemy.dialects.mysql import BIGINT, DATETIME, TINYINT
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MedicalInstitution(Base):
    __tablename__ = "medical_institution"
    __table_args__ = (
        UniqueConstraint("institution_code", name="uq_medical_institution_code"),
        UniqueConstraint("institution_name", name="uq_medical_institution_name"),
        CheckConstraint("institution_type IN (1,2,3,4,5,6,7,8,99)", name="ck_institution_type"),
        CheckConstraint("hospital_grade BETWEEN 1 AND 10", name="ck_institution_grade"),
        CheckConstraint("status IN (0,1)", name="ck_institution_status"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin", "mysql_engine": "InnoDB"},
    )

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    institution_code: Mapped[str] = mapped_column(String(32))
    institution_name: Mapped[str] = mapped_column(String(128))
    institution_type: Mapped[int] = mapped_column(TINYINT)
    hospital_grade: Mapped[int | None] = mapped_column(TINYINT)
    province: Mapped[str | None] = mapped_column(String(32))
    city: Mapped[str | None] = mapped_column(String(32))
    contact_name: Mapped[str | None] = mapped_column(String(64))
    contact_phone: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[int] = mapped_column(TINYINT, server_default=text("1"))
    remark: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DATETIME, server_default=text("CURRENT_TIMESTAMP"))
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME, server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP")
    )
