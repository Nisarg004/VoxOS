"""Batch mode (ADR-0017): reading files, column mapping, parking, per-row checkpoints, the output file."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import openpyxl
import pytest

from voxos_brain.schemas.generated.ipc.confirm_request import ConfirmKind
from voxos_brain.schemas.generated.skill import SkillStatus
from voxos_brain.skills.batch import (
    OUT_COLUMNS,
    BatchError,
    BatchRunner,
    map_columns,
    output_path,
    park_reason,
    read_table,
)
from voxos_brain.skills.compiler import compile_recording
from voxos_brain.skills.invoke import SkillLibrary
from voxos_brain.skills.replay import SkillReplayer
from voxos_brain.skills.store import SkillStore

from .fakes import serve_app
from .test_skill_compiler import form_recording
from .test_skill_replay import SimUser, form_app

ROWS = [
    ["Ravi Kumar", "ravi@kumar.example", "Company"],
    ["Asha Traders", "not-an-email", "Firm"],
    ["Mehta & Sons", "hello@mehta.example", "Firm"],
    ["", "blank@name.example", "Company"],
    ["Kiran Rao", "kiran@rao.example", "Individual"],
]


def write_csv(path: Path, headers: list[str], rows: list[list[str]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(headers)
        w.writerows(rows)
    return path


def write_xlsx(path: Path, headers: list[str], rows: list[list[str]]) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(headers)
    ws.append([])  # an empty row is skipped
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def skill_store(tmp: Path) -> SkillStore:
    store = SkillStore(tmp / "skills")
    s = compile_recording(form_recording(), title="Add a client").skill
    store.add(s.model_copy(update={"status": SkillStatus.active}))
    return store


def test_read_csv_and_xlsx(tmp_path: Path) -> None:
    c = read_table(write_csv(tmp_path / "a.csv", ["Name", "Email", "Category"], ROWS))
    x = read_table(write_xlsx(tmp_path / "a.xlsx", ["Name", "Email", "Category"], ROWS))
    assert c.headers == x.headers == ["Name", "Email", "Category"]
    assert c.rows == x.rows == ROWS
    with pytest.raises(BatchError):
        read_table(tmp_path / "a.txt")


def test_mapping_uses_words_synonyms_and_value_types(tmp_path: Path) -> None:
    skill = skill_store(tmp_path).active("add_a_client")
    assert skill is not None
    t = read_table(
        write_csv(
            tmp_path / "b.csv",
            ["Type", "Client Name", "E-mail", "Remarks"],
            [["Firm", "Ravi", "r@x.example", ""]],
        )
    )
    m = map_columns(skill.params, t)
    assert m.unmapped == []
    assert {k: t.headers[v] for k, v in m.mapping.items()} == {
        "name": "Client Name", "email": "E-mail", "category": "Type",
    }  # fmt: skip
    # An email parameter never takes a column of names.
    t = read_table(write_csv(tmp_path / "c.csv", ["Client", "Contact"], [["Ravi", "Ravi Kumar"]]))
    m = map_columns(skill.params, t)
    assert "email" in m.unmapped


def test_park_reasons(tmp_path: Path) -> None:
    skill = skill_store(tmp_path).active("add_a_client")
    assert skill is not None
    ok = {"name": "Ravi", "email": "r@x.example", "category": "Firm"}
    assert park_reason(skill, ok) is None
    assert "no Name" in (park_reason(skill, {**ok, "name": " "}) or "")
    assert "not a valid email" in (park_reason(skill, {**ok, "email": "nope"}) or "")
    assert "card" in (park_reason(skill, {**ok, "name": "4111 1111 1111 1111"}) or "")


def test_output_path_never_overwrites(tmp_path: Path) -> None:
    src = write_csv(tmp_path / "clients.csv", ["Name"], [["a"]])
    first = output_path(src)
    first.write_text("x")
    second = output_path(src)
    assert second != first and second != src and second.suffix == ".xlsx"


async def test_batch_runs_rows_parks_bad_ones_and_writes_a_new_file(voxos_home: Path) -> None:
    store = skill_store(voxos_home)
    src = write_xlsx(voxos_home / "clients.xlsx", ["Client Name", "Email", "Category"], ROWS)
    before = src.read_bytes()
    app = form_app()
    user = SimUser()
    seen: list[int] = []
    async with serve_app(voxos_home, app) as srv:

        async def row_done(r: object) -> None:
            seen.append(getattr(r, "index"))

        runner = BatchRunner(
            SkillLibrary(store, None),
            user,
            lambda: SkillReplayer(srv, user, preview_ms=0),
            home=voxos_home,
            on_row=row_done,
        )
        plan = runner.plan("add_a_client", src)
        assert await runner.confirm(plan, task_id="t")
        assert user.confirms[-1].kind == ConfirmKind.batch
        assert any("Client Name" in (f.value or "") for f in user.confirms[-1].readback or [])
        st = runner.start(plan)
        res = await runner.run(st)
    assert [r.status for r in res.state.rows] == ["done", "parked", "done", "parked", "done"]
    assert "not a valid email" in res.state.rows[1].notes and "no Name" in res.state.rows[3].notes
    assert seen == [1, 2, 3, 4, 5]
    assert app.find("form_name").value == "Kiran Rao"  # type: ignore[union-attr]  # the last done row
    assert src.read_bytes() == before, "the input file is never written"
    assert res.output is not None and res.output != src
    wb = openpyxl.load_workbook(res.output)
    ws = wb.active
    assert ws is not None
    table = [[c.value for c in row] for row in ws.iter_rows()]
    assert table[0] == ["Client Name", "Email", "Category", *OUT_COLUMNS]
    assert [r[3] for r in table[1:]] == ["done", "parked", "done", "parked", "done"]
    assert table[1][5] and table[1][6]  # verified_at, run_id
    assert "2 need you" in res.summary and "3 done" in res.summary
    # The checkpoint on disk matches.
    assert runner.batches.load(st.batch_id).counts() == {"done": 3, "pending": 0, "failed": 0, "parked": 2}


async def test_batch_resumes_from_the_checkpoint(voxos_home: Path) -> None:
    store = skill_store(voxos_home)
    src = write_csv(voxos_home / "c.csv", ["Name", "Email", "Category"], [ROWS[0], ROWS[2], ROWS[4]])
    app = form_app()
    user = SimUser()
    async with serve_app(voxos_home, app) as srv:
        runner = BatchRunner(
            SkillLibrary(store, None), user, lambda: SkillReplayer(srv, user, preview_ms=0), home=voxos_home
        )
        st = runner.start(runner.plan("add_a_client", src))
        # Simulate a crash after the first row: mark it done in the checkpoint, then run again.
        st.rows[0].status = "done"
        runner.batches.save(st)
        res = await runner.run(runner.batches.load(st.batch_id))
    wanted = ("Ravi Kumar", "Mehta & Sons", "Kiran Rao")
    names = [a["action"]["value"] for a in app.acts if a["action"].get("value") in wanted]
    assert names == ["Mehta & Sons", "Kiran Rao"], "row 1 was not run again"
    assert res.state.counts()["done"] == 3


def test_plan_refuses_a_file_without_a_column_for_a_parameter(tmp_path: Path) -> None:
    store = skill_store(tmp_path)
    src = write_csv(tmp_path / "d.csv", ["Name", "Category"], [["a", "Firm"]])
    runner = BatchRunner(SkillLibrary(store, None), SimUser(), lambda: None, home=tmp_path)  # type: ignore[arg-type,return-value]
    with pytest.raises(BatchError, match="Email"):
        runner.plan("add_a_client", src)


def test_an_empty_row_inside_the_data_is_kept_and_parked(tmp_path: Path) -> None:
    src = write_csv(tmp_path / "n.csv", ["Note"], [["a"], [""], ["b"], [""]])
    t = read_table(src)
    assert t.rows == [["a"], [""], ["b"]], "a blank row between data rows is a row; trailing blanks are not"


async def test_batch_is_audited(voxos_home: Path) -> None:
    """Every batch leaves a chained audit trail (ADR-0018): mapping approval, start, each row, end."""
    from voxos_brain.loops.conversation import AuditedConversation
    from voxos_brain.trust.audit import AuditLog

    audit = AuditLog(voxos_home / "audit.db")
    store = skill_store(voxos_home)
    src = write_csv(voxos_home / "c.csv", ["Name", "Email", "Category"], ROWS[:2])
    user = AuditedConversation(SimUser(), audit, source="batch")
    async with serve_app(voxos_home, form_app()) as srv:
        runner = BatchRunner(
            SkillLibrary(store, None),
            user,
            lambda: SkillReplayer(srv, user, preview_ms=0),
            home=voxos_home,
            audit=audit,
        )
        plan = runner.plan("add_a_client", src)
        assert await runner.confirm(plan, task_id="b-pending")
        st = runner.start(plan)
        await runner.run(st)
    recs = list(audit.records())
    assert [r.kind for r in recs] == ["confirm", "batch_start", "batch_row", "batch_row", "batch_end"]
    assert recs[0].data["kind"] == "batch" and recs[0].data["confirmed"] is True
    rows = [r for r in recs if r.kind == "batch_row"]
    assert [r.data["status"] for r in rows] == ["done", "parked"]
    assert "[EMAIL]" in json.dumps(rows[0].data["values"]), "row values are redacted"
    assert recs[-1].data["counts"]["done"] == 1
    assert audit.verify().ok
    audit.close()


async def test_batch_run_is_recorded_by_default_and_listed_in_runs(voxos_home: Path) -> None:
    from voxos_brain.config import Config
    from voxos_brain.console import runs_with_replay
    from voxos_brain.trust.audit import AuditLog
    from voxos_brain.trust.recorder import RunRecorder

    store = skill_store(voxos_home)
    src = write_csv(voxos_home / "c.csv", ["Name", "Email", "Category"], [ROWS[0], ROWS[2]])
    app = form_app()
    user = SimUser()
    audit = AuditLog(voxos_home / "audit.db")
    async with serve_app(voxos_home, app) as srv:
        runner = BatchRunner(
            SkillLibrary(store, None),
            user,
            lambda: SkillReplayer(srv, user, preview_ms=0),
            home=voxos_home,
            audit=audit,
            recorder=RunRecorder(srv, Config(), voxos_home, audit),  # defaults: batches recorded
            bundle_id="com.fake",
        )
        st = runner.start(runner.plan("add_a_client", src))
        await runner.run(st)
    audit.close()
    assert [r["action"] for r in app.records] == ["start", "stop"]
    assert app.records[0]["run_id"] == st.batch_id and app.records[0]["bundle_id"] == "com.fake"
    res = runs_with_replay(voxos_home, task_id=st.batch_id)
    assert any(r.task_id == st.batch_id and r.intent == "batch" for r in res.runs)
    d = res.detail
    assert d is not None and d.recording is not None and d.recording.intact is True
    kinds = [e.kind for e in d.timeline or []]
    assert kinds[0] == "batch_start" and kinds.count("batch_row") == 2 and "batch_end" in kinds
