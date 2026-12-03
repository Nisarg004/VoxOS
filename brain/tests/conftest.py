from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "shared" / "fixtures"


@pytest.fixture(autouse=True)
def voxos_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Every test gets an isolated support dir; nothing touches the real ~/Library."""
    home = tmp_path / "voxos_home"
    monkeypatch.setenv("VOXOS_HOME", str(home))
    # Never read the developer's real .env or API keys in unit tests.
    monkeypatch.setenv("VOXOS_ENV_FILE", str(tmp_path / "no.env"))
    for name in ("OPENROUTER_API_KEY", "JEV_API_KEY", "SARVAM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    yield home
