"""Per-app tier preference (PRD §12 Phase 5, ADR-0015): what each app's base tier (T2 Accessibility or T3 DOM)
delivered recently, learned from every step.

The preference never skips a tier (the Phase 5 gate audits that): when an app's base tier found nothing in
each of its last `WINDOW` steps and vision (T4) then succeeded, the base tier is still tried, but with one
look instead of waiting out the whole step timeout. Any base-tier success resets it.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

WINDOW = 3
NOT_FOUND = "target not found"


class TierMemory:
    def __init__(self, path: Path | None = None) -> None:
        self._db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        self._lock = threading.Lock()
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS tier_outcomes (bundle_id TEXT NOT NULL, ts REAL NOT NULL, "
            "base_tier TEXT NOT NULL, base_result TEXT NOT NULL, vision_ok INTEGER)"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS tier_outcomes_app ON tier_outcomes (bundle_id, ts)")
        self._db.commit()

    def record(self, bundle_id: str, tiers: list[dict[str, object]]) -> None:
        """One step's tier record (`StepResult.tiers`)."""
        if not tiers:
            return
        base = tiers[0]
        vision = next((t for t in tiers[1:] if t.get("tier") == "T4"), None)
        with self._lock:
            self._db.execute(
                "INSERT INTO tier_outcomes VALUES (?, ?, ?, ?, ?)",
                (
                    bundle_id,
                    time.time(),
                    str(base.get("tier")),
                    str(base.get("result")),
                    None if vision is None else int(vision.get("result") == "verified"),
                ),
            )
            self._db.commit()

    def quick_base(self, bundle_id: str) -> bool:
        """True when the base tier only costs time on this app (it found nothing, vision did, lately)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT base_result, vision_ok FROM tier_outcomes WHERE bundle_id = ? "
                "ORDER BY ts DESC LIMIT ?",
                (bundle_id, WINDOW),
            ).fetchall()
        return len(rows) == WINDOW and all(r[0] == NOT_FOUND and r[1] == 1 for r in rows)

    def close(self) -> None:
        self._db.close()
