from typing import Literal

from pydantic import BaseModel


class Success[T](BaseModel):
    code: Literal["SUCCESS"]
    message: str
    data: T
    request_id: str


class ErrorResponse(BaseModel):
    code: str
    message: str
    data: None
    request_id: str
