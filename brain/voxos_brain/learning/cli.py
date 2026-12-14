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
    pl.add_argument(
        "action",
        choices=[
            "labels",
            "calibrate",
            "finetune",
            "add-wording",
            "compare",
            "shadow",
            "promote",
            "rollback",
            "status",
        ],
    )
    pl.add_argument("version", nargs="?", help="compare / shadow / promote: the version id")
    pl.add_argument("--id", help="finetune / add-wording: the new version's id")
    pl.add_argument("--wording", choices=["task_step", "command_now"], default="task_step")
    pl.add_argument("--min-rows", type=int, help="finetune: override [learning] finetune_min_rows (recorded)")
    pl.add_argument("--epochs", type=int, default=4)
    pl.add_argument("--stop", action="store_true", help="shadow: stop the shadow")
    pl.add_argument("--reason", default="manual", help="rollback: why")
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
    if args.action in ("finetune", "add-wording", "compare", "shadow", "promote", "rollback", "status"):
        import asyncio

        return asyncio.run(_cycle(args))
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


# ---------------------------------------------------------------------------------------------- cycle (8b)
async def _cycle(args: argparse.Namespace) -> int:
    """fine-tune → compare → shadow → promote → rollback (ADR-0021). Prints one JSON object."""
    import time

    from voxos_brain.learning import cycle
    from voxos_brain.learning.models import ModelRegistry, Version, VersionSelector
    from voxos_brain.providers.laya_selector import LayaSelector
    from voxos_brain.trust.audit import AuditLog

    cfg = load_config(write_default=False)
    home = support_dir()
    audit = AuditLog(home / "audit.db")
    reg = ModelRegistry.at(home, cfg.models.laya_checkpoint, audit=audit)
    base_name = f"laya:{cfg.models.laya_checkpoint}"

    def selector(v: Version) -> VersionSelector:
        inner = LayaSelector(v.checkpoint, device=cfg.laya.device, max_options=cfg.thresholds.max_candidates)
        return VersionSelector(inner, v, base_name=base_name)

    def out(obj: Any) -> int:
        print(json.dumps(obj, indent=2, default=str))
        return 0

    try:
        if args.action == "status":
            st = reg.state
            return out(
                {
                    "active": st.active,
                    "shadow": st.shadow,
                    "previous": st.previous,
                    "versions": {k: asdict(v) for k, v in st.versions.items()},
                    "events": st.events[-10:],
                }
            )
        if args.action == "rollback":
            return out({"active": reg.rollback(reason=args.reason)})
        if args.action == "add-wording":
            vid = args.id or f"w-{args.wording}"
            a = reg.active
            v = reg.add(Version(vid, a.checkpoint, args.wording, "wording", parent=a.id))
            return out(asdict(v))
        if args.action == "shadow":
            if args.stop:
                reg.stop_shadow()
                return out({"shadow": None})
            reg.start_shadow(args.version)
            return out({"shadow": args.version})
        labels, _ = labelled(args)
        active = reg.active
        active_name = selector(active).name
        if args.action == "finetune":
            vid = args.id or time.strftime("ft-%Y%m%d-%H%M")
            out_dir = home / "learning" / "models" / vid
            summary = cycle.finetune(
                labels,
                provider=active_name,
                base_checkpoint=active.checkpoint,
                out_dir=out_dir,
                wording=args.wording,
                min_rows=args.min_rows or cfg.learning.finetune_min_rows,
                epochs=args.epochs,
                device=cfg.laya.device,
            )
            summary["min_rows"] = args.min_rows or cfg.learning.finetune_min_rows
            summary["min_rows_overridden"] = args.min_rows is not None
            v = reg.add(
                Version(
                    vid,
                    str(out_dir / "model"),
                    args.wording,
                    "finetune",
                    parent=active.id,
                    metrics={"training": summary},
                )
            )
            return out({"version": v.id, "training": {k: v for k, v in summary.items() if k != "laya"}})
        if args.action == "compare":
            cand = reg.state.version(args.version)
            if cand is None:
                raise cycle.CycleError(f"no version {args.version}")
            test = [lab for lab in cycle.one_per_point(labels, active_name) if cycle.is_test(lab)]
            scores = {}
            for name, v in (("active", active), ("candidate", cand)):
                sel = selector(v)
                try:
                    scores[name] = asdict(await cycle.offline(sel, v.id, test))
                finally:
                    await sel.aclose()
            reg.set_metrics(cand.id, "offline", scores["candidate"])
            reg.set_metrics(active.id, "offline_" + cand.id, scores["active"])
            return out(scores)
        if args.action == "promote":
            cand = reg.state.version(args.version)
            if cand is None:
                raise cycle.CycleError(f"no version {args.version}")
            rows = read_rows(args.db or [home / "voxos.db"])
            rep = cycle.shadow_report(labels, rows, active=active_name, shadow=selector(cand).name)
            ok, evidence = cycle.promotion_gate(cand, active, rep, min_tasks=cfg.learning.shadow_min_tasks)
            if not ok:
                print(json.dumps({"promoted": False, **evidence}, indent=2, default=str))
                return 1
            reg.promote(cand.id, gate=evidence)
            return out({"promoted": True, **evidence})
        return 2
    except (cycle.CycleError, ValueError, KeyError) as e:
        print(json.dumps({"error": str(e)}))
        return 1
    finally:
        audit.close()
