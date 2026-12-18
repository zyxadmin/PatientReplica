"""Create management accounts without adopting an existing table."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "20261217_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # An existing table must cause an error, never be dropped or silently reused.
    op.create_table(
        "admin_users",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(50), nullable=False),
        sa.Column("real_name", sa.String(50), nullable=False),
        sa.Column("phone", mysql.CHAR(11), nullable=False),
        sa.Column("email", sa.String(254), nullable=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column(
            "password_version",
            mysql.INTEGER(unsigned=True),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("status", mysql.TINYINT(), nullable=False, server_default=sa.text("1")),
        sa.Column(
            "must_change_password", sa.Boolean(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("updated_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("password_updated_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.UniqueConstraint("username", name="uq_admin_users_username"),
        sa.UniqueConstraint("phone", name="uq_admin_users_phone"),
        sa.UniqueConstraint("email", name="uq_admin_users_email"),
        sa.ForeignKeyConstraint(
            ["created_by"], ["admin_users.id"], name="fk_admin_users_created_by"
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_bin",
    )
    op.create_index("ix_admin_users_created_by", "admin_users", ["created_by"])


def downgrade() -> None:
    # No destructive offline SQL. Run only on a quiescent, isolated empty database.
    if op.get_context().as_sql:
        raise RuntimeError("Verify that admin_users is empty before downgrading online")
    if op.get_bind().scalar(sa.text("SELECT 1 FROM admin_users LIMIT 1")) is not None:
        raise RuntimeError("Refusing to drop a nonempty admin_users table")
    op.drop_table("admin_users")
