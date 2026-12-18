"""Celery CLI entry point. Loading the HTTP app never opens a broker connection."""

import os
from urllib.parse import quote

from celery import Celery  # type: ignore[import-untyped]
from kombu.entity import Exchange, Queue

IMPORT_TASK = "ods.import_file"
IMPORT_QUEUE = Queue(  # type: ignore[no-untyped-call]
    "ods_imports",
    Exchange("ods_imports"),  # type: ignore[no-untyped-call]
    routing_key="ods_imports",
    durable=True,
)
TASK = "operation_logs.store"
DEAD = Queue("operation_logs.dead", durable=True)  # type: ignore[no-untyped-call]
LOG_QUEUE = Queue(  # type: ignore[no-untyped-call]
    "operation_logs",
    Exchange("operation_logs", type="direct"),  # type: ignore[no-untyped-call]
    routing_key="operation_logs",
    durable=True,
    queue_arguments={
        "x-queue-type": "quorum",
        "x-delivery-limit": 4,
        "x-dead-letter-exchange": "",
        "x-dead-letter-routing-key": DEAD.name,
    },
)

password = quote(os.environ["PR_BROKER_PASSWORD"], safe="")
if not password:
    raise ValueError("PR_BROKER_PASSWORD is required")

host = os.environ.get("PR_BROKER_HOST", "rabbitmq")
if host not in ("rabbitmq", "127.0.0.1"):
    raise ValueError("Use the internal broker or a local loopback forwarding port")
port = int(os.environ.get("PR_BROKER_PORT", "5672"))
if not 1 <= port <= 65535:
    raise ValueError("Invalid broker port")
app = Celery("patient_replica", broker=f"amqp://backend:{password}@{host}:{port}//")
app.conf.update(
    task_default_queue="backend",
    task_queues=(
        Queue("backend", Exchange("backend"), routing_key="backend"),  # type: ignore[no-untyped-call]
        LOG_QUEUE,
        IMPORT_QUEUE,
    ),
    worker_prefetch_multiplier=1,
    task_routes={IMPORT_TASK: {"queue": IMPORT_QUEUE.name}, TASK: {"queue": LOG_QUEUE.name}},
    task_create_missing_queues=False,
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"confirm_publish": True},
)


@app.task(name="backend.probe", ignore_result=True)  # type: ignore[untyped-decorator]
def probe() -> None:
    """Check routing and task execution without reading or modifying business data."""


@app.task(name=IMPORT_TASK, ignore_result=True, acks_late=True)  # type: ignore[untyped-decorator]
def import_file(task_id: str) -> None:
    import asyncio

    from app.modules.ods.import_service import run

    try:
        asyncio.run(run(int(task_id)))
    except Exception:
        # Neither DB exceptions nor workbook contents belong in a Celery traceback.
        raise RuntimeError("ODS import unavailable") from None
