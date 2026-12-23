"""Membership, department-owned roles and explicit permission grants."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.mysql import DATETIME, INTEGER, TINYINT, VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

_OPTIONS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin", "mysql_engine": "InnoDB"}


class _DirectoryEntry:
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[int] = mapped_column(TINYINT, server_default=text("1"))
    version: Mapped[int] = mapped_column(INTEGER(unsigned=True), server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), server_default=text("CURRENT_TIMESTAMP(6)")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)")
    )


class Department(_DirectoryEntry, Base):
    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("name", name="uq_departments_name"),
        CheckConstraint("status IN (0,1)", name="ck_departments_status"),
        _OPTIONS,
    )


class Role(_DirectoryEntry, Base):
    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("department_id", "name", name="uq_roles_department_name"),
        UniqueConstraint("id", "department_id", name="uq_roles_id_department"),
        CheckConstraint("status IN (0,1)", name="ck_roles_status"),
        _OPTIONS,
    )
    department_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("departments.id", name="fk_roles_department")
    )


class UserDepartment(Base):
    __tablename__ = "user_departments"
    __table_args__ = (Index("ix_ud_department_user", "department_id", "user_id"), _OPTIONS)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("admin_users.id", name="fk_ud_user"), primary_key=True
    )
    department_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("departments.id", name="fk_ud_department"), primary_key=True
    )


class UserRole(Base):
    __tablename__ = "user_roles"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "department_id"],
            ["user_departments.user_id", "user_departments.department_id"],
            name="fk_ur_membership",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["role_id", "department_id"],
            ["roles.id", "roles.department_id"],
            name="fk_ur_department_role",
        ),
        Index("ix_ur_role_department_user", "role_id", "department_id", "user_id"),
        _OPTIONS,
    )
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    department_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    role_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class RolePermission(Base):
    __tablename__ = "role_permissions"
    __table_args__ = _OPTIONS
    role_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("roles.id", name="fk_rp_role", ondelete="CASCADE"), primary_key=True
    )
    permission_code: Mapped[str] = mapped_column(
        VARCHAR(100, charset="ascii", collation="ascii_bin"), primary_key=True
    )
