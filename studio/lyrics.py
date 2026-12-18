"""Timed words are the editable source of truth. Times are seconds, never frame indices."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .common import UserError, clean_text


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float
    break_after: bool = False
    timing: str = "asr"


def split_token(text: str, start: float, end: float) -> list[Word]:
    """A token may span several orthographic words. Split only inside its own interval."""
    parts = clean_text(text).split()
    if not parts:
        return []
    total = sum(len(part) for part in parts)
    output = []
    position = 0
    for part in parts:
        a = start + (end - start) * position / total
        position += len(part)
        b = start + (end - start) * position / total
        output.append(Word(part, a, b))
    return output


def tidy_recognition(words: list[Word], duration: float) -> list[Word]:
    """Resolve punctuation fragments, duplicate boundaries and zero-length Whisper words."""
    merged: list[Word] = []
    for w in words:
        if not w.text or not math.isfinite(w.start + w.end) or w.start >= duration:
            continue
        if merged and re.fullmatch(r"[.,…:!?;;’»”]+", w.text):
            last = merged[-1]
            merged[-1] = replace(last, text=last.text + w.text, end=max(last.end, w.end))
        else:
            merged.append(w)
    result: list[Word] = []
    for i, word in enumerate(merged):
        a = min(duration, max(0.0, word.start, result[-1].end if result else 0))
        next_start = merged[i + 1].start if i + 1 < len(merged) else duration
        b = min(duration, max(a + 0.06, min(word.end, next_start)))
        if b - a < 0.01:
            if result:
                result[-1] = replace(result[-1], text=result[-1].text + " " + word.text)
            continue
        result.append(replace(word, start=round(float(a), 3), end=round(float(b), 3)))
    if not result:
        raise UserError(
            "Δεν εντοπίστηκαν στίχοι. Έλεγξε ότι ακούγεται η φωνή, διάλεξε γλώσσα "
            "ή δοκίμασε μεγαλύτερο μοντέλο."
        )
    return result


def read_words(data: object, duration: float) -> list[Word]:
    """Validate human corrections instead of silently shifting later words."""
    if not isinstance(data, list) or not data:
        raise UserError("Χρειάζεται τουλάχιστον μία λέξη με αρχή και τέλος.")
    output = []
    for i, item in enumerate(data, 1):
        try:
            text = clean_text(item["text"])
            start, end = round(float(item["start"]), 3), round(float(item["end"]), 3)
            force = item.get("break_after", False)
        except (KeyError, ValueError, TypeError, OverflowError) as error:
            raise UserError(f"Λέξη {i} · χρειάζονται text, start και end.") from error
        if not text or len(text) > 160 or not isinstance(force, bool):
            raise UserError(f"Λέξη {i} · έλεγξε το κείμενο και την αλλαγή γραμμής.")
        if not (0 <= start < end <= duration + 0.003) or start >= duration:
            raise UserError(f"Λέξη {i} «{text}» · έλεγξε τους χρόνους (0–{duration:.3f} δευτ.).")
        if output and start < output[-1].end - 0.0001:
            raise UserError(f"Λέξη {i} «{text}» · ξεκινά πριν τελειώσει η προηγούμενη.")
        timing = item.get("timing", "edited")
        if timing not in ("asr", "edited", "matched", "timed", "aligned", "estimated"):
            raise UserError(f"Λέξη {i} · άγνωστος τύπος συγχρονισμού.")
        output.append(Word(text, start, end, force, timing))
    return output


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise UserError(f"Δεν διαβάζεται το αρχείο στίχων {path.name}.") from error
    if isinstance(data, list):
        return {"words": data}
    if not isinstance(data, dict) or "words" not in data:
        raise UserError("Το JSON πρέπει να περιέχει μια λίστα words.")
    return data


def shifted(words: list[Word], seconds: float, duration: float) -> list[Word]:
    adjusted = [
        replace(w, start=max(0.0, w.start + seconds), end=min(duration, w.end + seconds))
        for w in words
        if w.end + seconds > 0 and w.start + seconds < duration
    ]
    if not adjusted:
        raise UserError("Η μετατόπιση έβγαλε όλους τους στίχους εκτός του τραγουδιού.")
    return adjusted


def phrases(
    words: list[Word], width: Callable[[str], float], max_width: float = 1580, gap: float = 0.95
) -> list[list[Word]]:
    """Balance lines by measured glyph width, pauses and punctuation.

    Very long single words get fitted by the renderer. Explicit line breaks and
    long pauses are hard boundaries. The remaining choices use dynamic programming.
    """
    lines = []
    widths = [width(w.text) for w in words]
    space = width(" ")
    n = len(words)
    costs = [float("inf")] * n + [0.0]
    after = [0] * n
    for i in reversed(range(n)):
        used = 0.0
        for j in range(i, min(n, i + 10)):
            used += widths[j] + (space if j > i else 0)
            if j > i and (used > max_width or words[j].end - words[i].start > 7.5):
                break
            pause = words[j + 1].start - words[j].end if j + 1 < n else math.inf
            hard = words[j].break_after or pause >= gap
            punctuation = words[j].text.endswith((".", "!", "?", "…", ";", ",", ":"))
            ragged = (1 - min(1.0, used / max_width)) ** 2
            penalty = 0.27 + ragged * (0.62 if hard else 1)
            if j == i and not hard:
                penalty += 0.75
            if not (punctuation or hard):
                penalty += max(0.0, 0.4 - pause)
            candidate = penalty + costs[j + 1]
            if candidate <= costs[i]:
                costs[i], after[i] = candidate, j + 1
            if hard:
                break
    i = 0
    while i < n:
        lines.append(words[i : after[i]])
        i = after[i]
    return lines


def lrc(lines: list[list[Word]]) -> str:
    def stamp(t: float) -> str:
        mins, remainder = divmod(round(t * 100), 6000)
        return f"{mins:02d}:{remainder // 100:02d}.{remainder % 100:02d}"

    result = []
    for line in lines:
        timed = " ".join(f"<{stamp(w.start)}>{w.text}" for w in line)
        result.append(f"[{stamp(line[0].start)}]{timed}<{stamp(line[-1].end)}>")
    return "\n".join(result) + "\n"
