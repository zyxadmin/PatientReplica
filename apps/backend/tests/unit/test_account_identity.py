import pytest

from app.modules.admin_users.identity import (
    normalize_email,
    normalize_phone,
    normalize_real_name,
    normalize_username,
)


def test_account_keys_and_display_values():
    assert normalize_username("  Demo_001  ") == "demo_001"
    assert normalize_username("Ab_0") == "ab_0"
    assert normalize_username("A" * 30) == "a" * 30
    assert normalize_real_name(" 张 三 ") == "张 三"
    assert normalize_real_name("李" * 50) == "李" * 50
    assert normalize_phone(" 13900000001 ") == "13900000001"
    assert normalize_email("  Demo.Name+Tag@EXAMPLE.ORG ") == "demo.name+tag@example.org"
    for missing in (None, "", "   "):
        assert normalize_email(missing) is None


@pytest.mark.parametrize(
    ("normalize", "value"),
    [
        (normalize_username, "abc"),
        (normalize_username, "a" * 31),
        (normalize_username, "test-user"),
        (normalize_username, "test 用户"),
        (normalize_username, "test１"),
        (normalize_real_name, "   "),
        (normalize_real_name, "张" * 51),
        (normalize_phone, "12900000001"),
        (normalize_phone, "1390000000"),
        (normalize_phone, "139000000011"),
        (normalize_phone, "1390000000１"),
        (normalize_phone, "+8613900000001"),
        (normalize_phone, "139 00000001"),
        (normalize_email, "not-an-email"),
        (normalize_email, "x@" + ("a" * 63 + ".") * 4 + "org"),
    ],
)
def test_rejects_invalid_account_fields(normalize, value):
    with pytest.raises(ValueError):
        normalize(value)
