"""R7: exact cent arithmetic."""

import pytest

from assistance_mcp.errors import ValidationFailed
from assistance_mcp.money import format_usd, parse_usd


@pytest.mark.parametrize("text, cents", [
    ("300", 30000), ("300.5", 30050), ("300.50", 30050), ("0.01", 1), ("0.1", 10),
    ("999999999.99", 99999999999), (" 12.34 ", 1234),
])
def test_parse_valid(text, cents):
    assert parse_usd(text) == cents


@pytest.mark.parametrize("text", [
    "0", "0.00", "-5", "+5", "1.999", "abc", "", " ", "$300", "1,000", "1e3", "01", ".50", "5.", "5.0.0",
    "1234567890", "0x10", "1_000", "NaN", "Infinity", "1\u0663", "\uff13\uff10\uff10", "3 00",
])
def test_parse_invalid(text):
    with pytest.raises(ValidationFailed):
        parse_usd(text)


@pytest.mark.parametrize("value", [300, 300.0, None])
def test_parse_refuses_non_strings(value):
    with pytest.raises(ValidationFailed):
        parse_usd(value)


def test_no_float_drift():
    assert parse_usd("0.10") + parse_usd("0.20") == 30


@pytest.mark.parametrize("cents, text", [(30000, "300.00"), (5, "0.05"), (0, "0.00"), (1234, "12.34")])
def test_format(cents, text):
    assert format_usd(cents) == text
