"""Plain text and LRC lyric references. No embedded markup reaches the renderer."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, replace

from .common import UserError, clean_text

MAX_TEXT = 120_000
MAX_WORDS = 3000
MINUTES = r"(\d{1,4}):([0-5]?\d(?:[.,:]\d{1,3})?)"
LINE = re.compile(r"\[" + MINUTES + r"\]")
TIMED_WORD = re.compile(r"<" + MINUTES + r">")
OFFSET = re.compile(r"^\[offset:\s*([+-]?\d+)\]", re.IGNORECASE | re.MULTILINE)
HEADINGS = re.compile(r"^\s*\[[^][]+\]\s*$")
REPEAT = re.compile(r"[\[(]\s*(?:[xχ×]\s*([2-9])|([2-9])\s*[xχ×])\s*[\])]$", re.IGNORECASE)
SECTIONS = re.compile(
    r"^\[(?:verse|chorus|pre[- ]?chorus|post[- ]?chorus|outro|intro|bridge|refrain|hook|"
    r"κουπλέ|ρεφρέν|estribillo|verso|coro|instrumental)(?:\s+[^]]*|:[^]]*)?\]\s*",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Cue:
    text: str
    break_after: bool = False
    start: float | None = None
    end: float | None = None
    precision: str = "plain"  # word, line or plain
    repeat: int = 1


def key(text: str) -> str:
    """Compare accents, Greek final sigma and apostrophes without changing display text."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in text if char.isalnum())


def seconds(match: re.Match) -> float:
    return int(match[1]) * 60 + float(match[2].replace(":", ".").replace(",", "."))


def stamp(t: float) -> str:
    if not math.isfinite(t) or t < 0:
        raise ValueError("Invalid timestamp")
    m, rest = divmod(round(t * 1000), 60000)
    return f"{m:02d}:{rest // 1000:02d}.{rest % 1000:03d}"


def _parse_line(line: str, time: float | None, offset: float) -> list[Cue]:
    found = list(TIMED_WORD.finditer(line))
    parts: list[tuple[str, float | None, float | None, str]] = []
    first = found[0].start() if found else len(line)
    parts.append((line[:first], time, None, "plain" if time is None else "line"))
    for i, match in enumerate(found):
        next_tag = found[i + 1] if i + 1 < len(found) else None
        a = seconds(match) + offset
        b = seconds(next_tag) + offset if next_tag else None
        text = line[match.end() : next_tag.start() if next_tag else len(line)]
        parts.append((text, a, b if b is not None and b > a else None, "word"))
    result: list[Cue] = []
    for text, a, b, precision in parts:
        tokens = [w for w in clean_text(text).split() if key(w)]
        for index, word in enumerate(tokens):
            if len(word) > 160:
                raise UserError("Check the spacing between lyrics.")
            if index == 0:
                result.append(
                    Cue(word, start=a, end=b if len(tokens) == 1 else None, precision=precision)
                )
            else:
                result.append(Cue(word))
    if result:
        result[-1] = replace(result[-1], break_after=True)
    return result


def parse(text: str) -> list[Cue]:
    """Accept UTF-8 lyric text, line LRC, repeated line tags and enhanced word LRC."""
    if not isinstance(text, str) or not text.strip():
        raise UserError("Paste your lyrics.")
    if len(text) > MAX_TEXT:
        raise UserError("These lyrics are too long for one song.")
    text = text.lstrip("\ufeff")
    offset_tag = OFFSET.search(text)
    if offset_tag and len(offset_tag[1]) > 10:
        raise UserError("Check the offset in the LRC file.")
    offset = -int(offset_tag[1]) / 1000 if offset_tag else 0.0
    lines = []
    count = 0
    for raw in text.splitlines():
        raw = raw.strip()
        repeat = 1
        if marker := REPEAT.search(raw):
            repeat = int(marker[1] or marker[2])
            raw = raw[: marker.start()].strip()
            if not raw and lines:
                last_line = lines[-1][1]
                last_line[-1] = replace(last_line[-1], repeat=repeat)
        if not raw or HEADINGS.fullmatch(raw):
            continue
        stamps = []
        while tag := LINE.match(raw):
            stamps.append(seconds(tag))
            raw = raw[tag.end() :].lstrip()
        raw = SECTIONS.sub("", raw).strip()
        if not raw or HEADINGS.fullmatch(raw):
            continue
        for line_start in stamps or [None]:
            t = line_start + offset if line_start is not None else None
            delta = line_start - stamps[0] if stamps else 0
            cues = _parse_line(raw, t, offset + delta)
            if cues:
                if repeat > 1:
                    cues[-1] = replace(cues[-1], repeat=repeat)
                count += len(cues)
                if count > MAX_WORDS:
                    raise UserError(f"Use up to {MAX_WORDS} words per song.")
                lines.append((cues[0].start, cues))
    if not lines:
        raise UserError("No lyrics found in this text.")
    if all(t is not None for t, _ in lines):
        lines.sort(key=lambda pair: pair[0])
    return [cue for _, line in lines for cue in line]


def plain(cues: list[Cue]) -> str:
    return "".join(c.text + ("\n" if c.break_after else " ") for c in cues).strip()
