import re
import string

import pytest
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from app.core.security import (
    generate_initial_password,
    hash_password,
    validate_new_password,
    verify_password,
)


@pytest.mark.parametrize(
    "value",
    [
        "Abcdef12",
        "Abcdef!?",
        "ABCDEF1!",
        "abcdef1!",
        "Abcdef1!",
        "abcdef1_",
        "abCdef1 ",
        "aB1" + "界" * 125,
    ],
)
def test_password_accepts_any_three_classes(value):
    validate_new_password(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "Abcde1!",
        "abcdefgh",
        "ABCDEFGH",
        "12345678",
        "!!!!!!!!",
        "Abcdefgh",
        "ABCDEFG1",
        "ABCDEFG!",
        "abcdefg1",
        "abcdefg!",
        "1234567!",
        "abcdef1 ",
        "abcdef1界",
        "abcdef１!",
        "Abcdef1!\n",
        "Abcdef1!\x00",
        "Ab1" + "x" * 126,
    ],
)
def test_password_rejects_short_long_controls_and_missing_classes(value):
    with pytest.raises(ValueError):
        validate_new_password(value)


def test_initial_password_is_fresh_and_includes_every_class():
    samples = [generate_initial_password() for _ in range(32)]
    assert len(set(samples)) == len(samples)
    for password in samples:
        assert len(password) == 20
        for group in (
            string.ascii_lowercase,
            string.ascii_uppercase,
            string.digits,
            string.punctuation,
        ):
            assert set(password).intersection(group)
        validate_new_password(password)


def test_hash_is_salted_argon2id_and_verifies_exact_input():
    value = " Example_42界 "
    encoded = hash_password(value)
    second = hash_password(value)
    assert encoded != second
    for result in (encoded, second):
        assert len(result) <= 255
        match = re.fullmatch(r"\$argon2id\$v=19\$m=(\d+),t=(\d+),p=(\d+)\$([^$]+)\$([^$]+)", result)
        assert match
        assert int(match[1]) >= 19456
        assert int(match[2]) >= 2
        assert int(match[3]) >= 1
        Argon2id.verify_phc_encoded(value.encode("utf-8"), result)
        assert verify_password(value, result) is True
        for wrong in (value.strip(), value.lower(), value + "x"):
            assert verify_password(wrong, result) is False
    assert encoded.split("$")[4] != second.split("$")[4]


def test_verify_existing_password_does_not_apply_new_password_policy():
    # A preexisting password can predate the current creation policy.
    encoded = Argon2id(
        salt=b"public-test-salt", length=32, iterations=2, lanes=1, memory_cost=19456
    ).derive_phc_encoded(b"legacy")
    assert verify_password("legacy", encoded) is True
    assert verify_password("other", encoded) is False
