"""A cursor belongs to one account, login session, source version and compiled query."""

import base64
import hmac
import json
import re
from dataclasses import dataclass
from hashlib import sha256

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.modules.auth.tokens import Principal
from app.modules.literature.egress_protocol import valid_cursor_mark
from app.modules.literature.gateway import bad_response
from app.modules.literature.search_schema import Conditions


def invalid_cursor() -> ApplicationError:
    return ApplicationError(409, "CURSOR_INVALID", "分页已失效，请从首页重新查询")


@dataclass(frozen=True, repr=False)
class Pagination:
    cipher: Fernet
    fingerprint_key: bytes

    @classmethod
    def configured(cls, settings: Settings) -> "Pagination":
        key = settings.literature_cursor_key
        if key is None or key in (
            settings.csrf_secret,
            settings.captcha_secret,
            settings.rate_limit_secret,
        ):
            raise ApplicationError(503, "PAGINATION_UNAVAILABLE", "服务端尚未配置独立分页密钥")
        raw = key.get_secret_value()
        try:
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}=", raw):
                raise ValueError
            material = base64.urlsafe_b64decode(raw)
            if base64.urlsafe_b64encode(material).decode() != raw:
                raise ValueError
            return cls(
                Fernet(raw.encode()), hmac.digest(material, b"literature-fingerprint-v1", "sha256")
            )
        except ValueError:
            raise ApplicationError(503, "PAGINATION_UNAVAILABLE", "分页配置不可用") from None

    @staticmethod
    def scope(user: Principal, filters: Conditions, query: str, target: str) -> bytes:
        context = [
            "europe_pmc:v1:default",
            user.user_id,
            user.jti,
            target,
            filters.model_dump(),
            query,
        ]
        return sha256(json.dumps(context, sort_keys=True).encode()).digest()

    def open(self, token: str, scope: bytes) -> str:
        try:
            raw = token.encode("ascii")
            if base64.urlsafe_b64encode(base64.urlsafe_b64decode(raw)) != raw:
                raise invalid_cursor()
            data = self.cipher.decrypt(raw, ttl=900)
            if not hmac.compare_digest(data[: len(scope)], scope):
                raise invalid_cursor()
            mark = data[len(scope) :].decode()
            if not valid_cursor_mark(mark):
                raise invalid_cursor()
            return mark
        except (InvalidToken, ValueError):
            raise invalid_cursor() from None

    def issue(
        self, mark: object, scope: bytes, previous: str | None
    ) -> tuple[str | None, str | None, bool]:
        if mark is None or mark == "":
            return None, None, False
        if not isinstance(mark, str) or not valid_cursor_mark(mark):
            raise bad_response()
        if mark == previous:
            return None, None, True
        payload = scope + mark.encode()
        token = self.cipher.encrypt(payload).decode("ascii")
        identity = hmac.digest(self.fingerprint_key, payload, "sha256").hex()
        return token, identity, False
