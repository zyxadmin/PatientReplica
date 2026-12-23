"""Real local RabbitMQ and production publisher only, isolated from cached Celery apps."""

import asyncio
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tests.integration.ods import ods_broker
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_changes import CREATE, USERS, registration, rows
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = [*marks, pytest.mark.asyncio]


@pytest.fixture
def rabbit(seeded):
    # Reuse the pinned broker lifecycle with the actual per-case isolated DB.
    yield from ods_broker.rabbit.__wrapped__(SimpleNamespace(settings=seeded))


# Isolate the broker configuration from other tests' cached Celery apps.
SEND = """
import asyncio,json,os,sys,time
from app.modules.operation_logs.publisher import Publisher
from app.modules.operation_logs.events import Event
from app.workers.celery_app import DEAD,LOG_QUEUE,app
with app.connection_for_write(connect_timeout=4) as conn:
    assert conn.hostname=="127.0.0.1" and conn.port==int(os.environ["PR_BROKER_PORT"])
    channel=conn.channel()
    DEAD(channel).declare()
    queue=LOG_QUEUE(channel)
    queue.declare()
    assert queue.queue_declare(passive=True).message_count==0
    publisher=Publisher()
    publisher.start()
    publisher.submit(Event.model_validate(json.load(sys.stdin)))
    deadline=time.monotonic()+14
    while queue.queue_declare(passive=True).message_count==0:
        assert time.monotonic()<deadline, "Publisher did not deliver to the isolated queue"
        time.sleep(0.05)
    asyncio.run(publisher.close())
"""


async def test_registration_message_reaches_queue(api, rabbit):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "USERPROFILE", "COMSPEC", "PATHEXT"}
    }
    env.update(
        PR_BROKER_HOST="127.0.0.1", PR_BROKER_PORT=rabbit.port, PR_BROKER_PASSWORD=rabbit.password
    )
    response = await api.client.post(USERS, headers=api.admin, json=registration())
    result = body(response, 201)
    [message] = api.logs
    assert message.action == CREATE and message.success
    assert message.request_id == response.headers["x-request-id"]
    wire = message.model_dump_json()
    assert result["initial_password"] not in wire
    assert not await rows(api, "SELECT id FROM operation_logs WHERE id<>1")
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-B", "-c", SEND],
        input=wire,
        text=True,
        env=env,
        check=True,
        timeout=40,
    )
