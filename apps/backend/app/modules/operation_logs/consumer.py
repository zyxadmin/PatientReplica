"""Dedicated Celery worker only. No API settings, session or request dependencies."""

import asyncio
import logging
from datetime import UTC

from celery.exceptions import Reject  # type: ignore[import-untyped]
from celery.signals import setup_logging  # type: ignore[import-untyped]
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.config import DatabaseSettings
from app.core.logging import JsonFormatter, logger
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.modules.operation_logs.events import Event
from app.modules.operation_logs.model import OperationLog
from app.workers.celery_app import TASK, app


@setup_logging.connect  # type: ignore[untyped-decorator]
def configure_worker(**kwargs: object) -> None:
    # Celery's default rejection/error handlers include args and raw tracebacks.
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
    root = logging.getLogger()
    root.handlers = [logging.NullHandler()]


async def store(event: Event) -> None:
    settings = DatabaseSettings()
    engine = create_engine(settings)
    try:
        async with session_factory(engine).begin() as session:
            session.add(
                OperationLog(
                    event_id=str(event.event_id),
                    operator_id=event.operator_id,
                    operator_name=event.operator_name,
                    ip_address=str(event.ip_address) if event.ip_address else None,
                    action=event.action,
                    success=event.success,
                    request_id=event.request_id,
                    details=event.details.model_dump() if event.details else None,
                    created_at=event.created_at.astimezone(UTC).replace(tzinfo=None),
                )
            )
    except IntegrityError as exc:
        args = exc.orig.args if exc.orig else ()
        if not (
            len(args) >= 2
            and args[0] == 1062
            and str(args[1]).rpartition(" for key ")[2]
            in {"'operation_logs.uq_operation_logs_event_id'", "'uq_operation_logs_event_id'"}
        ):
            raise
    finally:
        await engine.dispose()


async def consume(event: Event) -> None:
    # Keep the original delivery unacknowledged. No retry publish/ack gap.
    for delay in (1, 3, 6, 0):
        try:
            async with asyncio.timeout(10):
                await store(event)
            return
        except (SQLAlchemyError, OSError, TimeoutError):
            if not delay:
                raise
            logger.warning(
                "operation_log_retry",
                extra={
                    "fields": {
                        "event_id": str(event.event_id),
                        "request_id": event.request_id,
                        "delay": delay,
                    }
                },
            )
            await asyncio.sleep(delay)


@app.task(name=TASK, ignore_result=True, acks_late=True, reject_on_worker_lost=True)  # type: ignore[untyped-decorator]
def persist(message: object) -> None:
    fields = {}
    try:
        event = Event.model_validate(message)
        fields = {"event_id": str(event.event_id), "request_id": event.request_id}
        asyncio.run(consume(event))
    except Exception:
        logger.error("operation_log_dead", extra={"fields": fields})
        raise Reject("operation_log_dead", requeue=False) from None
