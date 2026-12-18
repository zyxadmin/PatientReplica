"""Short-lived signed management credentials. No per-login server storage."""

import hmac
import re
import secrets
import time
from dataclasses import dataclass

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey

from app.core.config import Settings

LIFETIME = 8 * 3600
_CLAIMS = {"iss", "aud", "sub", "iat", "exp", "jti", "pwd_ver"}


def now_epoch() -> int:
    """Current UTC Unix time in whole seconds."""
    return int(time.time())


@dataclass(frozen=True, repr=False)
class Principal:
    user_id: int
    version: int
    jti: str
    expires: int


@dataclass(frozen=True, repr=False)
class KeyRing:
    active: str
    private: RSAPrivateKey
    public: dict[str, RSAPublicKey]
    issuer: str
    audience: str
    csrf_key: bytes

    def csrf(self, principal: Principal) -> str:
        message = b"admin-csrf:" + principal.jti.encode("ascii")
        return hmac.digest(self.csrf_key, message, "sha256").hex()

    def issue(self, user_id: int, version: int) -> tuple[str, Principal]:
        now = now_epoch()
        principal = Principal(user_id, version, secrets.token_urlsafe(32), now + LIFETIME)
        raw = jwt.encode(
            {
                "iss": self.issuer,
                "aud": self.audience,
                "sub": str(user_id),
                "iat": now,
                "exp": principal.expires,
                "jti": principal.jti,
                "pwd_ver": version,
            },
            self.private,
            algorithm="RS256",
            headers={"kid": self.active, "typ": "JWT"},
        )
        return raw, principal

    def verify(self, raw: str | None) -> Principal | None:
        if not raw or len(raw) > 4096 or not raw.isascii():
            return None
        try:
            header = jwt.get_unverified_header(raw)
            kid = header.get("kid")
            if not isinstance(kid, str) or kid not in self.public:
                return None
            if header != {"alg": "RS256", "typ": "JWT", "kid": kid}:
                return None
            # Compare both timestamps against one clock below, with zero leeway.
            claims = jwt.decode(
                raw,
                self.public[kid],
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.audience,
                options={
                    "require": sorted(_CLAIMS),
                    "strict_aud": True,
                    "verify_iat": False,
                    "verify_exp": False,
                },
            )
        except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError, RecursionError):
            return None
        if set(claims) != _CLAIMS or claims["iss"] != self.issuer or claims["aud"] != self.audience:
            return None
        if any(type(claims[k]) is not int for k in ("iat", "exp", "pwd_ver")):
            return None
        sub, jti = claims["sub"], claims["jti"]
        if not isinstance(sub, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", sub):
            return None
        if int(sub) >= 2**63 or not 1 <= claims["pwd_ver"] < 2**32:
            return None
        if not isinstance(jti, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", jti):
            return None
        if claims["exp"] != claims["iat"] + LIFETIME:
            return None
        if not claims["iat"] <= now_epoch() < claims["exp"]:
            return None
        return Principal(int(sub), claims["pwd_ver"], jti, claims["exp"])


def load_keys(settings: Settings) -> KeyRing | None:
    """Load local PEMs once at startup. Never use token input for file selection."""
    kid = settings.jwt_active_kid
    if kid is None:
        return None
    path = settings.jwt_private_key_path
    if not path or not settings.jwt_issuer or not settings.jwt_audience or not settings.csrf_secret:
        raise ValueError("Incomplete JWT signing configuration")
    try:
        private = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if not isinstance(private, RSAPrivateKey) or private.key_size < 2048:
            raise ValueError
        public = {}
        for name, file in settings.jwt_public_keys.items():
            key = serialization.load_pem_public_key(file.read_bytes())
            if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
                raise ValueError
            public[name] = key
        if public[kid].public_numbers() != private.public_key().public_numbers():
            raise ValueError
    except (ValueError, TypeError, OSError, KeyError):
        raise ValueError("Invalid JWT key configuration") from None
    return KeyRing(
        kid,
        private,
        public,
        settings.jwt_issuer,
        settings.jwt_audience,
        settings.csrf_secret.get_secret_value().encode(),
    )
