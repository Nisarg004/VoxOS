"""Audio fixtures and the STT WER/CER report (PRD §10.3, §10.4).

    voxos-eval audio gen [--voices shubh,priya,rahul]   # render evals/audio/utterances.yaml (SYNTHETIC: Sarvam TTS)
    voxos-eval audio wer [--stream] [--limit N]          # transcribe every fixture, write a WER/CER report

Fixtures: 16 kHz mono PCM16 WAVs under evals/audio/synthetic/ (git-ignored; regenerate with `gen`), listed in
evals/audio/synthetic/manifest.json (tracked): id, language, text, reference, voice, condition (quiet |
office), source = "synthetic:sarvam-tts". "office" mixes synthetic office noise: pink noise plus a babble
track (another fixture, another voice) at 10 dB SNR. Human recordings (`source: human`) go in
evals/audio/human/ with the same manifest format and are reported separately.

WER/CER are computed after romanizing both sides with the brain's transliterator, lower-casing, removing
punctuation and turning number words into digits (Sarvam's codemix output puts Hindi in Devanagari and English
in Latin; references are written the way people type). A "folded" WER also merges common romanization
variants (aa/a, ee/i, oo/u, w/v, z/j, final -a), because "jaake"/"jake" is a spelling, not a recognition, error.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import math
import random
import re
import statistics
import struct
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from voxos_brain.brain.normalizer import numbers_to_digits, transliterate
from voxos_brain.providers.errors import ErrorKind, ProviderError
from voxos_brain.providers.sarvam import SarvamSpeech, stream_file
from voxos_brain.providers.secrets import default_secrets

REPO = Path(__file__).resolve().parents[3]
AUDIO = REPO / "evals" / "audio"
SYNTH = AUDIO / "synthetic"
DEFAULT_VOICES = ("shubh", "priya", "rahul")
SNR_DB = 10.0


# ----------------------------------------------------------------- text normalization + metrics
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


# Hindi number words left out of the brain's normalizer (they collide with names there); for WER only.
_HI_NUMBERS = {
    "das": "10", "bees": "20", "tees": "30", "chalis": "40", "chaalis": "40", "saath": "60", "sattar": "70",
    "assi": "80", "nabbe": "90", "sau": "100", "nau": "9", "char": "4",
}  # fmt: skip


def canon(text: str) -> list[str]:
    t = transliterate(text.replace("।", " "))
    t = numbers_to_digits(t.lower())
    t = _PUNCT.sub(" ", t)
    return [_HI_NUMBERS.get(w, w) for w in t.split()]


def fold(word: str) -> str:
    w = word
    for a, b in (
        ("aa", "a"), ("ee", "i"), ("ii", "i"), ("oo", "u"), ("uu", "u"), ("w", "v"), ("z", "j"), ("ei", "e"),
        ("ai", "e"), ("ph", "f"),
    ):  # fmt: skip
        w = w.replace(a, b)
    if len(w) > 3 and w.endswith("a"):
        w = w[:-1]
    return re.sub(r"(.)\1+", r"\1", w)


def edit_distance(a: list[str] | str, b: list[str] | str) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


@dataclass(frozen=True)
class Score:
    wer: float
    wer_folded: float
    cer: float
    ref_words: int


def score(reference: str, hypothesis: str) -> Score:
    r, h = canon(reference), canon(hypothesis)
    rf, hf = [fold(w) for w in r], [fold(w) for w in h]
    n = max(1, len(r))
    rc, hc = " ".join(r), " ".join(h)
    return Score(
        wer=edit_distance(r, h) / n,
        wer_folded=edit_distance(rf, hf) / n,
        cer=edit_distance(rc, hc) / max(1, len(rc)),
        ref_words=len(r),
    )


# ----------------------------------------------------------------- audio helpers
def read_pcm(wav: bytes) -> tuple[list[int], int]:
    w = wave.open(io.BytesIO(wav))
    assert w.getnchannels() == 1 and w.getsampwidth() == 2, "mono PCM16 expected"
    frames = w.readframes(w.getnframes())
    return list(struct.unpack(f"<{len(frames) // 2}h", frames)), w.getframerate()


def write_wav(path: Path, samples: list[int], rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *[max(-32768, min(32767, int(s))) for s in samples]))


def _rms(xs: list[float] | list[int]) -> float:
    return math.sqrt(sum(float(x) * float(x) for x in xs) / max(1, len(xs)))


def pink_noise(n: int, rng: random.Random) -> list[float]:
    """Voss-McCartney pink noise, unit-ish amplitude."""
    rows = [rng.uniform(-1, 1) for _ in range(12)]
    out = []
    total = sum(rows)
    for i in range(n):
        k = (i & -i).bit_length() - 1 if i else 0
        k = min(k, 11)
        total -= rows[k]
        rows[k] = rng.uniform(-1, 1)
        total += rows[k]
        out.append(total / 12)
    return out


def office_mix(speech: list[int], babble: list[int], rng: random.Random, snr_db: float = SNR_DB) -> list[int]:
    n = len(speech)
    noise = pink_noise(n, rng)
    bab = [(babble[i % len(babble)] if babble else 0) * 0.5 for i in range(n)]
    mix = [noise[i] * 3000 + bab[i] for i in range(n)]
    s_rms, n_rms = _rms(speech), _rms(mix) or 1.0
    gain = s_rms / (n_rms * (10 ** (snr_db / 20)))
    return [round(speech[i] + mix[i] * gain) for i in range(n)]


# ----------------------------------------------------------------- generate
def _texts() -> list[dict[str, str]]:
    raw = yaml.safe_load((AUDIO / "utterances.yaml").read_text(encoding="utf-8"))
    out = []
    for lang, items in raw.items():
        for n, item in enumerate(items, 1):
            text = item if isinstance(item, str) else item["text"]
            ref = text if isinstance(item, str) else item.get("ref", text)
            out.append({"key": f"{lang}-{n:02d}", "language": lang, "text": text, "reference": ref})
    return out


async def generate(voices: tuple[str, ...] = DEFAULT_VOICES, seed: int = 7) -> Path:
    SYNTH.mkdir(parents=True, exist_ok=True)
    speech = SarvamSpeech(default_secrets())
    rng = random.Random(seed)  # noqa: S311 (reproducible noise, not crypto)
    items: list[dict[str, Any]] = []
    clean: dict[str, list[int]] = {}
    try:
        for t in _texts():
            for v in voices:
                fid = f"{t['key']}-{v}"
                path = SYNTH / f"{fid}-quiet.wav"
                if not path.exists():
                    lang = "en-IN" if t["language"] == "en-IN" else "hi-IN"
                    wav = await speech.synthesize(t["text"], language=lang, speaker=v, sample_rate=16000)
                    path.write_bytes(wav)
                samples, _ = read_pcm(path.read_bytes())
                clean[fid] = samples
                items.append({**t, "id": f"{fid}-quiet", "voice": v, "condition": "quiet", "file": path.name})
    finally:
        await speech.aclose()
    ids = list(clean)
    for it in list(items):
        fid = it["id"].removesuffix("-quiet")
        other = ids[(ids.index(fid) + 7) % len(ids)]  # a different text and usually a different voice
        noisy = office_mix(clean[fid], clean[other], rng)
        path = SYNTH / f"{fid}-office.wav"
        write_wav(path, noisy)
        items.append({**it, "id": f"{fid}-office", "condition": "office", "file": path.name, "babble": other})
    for it in items:
        it["source"] = "synthetic:sarvam-tts"
        it["sha256"] = hashlib.sha256((SYNTH / it["file"]).read_bytes()).hexdigest()[:16]
    manifest = SYNTH / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "generated": datetime.now().isoformat(timespec="seconds"),
                "snr_db": SNR_DB,
                "voices": list(voices),
                "items": items,
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return manifest


# ----------------------------------------------------------------- hinglish_commands fixtures
COMMANDS = AUDIO / "commands"
ANSWERS = COMMANDS / "answers"
# What the simulated user says to a confirmation / choice / handoff in the audio executor (SYNTHETIC).
ANSWER_TEXTS = {
    "yes": "हाँ, कर दो",
    "no": "नहीं",
    "done": "हो गया",
    "first": "पहला वाला",
    "second": "दूसरा वाला",
    "third": "तीसरा वाला",
    "none": "कोई नहीं",
}


async def generate_commands(suite: Path, seed: int = 11) -> Path:
    """Renders every `input.audio` of a suite (voice and condition from the file name: <id>-<voice>-<cond>)
    and the answer clips. Office clips mix pink noise and another command as babble at 10 dB SNR."""
    from .models import load_suite

    s = load_suite(suite)
    COMMANDS.mkdir(parents=True, exist_ok=True)
    ANSWERS.mkdir(parents=True, exist_ok=True)
    speech = SarvamSpeech(default_secrets())
    rng = random.Random(seed)  # noqa: S311 (reproducible noise)
    items: list[dict[str, Any]] = []
    try:
        clean: dict[str, list[int]] = {}
        wanted = []
        for c in s.cases:
            if not c.input.audio or not c.input.text:
                continue
            name = Path(c.input.audio).name
            stem = name.removesuffix(".wav")
            fid, voice, cond = stem.rsplit("-", 2)
            wanted.append((c, name, voice, cond))
            key = f"{fid}-{voice}"
            if key not in clean:
                path = COMMANDS / f"{key}-quiet.wav"
                if not path.exists():
                    lang = "en-IN" if c.language == "en-IN" else "hi-IN"
                    wav = await speech.synthesize(c.input.text, language=lang, speaker=voice, sample_rate=16000)
                    path.write_bytes(wav)
                    await asyncio.sleep(PACE_S)
                clean[key], _ = read_pcm(path.read_bytes())
        keys = list(clean)
        for c, name, voice, cond in wanted:
            key = name.removesuffix(".wav").rsplit("-", 1)[0]
            path = COMMANDS / name
            if cond == "office" and not path.exists():
                other = keys[(keys.index(key) + 5) % len(keys)]
                write_wav(path, office_mix(clean[key], clean[other], rng))
            items.append(
                {
                    "case": c.id,
                    "file": name,
                    "text": c.input.text,
                    "voice": voice,
                    "condition": cond,
                    "source": "synthetic:sarvam-tts",
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()[:16],
                }
            )
        for kind, text in ANSWER_TEXTS.items():
            path = ANSWERS / f"{kind}.wav"
            if not path.exists():
                path.write_bytes(await speech.synthesize(text, language="hi-IN", speaker="shubh", sample_rate=16000))
                await asyncio.sleep(PACE_S)
            items.append(
                {"answer": kind, "file": f"answers/{kind}.wav", "text": text, "source": "synthetic:sarvam-tts"}
            )
    finally:
        await speech.aclose()
    manifest = COMMANDS / "manifest.json"
    manifest.write_text(
        json.dumps(
            {"generated": datetime.now().isoformat(timespec="seconds"), "suite": s.suite, "items": items},
            ensure_ascii=False,
            indent=1,
        )
    )
    return manifest


def main_gen_commands(suite: Path) -> int:
    print(f"wrote {asyncio.run(generate_commands(suite))}")
    return 0


# ----------------------------------------------------------------- WER report
# The key's real limit was lower than the documented 150 requests/min (rate-limited in S7): pace and back off.
PACE_S = 0.8
BACKOFF_S = (2.0, 5.0, 10.0, 20.0, 40.0)


async def _one(
    speech: SarvamSpeech, wav: bytes, stream: bool, language: str = "auto"
) -> tuple[str, str | None, float | None]:
    if not stream:
        tr = await speech.transcribe(wav, language=language)
        return tr.text, tr.language, tr.latency_ms
    samples, _ = read_pcm(wav)
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    events, sent = await stream_file(speech, pcm, realtime=False, language=language)
    final = next((e for e in events if e.kind == "final"), None)
    if final is None:
        return "", None, None
    return final.text, final.language, (final.t - sent) * 1000


async def _with_backoff(call: Any) -> tuple[str, str | None, float | None]:
    for delay in (*BACKOFF_S, None):
        try:
            result: tuple[str, str | None, float | None] = await call()
            return result
        except ProviderError as e:
            if delay is None or e.kind not in (ErrorKind.rate_limit, ErrorKind.quota, ErrorKind.unavailable):
                raise
            await asyncio.sleep(delay)
    raise AssertionError("unreachable")


async def evaluate(
    stream: bool = False, limit: int | None = None, folder: Path = SYNTH, language: str = "auto"
) -> dict[str, Any]:
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    items = manifest["items"][:limit] if limit else manifest["items"]
    speech = SarvamSpeech(default_secrets())
    rows: list[dict[str, Any]] = []
    try:
        for it in items:
            wav = (folder / it["file"]).read_bytes()
            t0 = time.perf_counter()
            hyp, lang, lat = await _with_backoff(lambda wav=wav: _one(speech, wav, stream, language))
            await asyncio.sleep(PACE_S)
            s = score(it["reference"], hyp)
            rows.append(
                {
                    "id": it["id"],
                    "language": it["language"],
                    "condition": it["condition"],
                    "voice": it["voice"],
                    "reference": it["reference"],
                    "hypothesis": hyp,
                    "detected": lang,
                    "wer": s.wer,
                    "wer_folded": s.wer_folded,
                    "cer": s.cer,
                    "ref_words": s.ref_words,
                    "latency_ms": lat,
                    "wall_ms": (time.perf_counter() - t0) * 1000,
                }
            )
    finally:
        await speech.aclose()
    return {
        "stream": stream,
        "language": language,
        "source": items[0]["source"] if items else None,
        "rows": rows,
        "summary": summarize(rows),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        for key in (f"{r['language']}/{r['condition']}", r["language"], r["condition"], "all"):
            groups.setdefault(key, []).append(r)

    def agg(rs: list[dict[str, Any]]) -> dict[str, Any]:
        words = sum(r["ref_words"] for r in rs) or 1
        lats = sorted(r["latency_ms"] for r in rs if r["latency_ms"] is not None)
        return {
            "n": len(rs),
            "wer": round(sum(r["wer"] * r["ref_words"] for r in rs) / words, 4),
            "wer_folded": round(sum(r["wer_folded"] * r["ref_words"] for r in rs) / words, 4),
            "cer": round(statistics.fmean(r["cer"] for r in rs), 4),
            "exact": round(sum(r["wer_folded"] == 0 for r in rs) / len(rs), 4),
            "latency_p50_ms": round(lats[len(lats) // 2], 1) if lats else None,
            "latency_p95_ms": round(lats[min(len(lats) - 1, int(0.95 * len(lats)))], 1) if lats else None,
        }

    return {k: agg(v) for k, v in sorted(groups.items())}


def write_report(result: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "wer.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    s = result["summary"]
    lines = [
        f"# STT WER report — Sarvam saaras:v4 ({'realtime stream' if result['stream'] else 'REST'}, "
        f"language {result.get('language', 'auto')}, mode codemix)",
        "",
        f"- **fixtures:** {result['source']}"
        + (" (SYNTHETIC speech: overstates real-world accuracy)" if str(result["source"]).startswith("synth") else ""),
        f"- **generated:** {datetime.now().isoformat(timespec='seconds')}",
        "- WER after romanizing both sides; folded WER also merges romanization variants (see audio.py).",
        "",
        "| Group | n | WER | WER (folded) | CER | exact | latency p50 / p95 ms |",
        "|---|---|---|---|---|---|---|",
    ]
    for k, v in s.items():
        lines.append(
            f"| {k} | {v['n']} | {v['wer']:.3f} | {v['wer_folded']:.3f} | {v['cer']:.3f} | {v['exact']:.2f} | "
            f"{v['latency_p50_ms']} / {v['latency_p95_ms']} |"
        )
    worst = sorted(result["rows"], key=lambda r: -r["wer_folded"])[:12]
    lines += ["", "## Worst 12", "", "| id | reference | hypothesis | WER (folded) |", "|---|---|---|---|"]
    for r in worst:
        lines.append(f"| {r['id']} | {r['reference']} | {r['hypothesis']} | {r['wer_folded']:.2f} |")
    path = out_dir / "wer.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main_gen(voices: str | None) -> int:
    m = asyncio.run(generate(tuple(voices.split(",")) if voices else DEFAULT_VOICES))
    print(f"wrote {m}")
    return 0


def main_wer(stream: bool, limit: int | None, out: Path, language: str = "auto", folder: Path = SYNTH) -> int:
    result = asyncio.run(evaluate(stream=stream, limit=limit, language=language, folder=folder))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = write_report(result, out / f"{stamp}-wer-{'stream' if stream else 'rest'}-{language}")
    print(json.dumps(result["summary"].get("all"), ensure_ascii=False))
    print(f"→ {path}")
    return 0
