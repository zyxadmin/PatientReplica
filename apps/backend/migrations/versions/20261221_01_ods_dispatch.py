"""Persist ODS recovery deadlines. Only new opt-in admissions are scheduled."""

import sqlalchemy as sa
from alembic import op

revision = "20261221_01"
down_revision = "20261218_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # One atomic MySQL 8 InnoDB DDL. Incompatible names fail the whole operation.
    # If interrupted after DDL but before Alembic stamps the version, verify
    # the entire definition before accepting it as an already completed ALTER.
    if not op.get_context().as_sql and _already_applied():
        return
    op.execute("""
        ALTER TABLE raw_import_task
          ADD COLUMN triggered_by BIGINT UNSIGNED NULL,
          ADD COLUMN dispatch_attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
          ADD COLUMN next_dispatch_at DATETIME(6) NULL,
          ADD COLUMN last_confirmed_at DATETIME(6) NULL,
          ADD COLUMN lease_expires_at DATETIME(6) NULL,
          ADD INDEX ix_raw_task_dispatch (status, next_dispatch_at),
          ADD INDEX ix_raw_task_lease (status, lease_expires_at)
    """)


def _already_applied() -> bool:
    conn = op.get_bind()
    cols = {
        name: (kind, nullable, default, extra)
        for name, kind, nullable, default, extra in conn.execute(
            sa.text("""
            SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, EXTRA
            FROM information_schema.columns
            WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='raw_import_task'
            AND COLUMN_NAME IN ('triggered_by','dispatch_attempts','next_dispatch_at',
                                'last_confirmed_at','lease_expires_at')
        """)
        )
    }
    indexes = {
        i["name"]: (i["column_names"], bool(i["unique"]))
        for i in sa.inspect(conn).get_indexes("raw_import_task")
        if i["name"] in ("ix_raw_task_dispatch", "ix_raw_task_lease")
    }
    if not cols and not indexes:
        return False
    timestamp = ("datetime(6)", "YES", None, "")
    if cols != {
        "triggered_by": ("bigint unsigned", "YES", None, ""),
        "dispatch_attempts": ("tinyint unsigned", "NO", "0", ""),
        "next_dispatch_at": timestamp,
        "last_confirmed_at": timestamp,
        "lease_expires_at": timestamp,
    } or indexes != {
        "ix_raw_task_dispatch": (["status", "next_dispatch_at"], False),
        "ix_raw_task_lease": (["status", "lease_expires_at"], False),
    }:
        raise RuntimeError("Conflicting ODS recovery schema; inspect before retrying")
    return True


def downgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("Verify empty ODS tables online before downgrade")
    for name in (
        "raw_import_batch",
        "raw_file",
        "raw_import_task",
        "raw_file_sheet",
        "raw_data_record",
        "raw_import_error",
    ):
        if op.get_bind().scalar(sa.text(f"SELECT 1 FROM {name} LIMIT 1")) is not None:
            raise RuntimeError("Cannot drop populated ODS tables")
    op.execute("""
        ALTER TABLE raw_import_task
          DROP INDEX ix_raw_task_dispatch, DROP INDEX ix_raw_task_lease,
          DROP COLUMN triggered_by, DROP COLUMN dispatch_attempts,
          DROP COLUMN next_dispatch_at, DROP COLUMN last_confirmed_at,
          DROP COLUMN lease_expires_at
    """)
