"""List the actual assignments per account and department, independent of effective grants."""

import pytest

from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_changes import USERS
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = [*marks, pytest.mark.asyncio]


@pytest.mark.parametrize("status", [1, 0], ids=["enabled", "disabled"])
async def test_list_roles_by_account_and_department(api, status):
    await api.write(
        "INSERT INTO user_departments VALUES(33,1),(44,1)",
        "INSERT INTO user_roles VALUES(33,1,10),(44,1,11)",
    )
    if not status:
        await api.write(
            "UPDATE departments SET status=0 WHERE id=1",
            "UPDATE roles SET status=0 WHERE id=20",
        )

    first = {"id": "10", "name": "R1", "status": 1}
    second = {"id": "11", "name": "R2", "status": 1}
    other = {"id": "20", "name": "R1", "status": status}
    d1 = {"id": "1", "name": "D1", "status": status}
    d2 = {"id": "2", "name": "D2", "status": 1}
    expected = {
        "11": [{**d1, "roles": [first, second]}, {**d2, "roles": [other]}],
        "22": [{**d2, "roles": []}],
        "33": [{**d1, "roles": [first]}],
        "44": [{**d1, "roles": [second]}],
    }

    async def page(**params):
        data = body(await api.client.get(USERS, headers=api.admin, params=params))
        return {row["id"]: row["departments"] for row in data["items"]}

    assert await page() == expected
    # Filters select accounts without truncating their other assignments.
    for query, ids in [
        ({"department_id": "1"}, ["11", "33", "44"]),
        ({"department_id": "2"}, ["11", "22"]),
        ({"role_id": "10"}, ["11", "33"]),
        ({"department_id": "2", "role_id": "20"}, ["11"]),
        ({"department_id": "1", "role_id": "20"}, []),
    ]:
        assert await page(**query) == {uid: expected[uid] for uid in ids}

    api.calls.clear()
    subset = await page(page=2, page_size=2)
    assert len(subset) == 2
    assert subset == {uid: expected[uid] for uid in subset}
    [params] = [params for sql, params in api.calls if "user_roles" in sql.lower()]
    assert sorted(params) == sorted(map(int, subset))
