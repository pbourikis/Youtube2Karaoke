"""Use Whisper's cross-attention DTW path for missing words in supplied lyrics."""

from __future__ import annotations

import numpy as np

from .common import LANGUAGES, Options, Progress
from .lyrics import Word
from .recognize import SR, load_model
from .reference import Cue


def _groups(initial: list[Word], tokens: list[list[int]]):
    """Fit overlapping context around uncertain words within Whisper's 30 s limit."""
    missing = [i for i, w in enumerate(initial) if w.timing == "estimated"]
    pos = 0
    while pos < len(missing):
        start = missing[pos]
        last = start
        # Include a preceding word whenever possible because the first DTW
        # timestamp is always zero (the beginning of the audio window).
        while start > 0 and initial[last].end - initial[start - 1].start < 3.5 and last - start < 3:
            start -= 1
        cost = sum(len(t) for t in tokens[start : last + 1])
        while last + 1 < len(initial):
            if (
                initial[last + 1].end - initial[start].start > 25
                or initial[last + 1].start - initial[last].end > 3.5
                or cost + len(tokens[last + 1]) > 360
            ):
                break
            if last >= missing[pos] + 2 and not any(
                w.timing == "estimated" for w in initial[last - 1 : last + 6]
            ):
                break
            last += 1
            cost += len(tokens[last])
        yield start, last + 1
        while pos < len(missing) and missing[pos] <= last:
            pos += 1


def refine(
    audio: np.ndarray,
    language: str,
    options: Options,
    cues: list[Cue],
    initial: list[Word],
    progress: Progress,
) -> dict[int, tuple[float, float]]:
    """Only return time estimates supported by audio and neighbouring anchors."""
    from faster_whisper.audio import pad_or_trim
    from faster_whisper.tokenizer import Tokenizer

    if language not in LANGUAGES or len(audio) < 1600:
        return {}
    model = load_model(options, lambda p, msg: progress(0.04, msg))
    tokenizer = Tokenizer(
        model.hf_tokenizer, model.model.is_multilingual, task="transcribe", language=language
    )
    tokens = [tokenizer.encode(" " + c.text) for c in cues]
    groups = list(_groups(initial, tokens))
    result = {}
    for number, (a, b) in enumerate(groups, 1):
        progress(
            0.08 + 0.9 * (number - 1) / len(groups),
            f"Checking words against the vocal track · {number}/{len(groups)}",
        )
        lo = max(0, round((initial[a].start - 0.55) * SR))
        hi = min(len(audio), round((initial[b - 1].end + 0.75) * SR), lo + 29 * SR)
        fragment = audio[lo:hi]
        if len(fragment) < SR // 10 or np.max(np.abs(fragment)) < 1e-5:
            continue
        batch = tokens[a:b]
        ids = [token for word in batch for token in word]
        if len(ids) > 400 or not all(batch) or any(t >= tokenizer.eot for t in ids):
            continue
        features = model.feature_extractor(fragment)
        encoded = model.encode(pad_or_trim(features))
        frames = max(1, round(len(fragment) / 160))
        path = model.model.align(
            encoded, tokenizer.sot_sequence, [ids], frames, median_filter_width=7
        )[0]
        pairs = np.asarray(path.alignments)
        if not len(pairs):
            continue
        jumps = np.r_[True, np.diff(pairs[:, 0]) != 0]
        times = pairs[jumps, 1] / model.tokens_per_second + lo / SR
        if len(times) != len(ids) + 1:
            continue
        bounds = np.cumsum([0, *(len(t) for t in batch)])
        for i, left, right in zip(range(a, b), bounds, bounds[1:]):
            w = initial[i]
            if w.timing != "estimated":
                continue
            start, end = float(times[left]), float(times[right])
            prob = float(np.mean(path.text_token_probs[left:right]))
            if i == a:
                # The path carries leading silence into token zero. Use the first
                # audible 20 ms frame, or the pre-existing cue if already later.
                clip = fragment[: max(0, round(end * SR) - lo)]
                count = len(clip) // 320
                if count:
                    level = np.mean(clip[: count * 320].reshape(-1, 320) ** 2, axis=1)
                    active = np.flatnonzero(level > max(np.max(level) * 0.006, 1e-7))
                    if len(active):
                        start = lo / SR + max(0, int(active[0]) - 1) * 0.02
            before = initial[i - 1] if i else None
            after = initial[i + 1] if i + 1 < len(initial) else None
            if before and before.timing != "estimated":
                start = max(start, before.start + 0.07)
            if after and after.timing != "estimated":
                end = min(end, after.start)
            if (
                0.055 <= end - start <= 3.6
                and prob >= 0.08
                and abs(start - w.start) <= max(1.6, 2 * (w.end - w.start))
            ):
                result[i] = start, end
    return result
