"""Reference selection and repeatable alignment for new and existing songs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np

from . import media
from .alignment import sync
from .catalog import auto_search
from .common import LANGUAGES, Options, Progress, UserError
from .forced import refine
from .lyrics import Word, read_json, read_words
from .recognize import SR, active_ranges, missed_vocals
from .reference import MAX_TEXT, parse

SPEECH = "voice.flac"


@dataclass(frozen=True)
class Reference:
    text: str = ""
    partial: bool = False
    online: bool = False
    catalog_id: int | None = None

    def __post_init__(self):
        if not isinstance(self.text, str) or len(self.text) > MAX_TEXT:
            raise UserError("Check your lyrics.")
        if type(self.online) is not bool or type(self.partial) is not bool:
            raise UserError("Unknown lyrics option.")
        if self.catalog_id is not None and type(self.catalog_id) is not int:
            raise UserError("Invalid search result.")
        if self.text:
            parse(self.text)
        if self.partial and not self.text:
            raise UserError("Add the passage you want to correct.")
        if self.text and self.online:
            raise UserError("Choose either pasted lyrics or automatic lookup.")

    @classmethod
    def from_file(cls, path: Path, partial=False):
        try:
            return cls(path.read_text(encoding="utf-8-sig"), partial=partial)
        except (UnicodeError, OSError) as exc:
            raise UserError("Choose a UTF-8 TXT or LRC file.") from exc


def synchronize(
    reference: Reference,
    title: str,
    duration: float,
    heard: list[Word],
    audio: np.ndarray | None,
    language: str,
    opts: Options,
    progress: Progress,
    *,
    trimmed_start: float = 0,
    song_tags: tuple[str, str] | None = None,
) -> tuple[list[Word], dict]:
    """Progress here is a fraction from zero to one relative to the alignment stage."""
    stats = {}
    found = None
    text, catalog_id = reference.text, reference.catalog_id
    if reference.online:
        progress(0.01, "Looking up lyrics on LRCLIB")
        try:
            name, artist = song_tags or (title, "")
            found = auto_search(name, duration, heard, artist)
        except UserError as error:
            if not heard:
                raise
            return heard, {"notice": f"{error} Kept the automatic transcript."}
        if found:
            text, catalog_id = found["reference"], found["id"]
        else:
            stats["notice"] = (
                "No close match on LRCLIB. Kept the automatic transcript. "
                "Try searching with the artist name or paste your lyrics."
            )
    if not text:
        if not heard:
            raise UserError(
                "No lyrics found. Choose Add or search to paste text or look up a song."
            )
        return heard, stats

    progress(0.08, "Matching lyrics to the recording")
    warning = ""

    def check_audio(cues, initial):
        nonlocal warning
        if audio is None or language not in LANGUAGES:
            return {}
        try:
            return refine(
                audio, language, opts, cues, initial, lambda p, msg: progress(0.08 + 0.9 * p, msg)
            )
        except (RuntimeError, ValueError, OSError) as exc:
            # Missing attention weights in a particular model should not invalidate
            # matches that already have reliable acoustic or LRC timestamps.
            warning = "Could not verify every word against the vocals. Check estimated timings."
            print("Whisper alignment:", exc)
            return {}

    adjusted, stats = sync(
        text,
        heard,
        duration,
        audio=audio,
        partial=reference.partial,
        refine=check_audio,
        trimmed_start=trimmed_start if catalog_id is None else 0,
    )
    if catalog_id is not None:
        stats["lrclib_id"] = catalog_id
    if found:
        stats["catalog_title"] = found["title"]
        stats["catalog_artist"] = found["artist"]
    if warning:
        stats["notice"] = warning
    elif stats["matches"] < stats["total"] * 0.22 and not stats.get("timed"):
        stats["notice"] = (
            "Few words matched the transcript. "
            "Check that these lyrics match your recording and review the timing."
        )
    progress(1, f"Matched {stats['matches']} of {stats['total']} words")
    return adjusted, stats


def review_gaps(words: list[Word], audio: np.ndarray | None, opts: Options, stats: dict):
    """Offer a listen when strong isolated vocals still have no assigned lyric."""
    stats.pop("gaps", None)
    if audio is None or opts.vocals == 100 or len(audio) < 6 * SR:
        return
    try:
        clips = active_ranges(audio)
    except UserError:
        return
    gaps = []
    for start, end in missed_vocals(audio, clips, words):
        a, b = round(start, 3), round(end, 3)
        if gaps and gaps[-1][1] == a:
            gaps[-1][1] = b
        else:
            gaps.append([a, b])
    if gaps:
        stats["gaps"] = gaps


def _fill_gap(gap, reference, current, audio, duration, language, opts, progress):
    """Only time the user's missing words within the chosen empty span."""
    if (
        audio is None
        or not isinstance(gap, list)
        or len(gap) != 2
        or not all(type(t) in (float, int) for t in gap)
        or not 0 <= gap[0] < gap[1] <= duration + 0.002
        or gap[1] - gap[0] < 0.25
    ):
        raise UserError("Choose a gap in the saved vocal track.")
    if (
        not reference.text
        or reference.partial
        or any(c.start is not None for c in parse(reference.text))
    ):
        raise UserError("Paste plain lyrics for just this gap, without timestamps.")
    start, end = gap
    before = [w for w in current if w.end <= start]
    after = [w for w in current if w.start >= end]
    if len(before) + len(after) != len(current):
        raise UserError("This gap already contains words. Check your edits or replace the passage.")
    clip = audio[round(start * SR) : round(end * SR)]
    timed, _ = synchronize(
        reference,
        "",
        end - start,
        [],
        clip,
        language,
        opts,
        lambda p, msg: progress(1 + 98 * p, msg),
    )
    inserted = [
        replace(w, start=round(start + w.start, 3), end=round(start + w.end, 3)) for w in timed
    ]
    words = before + inserted + after
    report = {
        "notice": f"Added {len(inserted)} words. Play the passage to check the timing.",
        "aligned": sum(w.timing == "aligned" for w in words),
        "estimated": sum(w.timing == "estimated" for w in words),
    }
    return words, report


def realign(
    folder: Path,
    reference: Reference,
    progress: Progress,
    current: list[dict] | None = None,
    *,
    retry: Options | None = None,
    previous: dict | None = None,
    gap: list[float] | None = None,
) -> dict:
    """Preview a new alignment. Nothing is saved until the user chooses export."""
    data = read_json(folder / "lyrics.json")
    duration = float(data["duration"])
    speech = folder / SPEECH
    audio = None
    if speech.is_file() and not speech.is_symlink():
        pcm = media.convert(
            *media.audio_input(speech), "-ac", 1, "-ar", 16000, "-f", "f32le", "pipe:1"
        )
        audio = np.frombuffer(pcm, dtype="<f4")
    result = {}
    if gap is not None and retry is not None:
        raise UserError("Finish retrying recognition before adding missing words.")
    if retry is not None:
        from .recognize import transcribe

        if audio is None:
            raise UserError(
                "This project has no saved vocal track. Start again with the original recording."
            )
        if reference.partial:
            raise UserError("Retry with the complete lyrics, then correct individual passages.")
        opts = replace(retry, vocals=int(data.get("vocals", 0)))
        audio = audio.copy()
        heard, language, confidence = transcribe(
            audio,
            duration,
            opts,
            lambda percent, msg: progress(1 + (percent - 45) * 2.8, msg),
            allow_empty=bool(reference.text or reference.online),
        )
        result["recognition"] = {
            "heard": [asdict(word) for word in heard],
            "model": opts.model,
            "language": language,
            "confidence": confidence,
        }
    else:
        # A previous preview may have used a different model. Use its word
        # timings for further corrections until the editor saves or closes.
        recognition = previous or data
        opts = Options(model=recognition.get("model", "small"), vocals=int(data.get("vocals", 0)))
        language = recognition["language"]
        if reference.partial or gap is not None:
            base = current if current is not None else data["words"]
        else:
            base = recognition.get("heard") or data["words"]
        heard = read_words(base, duration)
    start = 77 if retry else 1
    if gap is not None:
        words, stats = _fill_gap(gap, reference, heard, audio, duration, language, opts, progress)
    else:
        tags = None
        if reference.online:
            saved = data.get("alignment", {})
            name, artist = saved.get("catalog_title"), saved.get("catalog_artist")
            if isinstance(name, str) and isinstance(artist, str) and name and artist:
                tags = name, artist
        words, stats = synchronize(
            reference,
            data["title"],
            duration,
            heard,
            audio,
            language,
            opts,
            lambda ratio, msg: progress(start + (99 - start) * ratio, msg),
            song_tags=tags,
        )
    review_gaps(words, audio, opts, stats)
    return {**result, "words": [asdict(word) for word in words], "alignment": stats}
