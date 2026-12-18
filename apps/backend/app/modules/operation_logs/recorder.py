"""Request-scoped, best-effort recording. Never pass an HTTP body or credentials."""

from dataclasses import dataclass
from datetime import UTC, datetime
from ipaddress import ip_address
from uuid import uuid4

from app.core.logging import logger
from app.modules.operation_logs.events import Event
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


@dataclass(frozen=True)
class Recorder:
    publisher: Publisher
    request_id: str
    ip: str | None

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
            at = datetime.now(UTC)
            details = None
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
            event = Event.model_validate(
                dict(
                    event_id=uuid4(),
                    operator_id=operator_id,
                    operator_name=name,
                    ip_address=self.ip,
                    action=action,
                    success=True,
                    details=details,
                    request_id=self.request_id,
                    created_at=at,
                )
            )
            self.publisher.submit(event)
        except Exception:
            logger.warning(
                "operation_log_unavailable",
                extra={"fields": {"stage": "prepare", "request_id": self.request_id}},
            )
