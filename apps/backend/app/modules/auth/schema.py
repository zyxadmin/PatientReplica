from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.modules.admin_users.identity import normalize_username


class CaptchaImage(BaseModel):
    captcha_id: UUID
    image_base64: str = Field(description="PNG 图像的 Base64 编码，不包含 data URI 前缀")
    expires_in: int = Field(gt=0, description="验证码有效期，单位为秒")


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str
    password: SecretStr = Field(min_length=1, max_length=128)
    captcha_id: UUID
    captcha_code: str = Field(pattern=r"^[a-zA-Z0-9]{5}$", repr=False)

    @field_validator("username")
    @classmethod
    def username_key(cls, value: str) -> str:
        return normalize_username(value)


class Identity(BaseModel):
    id: str
    username: str
    real_name: str
    csrf_token: str = Field(repr=False)
    expires_at: datetime
