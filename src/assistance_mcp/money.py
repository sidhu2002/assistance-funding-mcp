"""Exact USD handling: amounts travel as strings and are stored as integer cents."""

import re

from .errors import ValidationFailed

# [0-9], not \d: \d also matches non-ASCII digits, which int() would silently convert.
_AMOUNT = re.compile(r"^(0|[1-9][0-9]{0,8})(?:\.([0-9]{1,2}))?$")


def parse_usd(text: str) -> int:
    if not isinstance(text, str):
        raise ValidationFailed('amount must be a string such as "300.00"')
    match = _AMOUNT.fullmatch(text.strip())
    if not match:
        raise ValidationFailed(
            'amount must be digits with at most two decimals, such as "300" or "300.50"'
        )
    dollars, fraction = match.group(1), (match.group(2) or "")
    cents = int(dollars) * 100 + int(fraction.ljust(2, "0") or "0")
    if cents <= 0:
        raise ValidationFailed("amount must be greater than zero")
    return cents


def format_usd(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    dollars, rest = divmod(abs(cents), 100)
    return f"{sign}{dollars}.{rest:02d}"
