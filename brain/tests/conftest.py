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
    yield home
