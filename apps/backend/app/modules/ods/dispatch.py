"""Publish only stable, committed IDs. A missing confirmation never undoes admission."""

import logging
import socket
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from amqp.exceptions import MessageNacked  # type: ignore[import-untyped]
from kombu.connection import Connection
from kombu.exceptions import OperationalError


@contextmanager
def _deadline(connection: Connection) -> Iterator[None]:
    """Bound publishing and connection teardown independently.

    py-amqp retries EAGAIN inside partial frames. Interrupt the actual socket,
    not just the asyncio waiter. The transport belongs to this one send only.
    """
    transport = connection.transport
    factory = transport.Connection
    wire: object | None = None
    closing = threading.Event()
    done = threading.Event()
    publish_expired = threading.Event()

    def track(**options: object) -> object:
        nonlocal wire
        wire = factory(**options)
        return wire

    def interrupt() -> None:
        if closing.wait(10):
            if done.wait(2):
                return
        else:
            publish_expired.set()
        while not done.is_set():
            # The public transport property initiates a connection if absent.
            raw = getattr(wire, "_transport", None)
            sock = getattr(raw, "sock", None)
            if sock is not None:
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)
            done.wait(0.05)

    transport.Connection = track
    watchdog = threading.Thread(target=interrupt, name="ods-publish-deadline")
    watchdog.start()
    try:
        yield
    except Exception as exc:
        if publish_expired.is_set() and failure_reason(exc) not in ("nack", "unroutable"):
            raise TimeoutError("AMQP exchange deadline exceeded") from exc
        raise
    finally:
        # In confirm mode publish() has already received Basic.Ack or raised.
        # A missing CloseOk cannot revoke that result or mask a Basic.Return.
        closing.set()
        try:
            connection.release()  # type: ignore[no-untyped-call]
        except Exception:
            logging.getLogger("patient_replica").warning("ods_dispatch_close_failed")
        finally:
            done.set()
            watchdog.join()
            transport.Connection = factory
            raw = getattr(wire, "_transport", None)
            sock = getattr(raw, "sock", None)
            if sock is not None:
                with suppress(OSError):
                    sock.close()


def publish(tasks: list[tuple[str, str]]) -> None:
    from app.workers.celery_app import IMPORT_QUEUE, IMPORT_TASK, app

    # py-amqp 5.4 packs a timeval even on Windows. Winsock reads the first
    # integer as milliseconds. Connection and confirm timers still use seconds.
    socket_timeout = 2000 if sys.platform == "win32" else 2
    connection = app.connection_for_write(
        connect_timeout=2,
        transport_options={
            "confirm_publish": True,
            "read_timeout": socket_timeout,
            "write_timeout": socket_timeout,
            "max_retries": 0,
        },
    )
    with _deadline(connection):
        connection.ensure_connection(max_retries=0)
        # Use the Python socket deadline too: on Linux it raises TimeoutError
        # instead of the kernel's retryable EAGAIN on truncated frame bodies.
        connection.connection.sock.settimeout(2)
        producer = app.amqp.Producer(connection)
        for task_id, message_id in tasks:
            msg = app.amqp.create_task_message(
                message_id, IMPORT_TASK, args=[task_id], ignore_result=True
            )
            producer.publish(
                msg.body,
                headers=msg.headers,
                **msg.properties,
                serializer="json",
                delivery_mode=2,
                exchange="",
                routing_key=IMPORT_QUEUE.name,
                declare=[IMPORT_QUEUE],
                mandatory=True,
                timeout=2,
                confirm_timeout=2,
                retry=False,
            )


def failure_reason(error: Exception) -> str:
    if isinstance(error, MessageNacked):
        return "nack"
    if getattr(error, "reply_code", None) == 312:
        return "unroutable"
    if isinstance(error, TimeoutError):
        return "unknown"
    if isinstance(error, (OperationalError, ConnectionError, OSError)):
        return "connection"
    return "unknown"
