from __future__ import annotations

import json
from pathlib import Path

import pytest

from voxos_brain.trust.redaction import RULES, redact, redact_text

FIXTURES = json.loads(
    (Path(__file__).resolve().parents[2] / "shared/fixtures/redaction/cases.json").read_text("utf-8")
)["cases"]


@pytest.mark.parametrize("case", FIXTURES, ids=[c["id"] for c in FIXTURES])
def test_shared_redaction_fixture(case: dict[str, str]) -> None:
    """Phase 7 gate: the same fixtures pass in Swift (RedactorTests) and here, 100 %."""
    assert redact_text(case["text"]) == case["expected"]


def test_fixture_covers_every_rule() -> None:
    ids = {c["id"].split(".")[0] for c in FIXTURES}
    assert {r.name for r in RULES} <= ids
    assert "keep" in ids  # negatives: text that must not change


def test_redact_nested_and_secret_keys() -> None:
    data = {"token": "abc", "nested": [{"email": "a@b.co", "n": 3}], "Authorization": "Bearer x"}
    assert redact(data) == {
        "token": "[SECRET]",
        "nested": [{"email": "[EMAIL]", "n": 3}],
        "Authorization": "[SECRET]",
    }
