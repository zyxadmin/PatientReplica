from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.repository import lock_accounts
from app.modules.auth.service import Authentication, forbidden, unauthorized, unavailable
from app.modules.auth.tokens import Principal
from app.modules.operation_logs.recorder import Recorder
from app.modules.rbac.permissions import CATALOG
from app.modules.rbac.repository import grants_for


class MyPermissions(BaseModel):
    is_admin: bool
    permissions: list[str]

    def require(self, code: str) -> None:
        if code not in self.permissions:
            raise forbidden()


async def lock_authorized(
    session: AsyncSession, user: Principal, code: str
) -> tuple[str, MyPermissions]:
    """Lock the actor first, then recheck current grants before touching business objects."""
    account = (await lock_accounts(session, {user.user_id})).get(user.user_id)
    if account is None or account.status != 1 or account.password_version != user.version:
        raise unauthorized()
    access = await _access(session, user.user_id, account.is_admin, lock=True)
    access.require(code)
    return account.real_name, access


async def _access(
    session: AsyncSession, uid: int, admin: bool, *, lock: bool = False
) -> MyPermissions:
    grants = {} if admin else await grants_for(session, uid, lock=lock)
    codes = CATALOG.effective(is_admin=admin, grants=grants)
    return MyPermissions(is_admin=admin, permissions=sorted(codes))


async def resolve(
    auth: Authentication, user: Principal, log: Recorder | None = None
) -> MyPermissions:
    if auth.sessions is None:
        raise unavailable()
    try:
        async with auth.sessions() as session:
            account = await auth.checked_account(session, user)
            if log is not None:
                log.actor = (account.id, account.real_name)
            return await _access(session, user.user_id, account.is_admin)
    except (SQLAlchemyError, TimeoutError, OSError):
        raise unavailable() from None
