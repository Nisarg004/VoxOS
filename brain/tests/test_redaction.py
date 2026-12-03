from __future__ import annotations

import pytest

from voxos_brain.trust.redaction import redact, redact_text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mail rahul.s+gst@acme-ca.co.in now", "mail [EMAIL] now"),
        ("PAN ABCPS1234K ok", "PAN [PAN] ok"),
        ("GSTIN 27ABCPS1234K1Z5 filed", "GSTIN 27**********1Z5 filed"),
        ("call +91 98765 43210", "call [PHONE]"),
        ("call 9876543210.", "call [PHONE]."),
        ("aadhaar 2345 6789 0123", "aadhaar [AADHAAR]"),
        ("card 4111 1111 1111 1111", "card [CARD]"),
        ("a/c 001234567890123", "a/c [ACCOUNT]"),
        ("Return for March 2026, amount 12500", "Return for March 2026, amount 12500"),
    ],
)
def test_redact_text(text: str, expected: str) -> None:
    assert redact_text(text) == expected


def test_redact_nested_and_secret_keys() -> None:
    data = {"token": "abc", "nested": [{"email": "a@b.co", "n": 3}], "Authorization": "Bearer x"}
    assert redact(data) == {
        "token": "[SECRET]",
        "nested": [{"email": "[EMAIL]", "n": 3}],
        "Authorization": "[SECRET]",
    }
