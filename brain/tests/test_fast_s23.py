"""S23 (ADR-0026): the brain's risk rules on app adapter programs."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from voxos_brain.brain.risk import RiskGate
from voxos_brain.loops.task import ADAPTER_WORDS, TaskRunner
from voxos_brain.schemas.generated.common import Risk
from voxos_brain.schemas.generated.voxscript import VoxOp, VoxScript


def program(op: str, app: str | None, **args: object) -> VoxScript:
    return VoxScript.model_validate(
        {
            "id": "c",
            "utterance": "u",
            "steps": [{"id": "s1", "op": op, "app": app, "args": args, "risk": "low", "reversible": True}],
        }
    )


def assess(p: VoxScript, policy: dict[str, dict[str, str]] | None = None) -> VoxScript | None:
    me = SimpleNamespace(risk=RiskGate(policy) if policy is not None else RiskGate(), bundle_id=None)
    return TaskRunner._fast_risk(me, p, SimpleNamespace(original="u"))  # type: ignore[arg-type]


def test_every_adapter_op_has_words() -> None:
    adapters = {
        VoxOp.notes_create,
        VoxOp.reminders_create,
        VoxOp.calendar_create,
        VoxOp.text_insert,
        VoxOp.folder_open,
        VoxOp.media_play,
        VoxOp.media_pause,
        VoxOp.mail_draft,
        VoxOp.settings_open,
        VoxOp.document_create,
        VoxOp.message_draft,
    }
    assert adapters <= set(ADAPTER_WORDS)


def test_dictated_text_is_content_not_an_action() -> None:
    """A note that says "delete all old files and pay the bill" is still a low-risk note."""
    p = assess(program("notes.create", "com.apple.Notes", text="delete all old files and pay the bill"))
    assert p is not None and p.steps[0].risk == Risk.low


def test_a_mail_draft_is_not_a_send() -> None:
    p = assess(program("mail.draft", "com.apple.mail", to="a@b.co", subject="s", text="please send it"))
    assert p is not None and p.steps[0].risk == Risk.low


def test_per_app_policy_still_applies_to_adapters() -> None:
    """An app_policy.toml that makes typing into Terminal high sends it to the planner (confirmation)."""
    p = program("text.insert", "com.apple.Terminal", text="ls")
    assert assess(p, {"com.apple.Terminal": {"type": "high"}}) is None
    assert assess(p) is not None


def test_typing_a_command_with_a_risky_verb_goes_to_the_planner() -> None:
    """Even if the app's grammar typed it, "… and submit the form" makes typing into an app high risk."""
    p = program("text.insert", "com.voxos.bench", text="Ravi Kumar as the name and submit the form")
    me = SimpleNamespace(risk=RiskGate(), bundle_id=None)
    cmd = SimpleNamespace(original="Type Ravi Kumar as the name and submit the form")
    assert TaskRunner._fast_risk(me, p, cmd) is None  # type: ignore[arg-type]


def test_a_message_draft_is_low_risk_but_its_words_never_send() -> None:
    """S23b: a WhatsApp / Messages draft is not a send (the app policy's "send" must not match its words)."""
    for app in ("net.whatsapp.WhatsApp", "com.apple.MobileSMS"):
        p = assess(
            program("message.draft", app, text="please send the file", to="Ravi", handle="919800000000")
        )
        assert p is not None and p.steps[0].risk == Risk.low
    assert "send" not in ADAPTER_WORDS[VoxOp.message_draft].replace("sending", "")


async def test_a_fast_result_does_not_wait_for_its_spoken_reply(voxos_home: Path) -> None:
    """S24: the reply is spoken in the background; the command is over when it is verified."""
    import asyncio
    import time

    from .fakes import ScriptedLLM, serve_app
    from .test_fast_s21 import handled
    from .test_task_loop import form_app, runner

    app = form_app()
    app.fast = lambda p: {"command_id": p["command_id"], **handled()}
    said: list[str] = []
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, ScriptedLLM([]))

        async def slow_tell(message: str, **_: object) -> None:
            await asyncio.sleep(0.5)  # cloud speech
            said.append(message)

        r.conversation.tell = slow_tell  # type: ignore[method-assign,assignment]
        t = time.perf_counter()
        res = await r.run("WhatsApp kholo")
        took = time.perf_counter() - t
        assert res.message == "WhatsApp khul gaya" and took < 0.3 and said == []
        await r.drain()
    assert said == ["WhatsApp khul gaya"]


async def test_a_new_command_drops_an_unsaid_reply(voxos_home: Path) -> None:
    """S24 review: a late reply must not talk over the user's next utterance or the next question."""
    import asyncio

    from .fakes import ScriptedLLM, serve_app
    from .test_fast_s21 import handled
    from .test_task_loop import form_app, runner

    app = form_app()
    app.fast = lambda p: {"command_id": p["command_id"], **handled()}
    said: list[str] = []
    async with serve_app(voxos_home, app) as srv:
        r, _ = runner(srv, ScriptedLLM([]))

        async def slow_tell(message: str, **_: object) -> None:
            await asyncio.sleep(0.5)
            said.append(message)

        r.conversation.tell = slow_tell  # type: ignore[method-assign,assignment]
        await r.run("WhatsApp kholo")
        assert r.cancel_spoken_replies() == 1  # push-to-talk went down again
        await r.drain()
    assert said == []
