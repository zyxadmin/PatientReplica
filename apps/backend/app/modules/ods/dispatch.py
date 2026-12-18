"""Publish only stable, committed IDs. A missing confirmation never undoes admission."""

from app.core.logging import logger


def publish(tasks: list[tuple[str, str]]) -> None:
    from app.workers.celery_app import IMPORT_QUEUE, IMPORT_TASK, app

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


def send(tasks: list[tuple[str, str]]) -> None:
    try:
        publish(tasks)
    except Exception:
        logger.warning("ods_dispatch_unconfirmed")
