"""Shared guards for the two 20261222 revisions. Never infer an administrator."""

import re

import sqlalchemy as sa
from alembic import context, op


def preflight_upgrade(db: sa.Connection) -> None:
    """Check the whole path before MySQL implicitly commits earlier revisions' DDL."""
    migration = context.get_context()
    destination = migration.opts.get("destination_rev")
    if not destination:
        return
    current = migration.get_current_revision()
    if not current:
        # Empty installs have no accounts. Do not adopt unversioned tables.
        if sa.inspect(db).has_table("admin_users"):
            raise RuntimeError("admin_users already exists without a migration revision")
        return
    scripts = migration.script
    if current not in {r.revision for r in scripts.iterate_revisions("20261221_01", "base")}:
        return
    if isinstance(destination, str) and destination.startswith("-"):
        return
    if any(
        r.revision == "20261222_01"
        for r in scripts.iterate_revisions(destination, current, implicit_base=True)
    ):
        selected_admin(db, lock=False)


def selected_admin(db: sa.Connection, *, lock: bool) -> int | None:
    if context.is_offline_mode():
        raise RuntimeError("RBAC requires an online preflight for rbac_admin_id")
    values = [
        arg.partition("=")[2]
        for arg in context.get_x_argument()
        if arg.partition("=")[0] == "rbac_admin_id"
    ]
    suffix = " FOR UPDATE" if lock else ""
    if db.scalar(sa.text("SELECT id FROM admin_users ORDER BY id LIMIT 1" + suffix)) is None:
        if values:
            raise RuntimeError("rbac_admin_id cannot target an empty database")
        return None
    if (
        len(values) != 1
        or not re.fullmatch(r"[1-9][0-9]{0,18}", values[0])
        or int(values[0]) >= 2**63
    ):
        raise RuntimeError("Specify exactly one active account using -x rbac_admin_id=ID")
    target = int(values[0])
    status = db.scalar(
        sa.text("SELECT status FROM admin_users WHERE id=:id" + suffix), {"id": target}
    )
    if status != 1:
        raise RuntimeError("rbac_admin_id must identify an existing enabled account")
    return target


def require_empty() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("Verify empty RBAC tables online before downgrade")
    for table in (
        "admin_users",
        "departments",
        "roles",
        "user_departments",
        "user_roles",
        "role_permissions",
    ):
        if op.get_bind().scalar(sa.text(f"SELECT 1 FROM {table} LIMIT 1")) is not None:
            raise RuntimeError("Refusing to remove populated RBAC data. Restore a verified backup.")
