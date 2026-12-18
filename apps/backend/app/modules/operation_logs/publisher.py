"""One bounded FIFO per HTTP process. Broker failures never occupy the request pool."""

import asyncio
import os
from queue import Empty, Full, Queue
from threading import Event as Stop
from threading import Thread

from app.core.logging import logger
from app.modules.operation_logs.events import Event


def publish(message: dict[str, object]) -> None:
    # Import only here: HTTP startup and schema export need no broker settings.
    from app.workers.celery_app import DEAD, LOG_QUEUE, TASK, app

    payload = Event.model_validate(message).model_dump(mode="json")
    task = app.amqp.create_task_message(
        payload["event_id"], TASK, args=[payload], argsrepr="(redacted,)", ignore_result=True
    )
    # Use the Celery envelope with Kombu's mandatory flag, not a fire-and-forget delay().
    with app.connection_for_write(
        connect_timeout=2,
        transport_options={
            "confirm_publish": True,
            "read_timeout": 2,
            "write_timeout": 2,
            "max_retries": 0,
        },
    ) as connection:
        connection.ensure_connection(max_retries=0)
        producer = app.amqp.Producer(connection)
        producer.publish(
            task.body,
            headers=task.headers,
            **task.properties,
            serializer="json",
            delivery_mode=2,
            exchange="",
            routing_key=LOG_QUEUE.name,
            declare=[DEAD, LOG_QUEUE],
            mandatory=True,
            timeout=2,
            confirm_timeout=2,
            retry=False,
        )


def report(stage: str, event: Event | None = None) -> None:
    fields = {"stage": stage}
    if event is not None:
        fields.update(event_id=str(event.event_id), request_id=event.request_id)
    logger.warning("operation_log_unavailable", extra={"fields": fields})


class Publisher:
    def __init__(self, capacity: int = 128) -> None:
        self.pending: Queue[Event] = Queue(maxsize=capacity)
        self.stopping = Stop()
        self.thread = Thread(name="operation-log-publisher", target=self._run, daemon=True)

    def start(self) -> None:
        if not os.getenv("PR_BROKER_PASSWORD"):
            report("unconfigured")
            return
        try:
            self.thread.start()
        except RuntimeError:
            report("start")

    def submit(self, event: Event) -> None:
        if not self.thread.is_alive() or self.stopping.is_set():
            report("offline", event)
            return
        try:
            self.pending.put_nowait(event)
        except Full:
            report("full", event)

    async def close(self) -> None:
        self.stopping.set()
        if self.thread.is_alive():
            await asyncio.to_thread(self.thread.join, 3)
            if self.thread.is_alive():
                report("shutdown_timeout")

    def _run(self) -> None:
        while not self.stopping.is_set() or not self.pending.empty():
            try:
                event = self.pending.get(timeout=0.1)
            except Empty:
                continue
            for attempt in range(2):
                try:
                    publish(event.model_dump(mode="json"))
                    break
                except Exception:
                    if attempt:
                        report("publish", event)
                    else:
                        self.stopping.wait(0.2)
