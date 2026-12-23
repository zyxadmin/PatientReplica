"""Request-scoped, best-effort recording. Never pass an HTTP body or credentials."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from ipaddress import ip_address
from typing import Literal
from uuid import uuid4

from sqlalchemy import event as sql_event
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import logger
from app.modules.operation_logs.events import Event, failure_message
from app.modules.operation_logs.publisher import Publisher


def source_address(host: str | None, environment: str, proxy: str | None) -> str | None:
    # Uvicorn resolves a trusted production proxy. Vite and the local Docker
    # gateway have no such contract. Never interpret request headers here.
    if not host or "%" in host:
        return None
    try:
        address = ip_address(host)
        if address.is_loopback or address.is_unspecified or address.is_multicast:
            return None
        if environment == "development" and not address.is_global:
            return None
        if environment == "production" and (not proxy or address == ip_address(proxy)):
            return None
    except ValueError:
        return None
    return str(address)


@dataclass
class Recorder:
    publisher: Publisher
    request_id: str
    ip: str | None
    actor: tuple[int, str] | None = None
    attempts: tuple[str, ...] = ()
    outcome: Literal["pending", "committing", "committed", "failed"] = "pending"

    @asynccontextmanager
    async def transaction(
        self, sessions: async_sessionmaker[AsyncSession]
    ) -> AsyncIterator[AsyncSession]:
        """Track the actual COMMIT boundary, including a lost acknowledgement."""
        async with sessions() as session, AsyncExitStack() as hooks:
            try:
                async with session.begin():
                    yield session
                    await session.flush()
                    connection = await session.connection()
                    engine = connection.engine.sync_engine

                    def committing(current: Connection) -> None:
                        if current is connection.sync_connection:
                            self.outcome = "committing"

                    # Connection callbacks run before engine callbacks, which can
                    # still abort. Observe only our connection after those checks.
                    sql_event.listen(engine, "commit", committing)
                    hooks.callback(sql_event.remove, engine, "commit", committing)
                self.outcome = "committed"
            except DBAPIError as exc:
                if exc.orig and exc.orig.args and exc.orig.args[0] in (1205, 1213):
                    self.outcome = "pending"
                raise

    def failure(self, code: str) -> None:
        if self.outcome == "committing":
            logger.warning(
                "operation_commit_unknown", extra={"fields": {"request_id": self.request_id}}
            )
            return
        if self.outcome != "pending" or self.actor is None:
            return
        # A direct rejection response can itself fail while being sent.
        self.outcome = "failed"
        for action in self.attempts:
            reason = failure_message(action, code)
            self.result(
                action,
                *self.actor,
                False,
                {"error_code": code, "error_message": reason}
                if reason is not None
                else {"error_code": "COMMON_INTERNAL_ERROR", "error_message": "服务内部错误"},
            )

    def result(
        self,
        action: str,
        operator_id: int,
        name: str,
        success: bool,
        details: dict[str, object] | None,
    ) -> None:
        try:
            event = Event.model_validate(
                dict(
                    event_id=uuid4(),
                    operator_id=operator_id,
                    operator_name=name,
                    ip_address=self.ip,
                    action=action,
                    success=success,
                    details=details,
                    request_id=self.request_id,
                    created_at=datetime.now(UTC),
                )
            )
            self.publisher.submit(event)
        except Exception:
            logger.warning(
                "operation_log_unavailable",
                extra={"fields": {"stage": "prepare", "request_id": self.request_id}},
            )

    def success(
        self,
        action: str,
        operator_id: int,
        name: str,
        *,
        created: tuple[int, str, str] | None = None,
        institution: tuple[str, str, str] | None = None,
    ) -> None:
        try:
            details: dict[str, object] | None = None
            if created is not None:
                account_id, username, real_name = created
                details = {"id": str(account_id), "username": username, "real_name": real_name}
            if institution is not None:
                if created is not None:
                    raise ValueError("Ambiguous operation details")
                institution_id, code, title = institution
                details = {
                    "id": institution_id,
                    "institution_code": code,
                    "institution_name": title,
                }
            self.result(action, operator_id, name, True, details)
        except Exception:
            logger.warning(
                "operation_log_unavailable",
                extra={"fields": {"stage": "prepare", "request_id": self.request_id}},
            )
