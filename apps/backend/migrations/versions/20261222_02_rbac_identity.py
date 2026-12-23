"""Grant one explicit administrator atomically with the completion revision."""

import sqlalchemy as sa
from alembic import op

from migrations.rbac_20261222 import require_empty, selected_admin

revision = "20261222_02"
down_revision = "20261222_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    target = selected_admin(op.get_bind(), lock=True)
    if target is None:
        # Only explicit local initialization can create the first account.
        return
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM admin_users WHERE is_admin=1 LIMIT 1 FOR UPDATE")):
        raise RuntimeError("Unexpected existing administrator. Inspect before retrying.")
    db.execute(
        sa.text("UPDATE admin_users SET is_admin=1 WHERE id=:id AND status=1"), {"id": target}
    )
    admins = db.execute(sa.text("SELECT id,status FROM admin_users WHERE is_admin=1 FOR UPDATE"))
    if admins.all() != [(target, 1)]:
        raise RuntimeError("Failed to verify rbac_admin_id")
    op.get_context().config.print_stdout(
        "RBAC initialization: selected account %s, administrators 0 -> 1", target
    )


def downgrade() -> None:
    require_empty()
