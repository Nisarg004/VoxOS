"""Memory store + entity matching (PRD §5.5, §9.2, F46; ADR-0020)."""

from __future__ import annotations

from pathlib import Path

from voxos_brain.config import Config
from voxos_brain.loops.session import PolicyConversation
from voxos_brain.memory.entities import LEARN_AFTER, MemoryStore, norm
from voxos_brain.trust.audit import AuditLog
from voxos_brain.trust.data import Paths, delete_all, inventory

from .fakes import ScriptedLLM, check, laya_picks, reply, serve_app, step
from .test_task_loop import form_app, runner


def store(tmp: Path) -> MemoryStore:
    m = MemoryStore(tmp / "memory.db")
    m.add("Rahul Mehta", "client", attrs={"email": "rahul@mehta.example"})
    m.add("Rahul Shah", "contact")
    m.add("Sharma Traders", "client", aliases=["Sharma ji"])
    m.add("Tally", "app", aliases=["tally prime"])
    return m


def test_matches_names_aliases_devanagari_and_close_spellings(tmp_path: Path) -> None:
    m = store(tmp_path)
    got = {x.mention: x for x in m.match("Sharma ji ko Rahul Mehta ka invoice bhejo, phir Tally kholo")}
    assert got["sharma ji"].entity is not None and got["sharma ji"].entity.name == "Sharma Traders"
    assert got["sharma ji"].how == "alias"
    assert got["rahul mehta"].entity is not None and got["rahul mehta"].entity.kind == "client"
    assert got["tally"].entity is not None and got["tally"].entity.kind == "app"
    deva = m.match("शर्मा ट्रेडर्स को मेल करो")
    assert any(x.entity is not None and x.entity.name == "Sharma Traders" for x in deva), deva
    close = m.match("open Sharma Tradres")
    assert close and close[0].how == "fuzzy" and close[0].entity is not None
    assert m.match("open the settings") == []
    m.close()


def test_a_shared_first_name_is_ambiguous_never_guessed(tmp_path: Path) -> None:
    m = store(tmp_path)
    (x,) = m.match("Rahul ko call karo")
    assert x.ambiguous and {e.name for e in x.candidates} == {"Rahul Mehta", "Rahul Shah"}
    assert "ask which one" in x.line()
    m.close()


def test_two_confirmed_picks_teach_a_phrase_and_a_later_pick_unteaches_it(tmp_path: Path) -> None:
    m = store(tmp_path)
    opts = ["Rahul Mehta", "Rahul Shah"]
    first = m.learn_from_choice("Rahul ko invoice bhejo", opts, "Rahul Mehta")
    assert first == ("rahul", None), "one pick is not enough"
    assert m.match("Rahul ko call karo")[0].ambiguous
    second = m.learn_from_choice("Send Rahul the GST file", opts, "Rahul Mehta")
    assert second is not None and second[1] is not None and second[1].picks == LEARN_AFTER
    (x,) = m.match("Rahul ko call karo")
    assert x.entity is not None and x.entity.name == "Rahul Mehta" and x.how == "learned"
    assert "the user chose it before" in x.line() and "rahul@mehta.example" in x.line()
    # Twice the other way: a tie is not learned (never guessed).
    m.learn_from_choice("Rahul ko call karo", opts, "Rahul Shah")
    m.learn_from_choice("Rahul ko call karo", opts, "Rahul Shah")
    assert m.match("Rahul ko call karo")[0].ambiguous
    m.close()


def test_choices_between_unrelated_things_teach_nothing(tmp_path: Path) -> None:
    m = store(tmp_path)
    assert m.learn_from_choice("Save the form", ["Save", "Save as draft"], "Save") is None
    assert m.learn_from_choice("Save the form", ["Save", "Save as draft"], "Save as draft") is None
    assert m.entities() == store_names(m)
    assert m.learn_from_choice("Pick one", ["Firm", "Company"], "Firm") is None
    assert m.learn_from_choice("Open the file", ["Only one"], "Only one") is None
    m.close()


def store_names(m: MemoryStore) -> list:  # type: ignore[type-arg]
    return [e for e in m.entities() if e.origin == "user"]


def test_forget_and_privacy_controls(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    m = store(home)
    m.learn_from_choice("Rahul", ["Rahul Mehta", "Rahul Shah"], "Rahul Mehta")
    e = m.find("rahul mehta")
    assert e is not None and m.forget(e.id)
    assert m.find("Rahul Mehta") is None and all(p.entity.id != e.id for p in m.phrases())
    m.close()
    inv = {i.key: i for i in inventory(Paths(home, home / "logs"), Config())}
    assert inv["memory"].items == 3 and inv["memory"].retention_days is None
    out = delete_all(Paths(home, home / "logs"))
    assert out["memory"] == 3
    m2 = MemoryStore(home / "memory.db")
    assert m2.entities() == [] and m2.phrases() == []
    m2.close()
    data = (home / "memory.db").read_bytes() + (
        (home / "memory.db-wal").read_bytes() if (home / "memory.db-wal").exists() else b""
    )
    assert b"Sharma Traders" not in data and b"Rahul" not in data, "deleted for good"


def test_norm() -> None:
    assert norm("  Sharma-Traders!! ") == "sharma traders"
    assert norm("Café") == "cafe"


async def test_planner_sees_memory_and_learns_from_its_question(voxos_home: Path) -> None:
    mem = store(voxos_home)
    audit = AuditLog(voxos_home / "audit.db")
    app = form_app()
    ask = {"status": "ask_user", "message": "Which Rahul?", "options": ["Rahul Mehta", "Rahul Shah"]}
    sv = step(
        "set_value",
        "c-name",
        check("element_value_equals", "c-name", value="Rahul Mehta"),
        value="Rahul Mehta",
    )
    done = reply(steps=[sv], goal_check=[check("element_value_equals", "c-name", value="Rahul Mehta")])

    def chooser(req):  # type: ignore[no-untyped-def]
        return next(o.id for o in req.options if o.label == "Rahul Mehta")

    for n in range(2):
        llm = ScriptedLLM([{**reply(steps=[]), **ask}, done])
        async with serve_app(voxos_home, form_app() if n else app) as srv:
            r, _ = runner(
                srv,
                llm,
                laya=laya_picks("c-name"),
                conv=PolicyConversation(confirm_answer=True, chooser=chooser),
            )
            r.memory, r.audit = mem, audit
            await r.run("Put Rahul in the name field", task_id=f"t-m{n}")
        assert "<memory>" in llm.prompts[0] and "ask which one" in llm.prompts[0]
    # Learned after the second pick: the next command's planner prompt says who Rahul is.
    llm = ScriptedLLM([done])
    async with serve_app(voxos_home, form_app()) as srv:
        r, _ = runner(srv, llm, laya=laya_picks("c-name"))
        r.memory = mem
        await r.run("Put Rahul in the name field", task_id="t-m3")
    assert "'rahul' = Rahul Mehta (client" in llm.prompts[0]
    assert "[EMAIL" in llm.prompts[0] and "rahul@mehta.example" not in llm.prompts[0], "PII stays on the Mac"
    learned = [x for x in audit.records() if x.kind == "memory_learned"]
    assert len(learned) == 1 and learned[0].data["entity"] == "Rahul Mehta"
    mem.close()
    audit.close()


def test_console_memory_query_and_forget(voxos_home: Path) -> None:
    from voxos_brain.console import ConsoleService
    from voxos_brain.schemas.generated.ipc.memory_forget import MemoryForget

    voxos_home.mkdir(parents=True, exist_ok=True)
    m = store(voxos_home)
    m.learn_from_choice("Rahul", ["Rahul Mehta", "Rahul Shah"], "Rahul Mehta")
    m.close()

    class _Srv:
        def on(self, *_: object) -> None:
            return None

    svc = ConsoleService(_Srv(), Config(), home=voxos_home, cfg_path=voxos_home / "c.toml")  # type: ignore[arg-type]
    res = svc.memory()
    assert {e.name for e in res.entities} == {"Rahul Mehta", "Rahul Shah", "Sharma Traders", "Tally"}
    assert res.phrases[0].phrase == "rahul" and res.phrases[0].picks == 1 and not res.phrases[0].learned
    rahul = next(e for e in res.entities if e.name == "Rahul Mehta")
    assert rahul.attrs == {"email": "rahul@mehta.example"}
    after = svc.memory(forget=MemoryForget(entity_id=rahul.id))
    assert (
        after.forgotten == 1 and "Rahul Mehta" not in {e.name for e in after.entities} and after.phrases == []
    )
