"""Synchronise a complete lyric sheet or a corrected fragment.

1. Find ordered, accent-insensitive anchors by sequence alignment.
2. Transfer reliable LRC times after estimating intro offsets.
3. Fit missing words against vocal energy and, when available, Whisper attention.
4. Enforce increasing boundaries and label estimates for human review.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from rapidfuzz import fuzz, process

from .common import UserError
from .lyrics import Word
from .reference import MAX_WORDS, Cue, key, parse

Refiner = Callable[[list[Cue], list[Word]], dict[int, tuple[float, float]]]


@dataclass(frozen=True)
class Match:
    pairs: dict[int, int]
    first: int
    after: int


def match(cues: list[Cue], heard: list[Word], partial: bool = False) -> Match:
    """Needleman–Wunsch with optional free ends and a single byte of trace per cell.

    Vectorised prefix maxima solve all the insertions within one row. Backtracking
    preserves the order of repeated choruses and never reuses a recognised word.
    """
    n, m = len(cues), len(heard)
    if not n or not m:
        return Match({}, 0, m)
    if n * m > 20_000_000:
        raise UserError("Split this recording into shorter songs.")
    a = [key(w.text) for w in cues]
    b = [key(w.text) for w in heard]
    sim = process.cdist(a, b, scorer=fuzz.ratio, dtype=np.uint8)
    gap = 1.0
    prefix = np.arange(m + 1, dtype="f") * gap
    prev = np.zeros(m + 1, dtype="f") if partial else -prefix
    trace = np.zeros((n, m + 1), dtype=np.uint8)
    sizes = np.array([len(w) for w in b])
    for i, label in enumerate(a):
        s = sim[i]
        # Very short articles and pronouns should not anchor unrelated lines.
        reliable = (s >= 74) & (np.minimum(sizes, len(label)) >= 3)
        exact = (s == 100) & bool(label)
        sim[i, ~reliable & ~exact] = 0
        bonus = 2.8 if len(label) >= 4 else 1.7
        scores = np.where(exact, bonus, np.where(reliable, s / 100 + 0.35, -1.05))
        diagonal = prev[:-1] + scores
        above = prev[1:] - gap
        row = np.empty(m + 1, dtype="f")
        row[0] = -(i + 1) * gap
        row[1:] = np.maximum(diagonal, above)
        updated = np.maximum.accumulate(row + prefix) - prefix
        trace[i, 1:] = np.where(updated[1:] > row[1:] + 0.001, 2, np.where(diagonal >= above, 0, 1))
        prev = updated
    i, j = n, int(np.argmax(prev)) if partial else m
    after = j
    pairs = {}
    while i and j:
        step = trace[i - 1, j]
        if step == 2:
            j -= 1
        elif step == 1:
            i -= 1
        else:
            i, j = i - 1, j - 1
            if sim[i, j] and a[i] and b[j]:
                pairs[i] = j
    if partial and len(pairs) < min(2, n):
        raise UserError(
            "Could not locate that passage. Include a few correct words "
            "before and after the change or paste the entire song."
        )
    return Match(dict(sorted(pairs.items())), j if partial else 0, after)


def _repeat_span(lines: list[tuple[str, ...]], first: int) -> int:
    """Find the longest complete run of lines previously sung in this song."""
    size = 1
    for end in range(1, len(lines)):
        if lines[end - 1] != lines[-1]:
            continue
        length = 1
        while length < min(end, len(lines) - end, len(lines) - first, 12):
            if lines[end - length - 1] != lines[-length - 1]:
                break
            length += 1
        size = max(size, length)
    return sum(map(len, lines[-size:]))


def _repeat_count(
    before: list[Cue], block: list[Cue], after: list[Cue], heard: list[Word], limit: int
) -> int:
    """Require new anchors for each copy, even when the page asks for more."""
    size = len(block)
    needed = min(size, max(2, math.ceil(size / 3)))
    if len(heard) < needed * 2 or limit < 2:
        return 1
    previous = len(match(before + block + after, heard).pairs)
    for count in range(2, limit + 1):
        pairs = match(before + block * count + after, heard).pairs
        hits = Counter((i - len(before)) // size for i in pairs)
        if len(pairs) - previous < needed or any(hits[i] < needed for i in range(count)):
            return count - 1
        previous = len(pairs)
    return limit


def _expand_repeats(cues: list[Cue], heard: list[Word], anchors: dict[int, int], duration: float):
    # Keep the preview verbatim. Use the transcript between neighbouring lyrics
    # to tell a repeated chorus from an instrumental outro or a shorter release.
    lines = []
    result, counts, positions = [], [], []
    available = min(MAX_WORDS, int(duration * 30), 20_000_000 // max(len(heard), 1)) - len(cues)
    start = first = 0
    for end, cue in enumerate(cues, 1):
        if not cue.break_after:
            continue
        positions.extend(range(len(result), len(result) + end - start))
        result.extend(cues[start:end])
        lines.append(tuple(key(c.text) for c in cues[start:end]))
        start = end
        if cue.repeat == 1:
            continue
        size = _repeat_span(lines, first)
        # A stray word in the chorus can also match the end of the preceding
        # verse. Re-evaluate the nearby words with every proposed repeat so
        # one bad boundary cannot hide an entire performance.
        a, b = max(0, end - size - 8), min(len(cues), end + 8)
        lo = next((anchors[i] + 1 for i in range(a - 1, -1, -1) if i in anchors), 0)
        hi = next((anchors[i] for i in range(b, len(cues)) if i in anchors), len(heard))
        block = cues[end - size : end]
        limit = min(cue.repeat, 1 + available // size)
        # Include copies already accepted in this window. Adjacent marks
        # must not both claim the same extra performance.
        before = result[positions[a] : -size]
        count = _repeat_count(before, block, cues[end:b], heard[lo:hi], limit)
        counts.append([count, cue.repeat])
        result.extend(block * (count - 1))
        available -= size * (count - 1)
        first = len(lines)
    return result, counts


class VocalClock:
    """An invertible timeline in which silent frames have very little weight."""

    def __init__(self, audio: np.ndarray | None, duration: float):
        self.times = np.array([0.0, duration])
        self.mass = self.times
        self.active_times = np.empty(0)
        self.left, self.right = 0.0, duration
        if audio is None or len(audio) < 640:
            return
        frames = audio[: len(audio) // 320 * 320].reshape(-1, 320)
        rms = np.sqrt(np.mean(frames * frames, axis=1))
        ref = max(float(np.percentile(rms, 90)), float(np.max(rms)) * 0.12, 1e-6)
        level = np.clip(rms / ref, 0.0, 1.0)
        live = np.flatnonzero(level > 0.075)
        if len(live) < 3:
            return
        self.active_times = live * 0.02
        self.left = max(0.0, (int(live[0]) - 2) * 0.02)
        self.right = min(duration, (int(live[-1]) + 3) * 0.02)
        weights = 0.006 + np.minimum(1, np.maximum(0, level - 0.03) * 5)
        self.mass = np.concatenate(([0.0], np.cumsum(weights, dtype="d")))
        self.times = np.linspace(0, duration, len(self.mass))

    def divide(self, left: float, right: float, fractions: np.ndarray) -> np.ndarray:
        a, b = np.interp([left, right], self.times, self.mass)
        points = np.interp(a + fractions * (b - a), self.mass, self.times)
        # A fraction of zero can land at the beginning of a long quiet gap.
        # Move it to the next onset if there is real vocal activity in this span.
        if len(self.active_times):
            for i, point in enumerate(points):
                cursor = np.searchsorted(self.active_times, point)
                if cursor < len(self.active_times):
                    active = self.active_times[cursor]
                    if point + 0.09 < active < right - 0.07:
                        points[i] = active - 0.025
        return points


def estimate_shift(
    cues: list[Cue], heard: list[Word], pairs: dict[int, int], fallback: float = 0
) -> float:
    offsets = [
        heard[j].start - cues[i].start for i, j in pairs.items() if cues[i].start is not None
    ]
    if len(offsets) < 2:
        return fallback
    middle = float(np.median(offsets))
    deviations = np.abs(np.asarray(offsets) - middle)
    if np.median(deviations) > 1.25 or abs(middle) < 0.16:
        return 0.0
    return round(middle, 3)


def _syllables(text: str) -> float:
    value = key(text)
    groups = len(re.findall(r"[aeiouyαεηιουω]+", value))
    return max(1.0, 0.54 * groups + 0.14 * len(value) + 0.36)


def ordered(values, weights, left, right, minimum) -> np.ndarray:
    """Weighted isotonic regression with a positive minimum separation."""
    n = len(values)
    index = np.arange(n) * minimum
    y = np.clip(np.asarray(values) - index, left, right - minimum * n)
    blocks = []
    for i, (v, w) in enumerate(zip(y, weights)):
        blocks.append((i, i + 1, v, w))
        while len(blocks) > 1 and blocks[-2][2] > blocks[-1][2]:
            _, b, v2, w2 = blocks.pop()
            a, _, v1, w1 = blocks.pop()
            blocks.append((a, b, (v1 * w1 + v2 * w2) / (w1 + w2), w1 + w2))
    for a, b, v, _ in blocks:
        y[a:b] = v
    return y + index


def _fit(
    cues: list[Cue],
    starts: np.ndarray,
    ends: np.ndarray,
    kinds: list[str],
    left: float,
    right: float,
    clock: VocalClock,
) -> list[Word]:
    n = len(cues)
    if right - left < n / 30:
        raise UserError("Too many words for the length of this recording. Check the lyrics.")
    minimum = min(0.065, 0.8 * (right - left) / n)
    influence = {"timed": 35, "matched": 25, "aligned": 9, "estimated": 1}
    weights = [influence[k] for k in kinds]
    positions = ordered(starts, weights, left, right, minimum)
    result = []
    for i, (cue, pos) in enumerate(zip(cues, positions)):
        next_start = positions[i + 1] if i + 1 < n else right
        end = ends[i]
        if not math.isfinite(end) or end < pos + minimum:
            end = min(next_start, pos + max(0.80, 0.64 * _syllables(cue.text)))
            if i + 1 == n:
                end = min(end, max(clock.right, pos + minimum))
        # The two ways of adding the minimum gap can straddle a half millisecond.
        # Clamp to the actual next position before rounding for the editor.
        end = min(next_start, max(pos + minimum, end))
        result.append(
            Word(cue.text, round(float(pos), 3), round(float(end), 3), cue.break_after, kinds[i])
        )
    return result


def sync(
    text: str,
    heard: list[Word],
    duration: float,
    *,
    audio: np.ndarray | None = None,
    partial: bool = False,
    refine: Refiner | None = None,
    trimmed_start: float = 0,
) -> tuple[list[Word], dict]:
    cues = parse(text)
    if partial and not heard:
        raise UserError("Paste the full lyrics when no words were recognized.")
    matches = match(cues, heard, partial)
    repeats = []
    if not partial and any(c.repeat > 1 for c in cues) and all(c.start is None for c in cues):
        expanded, repeats = _expand_repeats(cues, heard, matches.pairs, duration)
        if len(expanded) > len(cues):
            cues = expanded
            matches = match(cues, heard)
    shift = estimate_shift(
        cues, heard, matches.pairs, -trimmed_start if any(c.start is not None for c in cues) else 0
    )
    clock = VocalClock(audio, duration)
    n = len(cues)
    left, right = 0.0, duration
    if partial:
        left = heard[matches.first].start
        right = heard[matches.after - 1].end
    starts = np.full(n, np.nan)
    ends = np.full(n, np.nan)
    kinds = ["estimated"] * n
    for i, j in matches.pairs.items():
        w = heard[j]
        starts[i], ends[i], kinds[i] = w.start, w.end, "matched"
    for i, cue in enumerate(cues):
        if cue.start is None:
            continue
        t = cue.start + shift
        if not (left <= t < right):
            continue
        # Reject displaced lines from alternate edits, live takes, or different releases.
        if math.isfinite(starts[i]) and abs(t - starts[i]) > 1.15:
            continue
        if cue.precision == "line" and i in matches.pairs:
            continue
        starts[i], kinds[i] = t, "timed"
        if cue.end is not None:
            ends[i] = min(right, cue.end + shift)
        elif not math.isfinite(ends[i]) or ends[i] <= t:
            ends[i] = np.nan

    # Drop individual catalogue outliers that would move an entire passage backwards.
    for i, kind in enumerate(kinds):
        if kind != "timed":
            continue
        earlier = starts[:i][np.isfinite(starts[:i])]
        later = starts[i + 1 :][np.isfinite(starts[i + 1 :])]
        if (len(earlier) and earlier[-1] >= starts[i]) or (len(later) and later[0] <= starts[i]):
            if i in matches.pairs:
                w = heard[matches.pairs[i]]
                starts[i], ends[i], kinds[i] = w.start, w.end, "matched"
            else:
                starts[i], ends[i], kinds[i] = np.nan, np.nan, "estimated"

    anchors = list(np.flatnonzero(np.isfinite(starts)))
    first, last = clock.left, clock.right
    if heard:
        first, last = (heard[matches.first].start, heard[matches.after - 1].end)
        if audio is not None and not partial:
            if not anchors or anchors[0] > 0:
                first = min(first, clock.left)
            if not anchors or anchors[-1] < n - 1:
                last = max(last, clock.right)
    for a, b in zip([-1, *anchors], [*anchors, n]):
        missing = b - a - 1
        if missing <= 0:
            continue
        lo = first if a < 0 else starts[a]
        hi = last if b == n else starts[b]
        if b == n and hi <= lo + missing * 0.10:
            hi = min(right, lo + (missing + 1) * 0.4)
        if a < 0 and lo >= hi - missing * 0.10:
            lo = max(left, hi - missing * 0.4)
        previous_has_room = (
            a >= 0 and math.isfinite(ends[a]) and ends[a] > lo and hi - ends[a] >= 0.12 * missing
        )
        if previous_has_room:
            lo = ends[a]
        include_previous = a >= 0 and not previous_has_room
        lengths = np.array([_syllables(c.text) for c in cues[a + 1 - int(include_previous) : b]])
        fractions = np.concatenate(([0.0], np.cumsum(lengths)[:-1])) / lengths.sum()
        guesses = clock.divide(lo, hi, fractions[int(include_previous) :])
        starts[a + 1 : b] = guesses
        if b == n:
            ends[-1] = min(hi, starts[-1] + max(0.85, _syllables(cues[-1].text)))

    initial = _fit(cues, starts, ends, kinds, left, right, clock)
    if refine and "estimated" in kinds:
        forced = refine(cues, initial)
        for i, (a, b) in forced.items():
            if kinds[i] == "estimated" and left <= a < b <= right + 0.01:
                starts[i], ends[i], kinds[i] = a, b, "aligned"
        initial = _fit(cues, starts, ends, kinds, left, right, clock)

    stats = dict(Counter(kinds))
    stats.update(total=n, shift=shift, matches=len(matches.pairs), partial=partial)
    if repeats:
        stats["repeats"] = repeats
    if partial:
        initial = heard[: matches.first] + initial + heard[matches.after :]
    return initial, stats
