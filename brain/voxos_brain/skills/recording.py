"""A teach-mode recording (ADR-0016): the app's `teach.event`s plus the user's narration."""

from __future__ import annotations

from dataclasses import dataclass, field

from voxos_brain.schemas.generated.ipc.teach_event import TeachEvent


@dataclass(frozen=True)
class Narration:
    """One push-to-talk utterance during teach mode (final transcript, epoch-ms times)."""

    text: str
    t_start_ms: int
    t_end_ms: int


@dataclass
class Recording:
    session_id: str
    bundle_id: str
    app_name: str
    events: list[TeachEvent] = field(default_factory=list)
    narration: list[Narration] = field(default_factory=list)
    url: str | None = None

    def ordered(self) -> list[TeachEvent]:
        return sorted(self.events, key=lambda e: e.seq)
