"""Synchronous password primitives. Call hash/verify off the async request loop."""

import secrets
import string
import unicodedata

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

_CLASSES = (string.ascii_uppercase, string.ascii_lowercase, string.digits, string.punctuation)
_ALPHABET = "".join(_CLASSES)
_HASHER = PasswordHasher(type=Type.ID, time_cost=3, memory_cost=65536, parallelism=1)


def _class_count(password: str) -> int:
    chars = set(password)
    return sum(not chars.isdisjoint(group) for group in _CLASSES)


def validate_new_password(password: str) -> None:
    """Raise ValueError for a password that does not meet the creation policy."""
    if not 8 <= len(password) <= 128 or any(unicodedata.category(c) == "Cc" for c in password):
        raise ValueError("Invalid password length or control character")
    if _class_count(password) < 3:
        raise ValueError("Password must include at least three character classes")


def generate_initial_password() -> str:
    while True:
        password = "".join(secrets.choice(_ALPHABET) for _ in range(20))
        if _class_count(password) == len(_CLASSES):
            return password


def hash_password(password: str) -> str:
    validate_new_password(password)
    return _HASHER.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    if not encoded.startswith("$argon2id$"):
        return False
    try:
        return _HASHER.verify(encoded, password)
    except (InvalidHashError, VerificationError):
        return False
