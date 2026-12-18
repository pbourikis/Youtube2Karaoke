"""Local word-level transcription of the vocal stem, without translation."""

from __future__ import annotations

import math
import re
from dataclasses import replace

import numpy as np

from .common import LANGUAGES, Options, Progress, UserError, threads
from .lyrics import Word, split_token, tidy_recognition
from .models import model_folder
from .reference import key

SR = 16000
TAG = re.compile(
    r"^(?:[\[(]?\s*(?:music|instrumental|m[uú]sica|μουσική|applause|singing)\s*[\])]?"
    r"|[♬♪♫\s]+|(?:(?:υπ[όο]τιτλοι|subtitles)\s+)?authorwave.*)$",
    re.IGNORECASE,
)


def load_model(options: Options, progress: Progress):
    from faster_whisper import WhisperModel

    name = options.model
    progress(46, f"Preparing Whisper · {name}")
    try:
        path = model_folder(name, progress)
        progress(49, f"Loading Whisper · {name}")
        return WhisperModel(
            str(path),
            device=options.device,
            compute_type="int8" if options.device == "cpu" else "float16",
            cpu_threads=threads(),
            local_files_only=True,
        )
    except UserError:
        raise
    except Exception as error:
        raise UserError(
            "Could not load Whisper. Check your connection to Hugging Face, "
            "available memory and disk space. Try the small model on CPU."
            f"\n{str(error)[:200]}"
        ) from error


def language_sample(audio: np.ndarray) -> np.ndarray:
    """Take up to three vocal-rich excerpts. Avoid guessing from a silent intro."""
    if len(audio) <= 27 * SR:
        return audio
    excerpts = []
    step = SR // 4
    for region in np.array_split(audio, 3):
        frames = region[: len(region) // step * step].reshape(-1, step)
        energy = np.mean(np.square(frames), axis=1)
        # A sustained voice is more useful than one loud transient.
        weights = np.log1p(energy * 10000)
        best = int(np.argmax(np.convolve(weights, np.ones(36), mode="valid")))
        excerpts.append(region[best * step : best * step + 9 * SR])
    return np.concatenate(excerpts)


def active_ranges(audio: np.ndarray) -> list[float]:
    """Trim long quiet stretches without deleting samples from the song timeline."""
    step = SR // 10
    blocks = audio[: len(audio) // step * step].reshape(-1, step)
    rms = np.sqrt(np.mean(blocks**2, axis=1))
    threshold = max(0.001, float(np.percentile(rms, 95)) * 0.035)
    active = np.flatnonzero(rms > threshold)
    if not len(active):
        raise UserError("No vocals detected. Check the file or try another mix.")
    groups = np.split(active, np.flatnonzero(np.diff(active) > 40) + 1)
    intervals = []
    for group in groups:
        if len(group) < 2:
            continue
        a = max(0.0, group[0] / 10 - 0.55)
        b = min(len(audio) / SR, group[-1] / 10 + 0.85)
        intervals.extend((float(a), float(b)))
    return intervals or [0.0, len(audio) / SR]


def missed_vocals(
    audio: np.ndarray, clips: list[float], words: list[Word]
) -> list[tuple[float, float]]:
    """Find sustained vocal energy in long gaps, excluding instrumental breaks."""
    step = SR // 10
    frames = audio[: len(audio) // step * step].reshape(-1, step)
    if len(frames) < 60:
        return []
    rms = np.sqrt(np.mean(frames**2, axis=1))
    strong = rms > max(0.003, float(np.percentile(rms, 95)) * 0.18)
    spans = []
    cursor = 0
    for left, right in zip(clips[::2], clips[1::2]):
        while cursor < len(words) and words[cursor].end <= left:
            cursor += 1
        while left < right:
            following = words[cursor] if cursor < len(words) else None
            stop = min(right, following.start) if following else right
            if stop - left >= 6:
                # Split an entire missed Whisper window into smaller, balanced pieces.
                count = math.ceil((stop - left) / 16)
                length = (stop - left) / count
                a = left
                for i in range(count):
                    # Keep internal boundaries stable if a word just outside a
                    # window moves by a few milliseconds after re-encoding.
                    b = stop if i == count - 1 else left + round((i + 1) * length)
                    if strong[round(a * 10) : round(b * 10)].mean() >= 0.4:
                        spans.append((a, b))
                    a = b
            if not following or following.end >= right:
                break
            left = following.end
            cursor += 1
    return spans


def _speech(segment) -> bool:
    return (
        bool(segment.words)
        and not TAG.fullmatch(segment.text.strip())
        and not (segment.no_speech_prob > 0.85 and segment.avg_logprob < -0.8)
    )


def _retry_window(model, audio, language, start, end, rate, context) -> list[Word]:
    """Use context on both sides. Only keep words centred in this empty interval."""
    before, after = context
    lo = max(0, round((start - before) * SR))
    clip = audio[lo : round((end + after) * SR)]
    if rate != 1:
        # A slower analysis copy can help with fast syllables. Always map model
        # times back to the original clock. The exported audio is never resampled here.
        clip = np.interp(np.arange(0, len(clip), rate), np.arange(len(clip)), clip).astype("f")
    segments, _ = model.transcribe(
        clip,
        language=language,
        task="transcribe",
        word_timestamps=True,
        beam_size=3,
        temperature=0.0,
        max_new_tokens=280,
        condition_on_previous_text=False,
        vad_filter=False,
        max_initial_timestamp=2.0,
    )
    words, probabilities = [], []
    for segment in segments:
        if _speech(segment):
            for token in segment.words:
                a, b = lo / SR + token.start * rate, lo / SR + token.end * rate
                if not start <= (a + b) / 2 < end or not key(token.word):
                    continue
                words.extend(split_token(token.word, max(a, start), min(b, end)))
                probabilities.append(token.probability)
        if segment.end >= len(clip) / SR - 0.65:
            break
    # Avoid adding credits, closing phrases and long repetitive hallucinations.
    distinct = {key(w.text) for w in words}
    if (
        len(words) < 3
        or len(distinct) < max(3, len(words) * 0.18)
        or np.mean(probabilities) < 0.45
        or words[-1].end - words[0].start < 1.0
        or any("authorwave" in item for item in distinct)
    ):
        return []
    return tidy_recognition(words, end)


def recover(model, audio, language, clips, words, progress) -> list[Word]:
    """Preserve existing timestamps and restrict retries to active, untranscribed spans."""
    spans = missed_vocals(audio, clips, words)
    recovered = []
    for index, (start, end) in enumerate(spans):
        progress(68 + 4 * index / len(spans), f"Checking missed vocals · {index + 1}/{len(spans)}")
        # A fresh vocal range already has a lead-in. At an artificial split,
        # include part of the preceding phrase so the next word has context.
        context = (0.25, 0.65) if start in clips[::2] else (0.5, 0.5)
        if index and abs(spans[index - 1][1] - start) < 0.001:
            context = (5.0, 1.0)
        for rate, margins in ((1.0, context), (0.84, (0.5, 0.5))):
            found = _retry_window(model, audio, language, start, end, rate, margins)
            if found:
                recovered.extend(found)
                break
    return sorted(words + recovered, key=lambda w: w.start) if recovered else words


def tighten_silence(words: list[Word], audio: np.ndarray) -> list[Word]:
    """Trim long silent margins that Whisper often assigns to a phrase boundary.

    Look for two active 20 ms frames out of three, so a single click cannot
    trigger the first lyric. Preserve quiet consonants with small guard intervals.
    """
    step = SR // 50
    frames = audio[: len(audio) // step * step].reshape(-1, step)
    if len(frames) < 3:
        return words
    level = np.sqrt(np.mean(frames * frames, axis=1))
    threshold = max(0.001, float(np.percentile(level, 95)) * 0.035, float(level.max()) * 0.014)
    voiced = np.convolve((level > threshold).astype("i"), [1, 1, 1], mode="same") >= 2
    result = []
    for i, word in enumerate(words):
        start, end = word.start, word.end
        left = max(0, int(start * 50))
        right = min(len(voiced), round(end * 50))
        hits = np.flatnonzero(voiced[left:right])
        if len(hits) >= 2:
            lead = i == 0 or start - words[i - 1].end >= 0.18
            tail = i + 1 == len(words) or words[i + 1].start - end >= 0.18
            if (lead or end - start >= 0.52) and hits[0] >= 5:
                start = min(end - 0.07, max(start, (left + int(hits[0])) * 0.02 - 0.03))
            if (tail or end - start >= 0.62) and right - left - hits[-1] >= 9:
                end = min(end, max(start + 0.07, (left + int(hits[-1])) * 0.02 + 0.08))
        result.append(replace(word, start=round(start, 3), end=round(end, 3)))
    return result


def transcribe(
    audio: np.ndarray,
    duration: float,
    options: Options,
    progress: Progress,
    allow_empty: bool = False,
) -> tuple[list[Word], str, float | None]:
    progress(45, "Preparing vocals")
    peak = float(np.max(np.abs(audio)))
    if not np.isfinite(peak) or peak < 0.0001:
        if allow_empty:
            return [], options.language, None
        raise UserError("The vocals are too quiet. Add lyrics or an LRC file and try again.")
    audio *= 0.92 / peak
    clips = active_ranges(audio)
    model = load_model(options, progress)
    language, confidence = options.language, None
    if language == "auto":
        progress(50, "Detecting language")
        sample = language_sample(audio[round(clips[0] * SR) : round(clips[-1] * SR)])
        _, _, scores = model.detect_language(audio=sample)
        scores = dict(scores)
        language = max(LANGUAGES, key=lambda key: scores.get(key, 0))
        confidence = float(scores.get(language, 0))
    caption = f"Timing words · {LANGUAGES[language]}"
    progress(52, caption)
    # Singing has long held notes. Speech VAD can discard them, so use the
    # energy intervals above in original absolute seconds instead.
    segments, _ = model.transcribe(
        audio,
        task="transcribe",
        language=language,
        word_timestamps=True,
        beam_size=5,
        temperature=(0.0, 0.2, 0.4),
        condition_on_previous_text=False,
        clip_timestamps=clips,
        vad_filter=False,
        max_initial_timestamp=2.0,
        hallucination_silence_threshold=2.5,
    )
    words: list[Word] = []
    for seg in segments:
        progress(
            52 + min(1.0, seg.end / duration) * 16,
            f"{caption} · {min(100, round(seg.end / duration * 100))}%",
        )
        if not _speech(seg):
            continue
        for token in seg.words:
            if token.word.strip() in {"♪", "♫", "♬"}:
                continue
            words.extend(split_token(token.word, token.start, token.end))
    if words:
        words = tidy_recognition(words, duration)
    if options.vocals != 100:
        words = recover(model, audio, language, clips, words, progress)
    if allow_empty and not words:
        return [], language, confidence
    return tighten_silence(tidy_recognition(words, duration), audio), language, confidence
