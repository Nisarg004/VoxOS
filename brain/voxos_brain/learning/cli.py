"""`python -m voxos_brain learn labels|calibrate` (ADR-0020).

    learn labels    [--db PATH ...]                 hindsight label counts per model
    learn calibrate [--db PATH ...] [--source live|bench|all] [--report FILE]

`--db` defaults to the support directory's decision log; several (e.g. eval homes) are read together, each
task id kept apart. The calibration result is saved as a *candidate* under `<support>/learning/calibration/`;
nothing is installed (shadow + promotion: ADR-0020).
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from voxos_brain.config import load_config, support_dir
from voxos_brain.learning.decision_log import DecisionLog
from voxos_brain.learning.hindsight import Label, LabelStats, label


def add_parser(sub: Any) -> None:
    pl = sub.add_parser("learn", help="decision-model labels and calibration (PRD §9.3)")
    pl.add_argument("action", choices=["labels", "calibrate"])
    pl.add_argument("--db", action="append", type=Path, help="decision log(s); default: the support dir's")
    pl.add_argument("--source", choices=["live", "bench", "all"], default="all")
    pl.add_argument("--provider", default="laya:", help="model id prefix (default laya:)")
    pl.add_argument("--report", type=Path, help="also write the calibration report (Markdown) here")


def read_rows(dbs: list[Path]) -> list[dict[str, Any]]:
    """Rows of every log, read from a copy (an old log is never migrated in place by a report)."""
    rows: list[dict[str, Any]] = []
    for n, db in enumerate(dbs):
        if not db.exists():
            continue
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "voxos.db"
            shutil.copy(db, copy)
            for suffix in ("-wal", "-shm"):
                if Path(f"{db}{suffix}").exists():
                    shutil.copy(f"{db}{suffix}", f"{copy}{suffix}")
            log = DecisionLog(copy)
            try:
                for r in log.rows():
                    r["task_id"] = f"{n}:{r['task_id']}" if len(dbs) > 1 else r["task_id"]
                    rows.append(r)
            finally:
                log.close()
    return rows


def labelled(args: argparse.Namespace) -> tuple[list[Label], LabelStats]:
    dbs = args.db or [support_dir() / "voxos.db"]
    labels, stats = label(read_rows(dbs))
    if args.source != "all":
        labels = [x for x in labels if x.source == args.source]
    return labels, stats


def run(args: argparse.Namespace) -> int:
    labels, stats = labelled(args)
    if args.action == "labels":
        per: dict[str, dict[str, int]] = {}
        for x in labels:
            d = per.setdefault(x.provider + (" (shadow)" if x.shadow else ""), {"labels": 0, "correct": 0})
            d["labels"] += 1
            d["correct"] += int(x.correct)
        print(json.dumps({"decision_points": asdict(stats), "by_model": per}, indent=2))
        return 0
    from voxos_brain.learning.calibration import NotEnoughData, calibrate, report_md, save

    t = load_config(write_default=False).thresholds
    try:
        res = calibrate(
            labels,
            provider_prefix=args.provider,
            thresholds={"act_direct_p": t.act_direct_p, "act_verified_p": t.act_verified_p},
        )
    except NotEnoughData as e:
        print(json.dumps({"error": str(e)}))
        return 1
    path = save(res, support_dir() / "learning" / "calibration")
    if args.report:
        args.report.write_text(report_md(res), encoding="utf-8")
    print(json.dumps({"saved": str(path), **{k: v for k, v in res.to_json().items() if "curve" not in k}}))
    return 0
