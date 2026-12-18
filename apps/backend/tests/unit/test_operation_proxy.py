import pytest
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.modules.operation_logs.recorder import source_address


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("peer", "forwarded", "expected"),
    [
        ("10.0.1.2", "203.0.113.6", "203.0.113.6"),
        ("10.0.1.2", "2001:db8::5", "2001:db8::5"),
        ("10.0.1.2", "", None),
        ("10.0.1.2", "bogus", None),
        ("198.51.100.24", "203.0.113.6", "198.51.100.24"),
    ],
)
async def test_only_uvicorn_may_resolve_the_address(peer, forwarded, expected):
    trusted = "10.0.1.2"
    seen = []

    async def endpoint(scope, receive, send):
        seen.append(source_address(scope["client"][0], "production", trusted))

    proxy = ProxyHeadersMiddleware(endpoint, trusted_hosts=trusted)
    await proxy(
        {
            "type": "http",
            "client": (peer, 4321),
            "headers": [(b"x-forwarded-for", forwarded.encode())],
        },
        None,
        None,
    )
    assert seen == [expected]
    assert source_address("172.18.0.1", "development", None) is None
    assert source_address("127.0.0.1", "development", None) is None
