import re
from ipaddress import IPv4Network, IPv6Network
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import (
    BeforeValidator,
    Field,
    SecretStr,
    TypeAdapter,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy import URL


def _cidr(value: object) -> object:
    if isinstance(value, (IPv4Network, IPv6Network)):
        return value
    if not isinstance(value, str) or not re.fullmatch(r"[0-9A-Fa-f:.]+/[0-9]{1,3}", value):
        raise ValueError("Expected a CIDR string")
    return value


ProtectedNetworks = tuple[Annotated[IPv4Network | IPv6Network, BeforeValidator(_cidr)], ...]
PROTECTED_NETWORKS = TypeAdapter(ProtectedNetworks)


class DatabaseSettings(BaseSettings):
    """Worker-safe settings. No implicit API dotenv, Redis or signing keys."""

    model_config = SettingsConfigDict(extra="ignore", hide_input_in_errors=True)
    app_env: Literal["development", "test", "production"] = "development"
    mysql_host: str | None = Field(None, min_length=1)
    mysql_port: int = Field(3306, ge=1, le=65535)
    mysql_database: str | None = Field(None, min_length=1)
    mysql_user: str | None = Field(None, min_length=1)
    mysql_password: SecretStr | None = Field(None, min_length=1)
    mysql_server_public_key: str | None = None
    db_pool_size: int = Field(5, ge=1)
    db_max_overflow: int = Field(10, ge=0)
    db_connect_timeout: int = Field(3, ge=1, le=60)

    @model_validator(mode="after")
    def validate_database(self) -> Self:
        fields = ("mysql_host", "mysql_database", "mysql_user", "mysql_password")
        missing = [key.upper() for key in fields if getattr(self, key) is None]
        if missing and (
            self.app_env == "production"
            or len(missing) != len(fields)
            or "mysql_port" in self.model_fields_set
            or self.mysql_server_public_key is not None
        ):
            raise ValueError("Missing settings: " + ", ".join(missing))
        if self.mysql_server_public_key is not None:
            if self.app_env == "production" or self.mysql_host not in {"127.0.0.1", "::1"}:
                raise ValueError(
                    "MYSQL_SERVER_PUBLIC_KEY is limited to local development and tests"
                )
            try:
                key = load_pem_public_key(self.mysql_server_public_key.encode("ascii"))
            except ValueError:
                raise ValueError("Invalid MYSQL_SERVER_PUBLIC_KEY") from None
            if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
                raise ValueError(
                    "MYSQL_SERVER_PUBLIC_KEY requires an RSA key of at least 2048 bits"
                )
        return self

    def database_url(self) -> URL:
        if self.mysql_password is None:
            raise ValueError("MySQL connection settings are required")
        return URL.create(
            "mysql+asyncmy",
            username=self.mysql_user,
            password=self.mysql_password.get_secret_value(),
            host=self.mysql_host,
            port=self.mysql_port,
            database=self.mysql_database,
            query={"charset": "utf8mb4"},
        )


class Settings(DatabaseSettings):
    # Only None selects the legacy deployment. An invalid local path must fail closed.
    literature_egress_socket: str | None = None
    # Set by the deployment operator only after verifying the outbound firewall.
    literature_egress_verified: bool = False
    literature_cursor_key: SecretStr | None = None
    # Automatic settings decoding treats JSON null as an absent variable.
    literature_protected_networks: Annotated[ProtectedNetworks, NoDecode] = ()

    @field_validator("literature_protected_networks", mode="before")
    @classmethod
    def parse_networks(cls, value: object) -> object:
        return PROTECTED_NETWORKS.validate_json(value) if isinstance(value, str) else value

    # Opaque request ID, never a credential. Set only by the local Compose launcher.
    local_admin_request: str = Field("", pattern=r"^(?:[0-9a-f]{32})?$")
    # Unset until the shared storage and worker are ready for real intake.
    ods_storage_root: Path | None = None
    ods_dispatch_enabled: bool = False
    ods_max_upload_bytes: int | None = Field(None, ge=1)

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: str = Field("PatientReplica", min_length=1)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    redis_url: SecretStr | None = None
    captcha_secret: SecretStr | None = Field(None, min_length=32)
    rate_limit_secret: SecretStr | None = Field(None, min_length=32)
    trusted_origins: tuple[str, ...] = ()
    captcha_ttl_seconds: int = Field(120, ge=1, le=600)
    captcha_source_limit: int = Field(60, ge=1)
    captcha_binding_limit: int = Field(10, ge=1)
    captcha_window_seconds: int = Field(60, ge=1, le=3600)
    redis_timeout: float = Field(1.0, gt=0, le=5)
    jwt_active_kid: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    jwt_private_key_path: Path | None = None
    jwt_public_keys: dict[str, Path] = Field(default_factory=dict)
    jwt_issuer: str | None = None
    jwt_audience: str | None = None
    csrf_secret: SecretStr | None = Field(None, min_length=32)
    login_source_limit: int = Field(30, ge=1)
    login_window_seconds: int = Field(60, ge=1, le=3600)
    login_failure_limit: int = Field(5, ge=1)
    login_failure_window_seconds: int = Field(900, ge=1, le=86400)

    registration_captcha_limit: int = Field(10, ge=1)
    registration_limit: int = Field(10, ge=1)
    registration_window_seconds: int = Field(60, ge=1, le=3600)
    password_change_limit: int = Field(5, ge=1)
    password_change_window_seconds: int = Field(900, ge=1, le=86400)

    @model_validator(mode="after")
    def validate_captcha(self) -> Self:
        fields = ("redis_url", "captcha_secret", "rate_limit_secret", "trusted_origins")
        missing = [name.upper() for name in fields if not getattr(self, name)]
        if len(missing) == len(fields) and self.app_env != "production":
            return self
        if missing or self.redis_url is None:
            raise ValueError("Missing settings: " + ", ".join(missing))
        if self.captcha_secret == self.rate_limit_secret:
            raise ValueError("CAPTCHA_SECRET and RATE_LIMIT_SECRET must differ")
        local = {"127.0.0.1", "::1", "localhost"}
        try:
            target = urlsplit(self.redis_url.get_secret_value())
            valid = (
                target.hostname
                and target.password
                and not target.query
                and not target.fragment
                and target.port != 0
                and (target.path in {"", "/"} or target.path[1:].isdecimal())
                and (
                    target.scheme == "rediss"
                    or (
                        target.scheme == "redis"
                        and self.app_env != "production"
                        and target.hostname in local
                    )
                )
            )
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Invalid REDIS_URL")
        for origin in self.trusted_origins:
            parts = urlsplit(origin)
            if not (
                parts.hostname
                and parts.port != 0
                and parts.username is None
                and origin == f"{parts.scheme}://{parts.netloc}"
                and (
                    parts.scheme == "https"
                    or (
                        parts.scheme == "http"
                        and self.app_env == "development"
                        and parts.hostname in local
                    )
                )
            ):
                raise ValueError("Invalid TRUSTED_ORIGINS")
        return self

    @model_validator(mode="after")
    def validate_signing(self) -> Self:
        fields = (
            "jwt_active_kid",
            "jwt_private_key_path",
            "jwt_public_keys",
            "jwt_issuer",
            "jwt_audience",
            "csrf_secret",
        )
        if self.app_env != "production" and not any(getattr(self, k) for k in fields):
            return self
        missing = [k.upper() for k in fields if not getattr(self, k)]
        if missing:
            raise ValueError("Missing settings: " + ", ".join(missing))
        if self.jwt_active_kid not in self.jwt_public_keys:
            raise ValueError("JWT_ACTIVE_KID must identify a trusted JWT_PUBLIC_KEYS entry")
        if self.csrf_secret in (self.captcha_secret, self.rate_limit_secret):
            raise ValueError("CSRF_SECRET must be independent")
        if not self.trusted_origins:
            raise ValueError("JWT requires TRUSTED_ORIGINS and captcha settings")
        return self
