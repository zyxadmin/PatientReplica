from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ApplicationError
from app.modules.admin_users.schema import AdminPage
from app.modules.admin_users.service import management_write
from app.modules.auth.service import Authentication, unavailable
from app.modules.auth.tokens import Principal
from app.modules.operation_logs.recorder import Recorder
from app.modules.rbac import directory_repository as repo
from app.modules.rbac.definition import Menu, Module
from app.modules.rbac.model import Department, Role
from app.modules.rbac.permissions import CATALOG
from app.modules.rbac.schema import (
    DepartmentCreate,
    DepartmentDetail,
    DepartmentRow,
    DirectoryEdit,
    DirectoryQuery,
    PermissionEdit,
    PermissionGroup,
    PermissionLeaf,
    PermissionMenu,
    RoleCreate,
    RoleDetail,
    RoleQuery,
    RoleRow,
)


def tree() -> list[PermissionMenu]:
    # Display order is independent of the catalog's prerequisite order.
    modules: dict[Module, list[PermissionLeaf]] = {}
    for leaf in sorted(CATALOG.ordered, key=lambda item: (item.order, item.code)):
        if leaf.module is None:
            raise ValueError(f"Missing display module for {leaf.code}")
        modules.setdefault(leaf.module, []).append(
            PermissionLeaf(code=leaf.code, name=leaf.name, requires=list(leaf.requires))
        )

    menus: dict[Menu, list[PermissionGroup]] = {}
    for module in sorted(modules):
        menus.setdefault(module.menu, []).append(
            PermissionGroup(key=module.key, name=module.name, children=modules[module])
        )
    return [
        PermissionMenu(key=menu.key, name=menu.name, children=groups)
        for menu, groups in menus.items()
    ]


def checked(codes: list[str]) -> set[str]:
    selected = set(codes)
    if len(selected) != len(codes) or not selected <= CATALOG.codes:
        raise ApplicationError(422, "INVALID_PERMISSION", "权限码重复或不存在")
    missing = {
        dep for leaf in CATALOG.ordered if leaf.code in selected for dep in leaf.requires
    } - selected
    if missing:
        raise ApplicationError(
            422, "PERMISSION_REQUIRED", "缺少前置权限：" + ", ".join(sorted(missing))
        )
    return selected


async def _detail(session: AsyncSession, item: Department | Role) -> DepartmentDetail | RoleDetail:
    if isinstance(item, Role):
        codes = await repo.codes(session, item.id)
        valid = CATALOG.effective(is_admin=False, grants={item.id: codes})
        return RoleDetail(
            **RoleRow.model_validate(item).model_dump(),
            permission_codes=sorted(valid),
            invalid_permission_codes=sorted(codes - valid),
        )
    members, roles = await repo.counts(session, item.id)
    return DepartmentDetail(
        **DepartmentRow.model_validate(item).model_dump(), member_count=members, role_count=roles
    )


async def _load[T: Department | Role](
    session: AsyncSession, model: type[T], uid: int, lock: bool = False
) -> T:
    item = await repo.get(session, model, uid, lock)
    if item is None:
        if model is Department:
            raise ApplicationError(404, "DEPARTMENT_NOT_FOUND", "部门不存在")
        raise ApplicationError(404, "ROLE_NOT_FOUND", "角色不存在")
    return item


async def _unique(session: AsyncSession, item: Role | Department, name: str) -> None:
    if await repo.duplicate(session, item, name):
        raise ApplicationError(409, "NAME_CONFLICT", "名称已被使用")


def _version(item: Role | Department, version: int) -> None:
    if item.version != version:
        raise ApplicationError(409, "VERSION_CONFLICT", "数据已更新，请刷新后重试")


@dataclass(frozen=True)
class Directory:
    auth: Authentication
    actor: Principal
    log: Recorder

    @asynccontextmanager
    async def reading(self) -> AsyncIterator[AsyncSession]:
        if self.auth.sessions is None:
            raise unavailable()
        try:
            async with self.auth.sessions() as session:
                yield session
        except (SQLAlchemyError, TimeoutError, OSError):
            raise unavailable() from None

    async def departments(self, q: DirectoryQuery) -> AdminPage[DepartmentRow]:
        async with self.reading() as session:
            total, items = await repo.page(session, Department, q)
            return AdminPage[DepartmentRow](
                page=q.page,
                page_size=q.page_size,
                total=total,
                items=[DepartmentRow.model_validate(x) for x in items],
            )

    async def roles(self, q: RoleQuery) -> AdminPage[RoleRow]:
        async with self.reading() as session:
            total, items = await repo.page(session, Role, q)
            return AdminPage[RoleRow](
                page=q.page,
                page_size=q.page_size,
                total=total,
                items=[RoleRow.model_validate(x) for x in items],
            )

    async def get(
        self, model: type[Department] | type[Role], uid: int
    ) -> DepartmentDetail | RoleDetail:
        async with self.reading() as session:
            return await _detail(session, await _load(session, model, uid))

    async def create(self, data: DepartmentCreate) -> DepartmentDetail | RoleDetail:
        action = "roles.create" if isinstance(data, RoleCreate) else "departments.create"
        async with management_write(self.auth, self.actor, self.log, {action: None}) as write:
            async with write.transaction(self.auth, self.actor) as (session, _):
                selected: set[str] = set()
                item: Department | Role
                if isinstance(data, RoleCreate):
                    did = int(data.department_id)
                    await _load(session, Department, did, True)
                    selected = checked(data.permission_codes)
                    item = Role(department_id=did)
                else:
                    item = Department()
                item.name, item.description, item.status = data.name, data.description, data.status
                await _unique(session, item, data.name)
                await repo.save(session, item)
                if selected:
                    await repo.replace(session, item.id, selected, set())
                detail = await _detail(session, item)
            write.actions[action] = {
                "id": str(item.id),
                "name": item.name,
                "status": item.status,
                "added": sorted(selected),
            }
            return detail

    async def edit(
        self, model: type[Department] | type[Role], uid: int, data: DirectoryEdit
    ) -> DepartmentDetail | RoleDetail:
        prefix = "roles." if model is Role else "departments."
        changes = data.model_dump(exclude_unset=True, exclude={"version"})

        def actions(fields: dict[str, object]) -> dict[str, dict[str, object] | None]:
            result: dict[str, dict[str, object] | None] = {}
            names = sorted(fields.keys() - {"status"})
            if names:
                result[prefix + "update"] = {"id": str(uid), "changed_fields": names}
            if "status" in fields:
                result[prefix + ("enable" if fields["status"] else "disable")] = {
                    "id": str(uid),
                    "status": fields["status"],
                }
            return result

        async with management_write(
            self.auth, self.actor, self.log, dict.fromkeys(actions(changes))
        ) as write:
            async with write.transaction(self.auth, self.actor) as (session, _):
                item = await _load(session, model, uid, True)
                _version(item, data.version)
                changes = {k: v for k, v in changes.items() if getattr(item, k) != v}
                if "name" in changes:
                    await _unique(session, item, changes["name"])
                successful = actions(changes)
                if changes:
                    for k, v in changes.items():
                        setattr(item, k, v)
                    item.version += 1
                    await repo.save(session, item)
                detail = await _detail(session, item)
            write.actions = successful
            return detail

    async def remove(self, model: type[Department] | type[Role], uid: int, version: int) -> None:
        action = "roles.delete" if model is Role else "departments.delete"
        async with management_write(self.auth, self.actor, self.log, {action: None}) as write:
            async with write.transaction(self.auth, self.actor) as (session, _):
                item = await _load(session, model, uid, True)
                _version(item, version)
                if await repo.occupied(session, item):
                    if isinstance(item, Role):
                        raise ApplicationError(409, "ROLE_IN_USE", "角色仍有成员")
                    raise ApplicationError(409, "DEPARTMENT_IN_USE", "部门仍有成员或角色")
                codes = await repo.codes(session, uid) if isinstance(item, Role) else set()
                name = item.name
                await repo.remove(session, item)
            write.actions[action] = {
                "id": str(uid),
                "name": name,
                "removed": sorted(codes),
            }

    async def grant(self, uid: int, data: PermissionEdit) -> RoleDetail:
        action = "roles.update_permissions"
        async with management_write(self.auth, self.actor, self.log, {action: None}) as write:
            async with write.transaction(self.auth, self.actor) as (session, _):
                role = await _load(session, Role, uid, True)
                _version(role, data.version)
                target = checked(data.permission_codes)
                old = await repo.codes(session, uid)
                if old != target:
                    role.version += 1
                    await repo.replace(session, uid, target - old, old - target)
                    await repo.save(session, role)
                detail = await _detail(session, role)
                assert isinstance(detail, RoleDetail)
            if old != target:
                write.actions[action] = {
                    "id": str(uid),
                    "added": sorted(target - old),
                    "removed": sorted(old - target),
                }
            else:
                write.actions.clear()
            return detail
