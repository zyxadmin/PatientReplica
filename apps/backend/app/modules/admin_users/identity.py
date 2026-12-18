"""Account field boundaries. Invalid values raise ValueError."""

import re

from email_validator import validate_email


def normalize_username(value: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"[a-zA-Z0-9_]{4,30}", value):
        raise ValueError("Invalid username")
    return value.lower()


def normalize_real_name(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 50:
        raise ValueError("Invalid name length")
    return value


def normalize_phone(value: str) -> str:
    value = value.strip()
    if not re.fullmatch(r"1[3-9][0-9]{9}", value):
        raise ValueError("Invalid phone number")
    return value


def normalize_email(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    address = validate_email(value.strip(), check_deliverability=False)
    # Fold only the mailbox. IDNA domains have their own normalization rules.
    mailbox = address.local_part.casefold()
    if mailbox != address.local_part:
        address = validate_email(f"{mailbox}@{address.domain}", check_deliverability=False)
    if len(address.normalized) > 254:
        raise ValueError("Invalid email length")
    return address.normalized
