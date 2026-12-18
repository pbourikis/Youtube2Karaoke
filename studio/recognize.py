"""Local word-level transcription of the vocal stem, without translation."""

from __future__ import annotations

import os
import re
from dataclasses import replace
from pathlib import Path

import numpy as np

from .common import LANGUAGES, Options, Progress, UserError, threads
from .lyrics import Word, split_token, tidy_recognition

SR = 16000
SIZES = {
    "tiny": "76 MB",
    "base": "145 MB",
    "small": "485 MB",
    "medium": "1,5 GB",
    "large-v3-turbo": "1,6 GB",
    "large-v3": "3,1 GB",
}
TAG = re.compile(
    r"^(?:[\[(]?\s*(?:music|instrumental|m[uú]sica|μουσική|applause|singing)\s*[\])]?"
    r"|[♬♪♫\s]+|(?:υπ[όο]τιτλοι|subtitles)\s+authorwave.*)$",
    re.IGNORECASE,
)


def load_model(options: Options, progress: Progress):
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from faster_whisper import WhisperModel
    from faster_whisper.utils import download_model

    name = options.model
    progress(46, f"Προετοιμασία Whisper · {name}")
    try:
        try:
            path = Path(download_model(name, local_files_only=True))
            if not all(
                (path / file).is_file() for file in ("model.bin", "config.json", "tokenizer.json")
            ):
                raise FileNotFoundError
        except (OSError, ValueError):
            progress(47, f"Πρώτη λήψη Whisper · {name} · περίπου {SIZES[name]}")
            path = Path(download_model(name))
        progress(49, f"Φόρτωση Whisper · {name}")
        return WhisperModel(
            str(path),
            device=options.device,
            compute_type="int8" if options.device == "cpu" else "float16",
            cpu_threads=threads(),
            local_files_only=True,
        )
    except Exception as error:
        raise UserError(
            "Δεν φορτώθηκε το Whisper. Έλεγξε τη σύνδεση με το Hugging Face, "
            "τη μνήμη και τον ελεύθερο χώρο. Για απλή εγκατάσταση επίλεξε CPU και small."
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
        raise UserError("Δεν βρέθηκε ακουστή φωνή. Έλεγξε το αρχείο ή δοκίμασε άλλη μίξη.")
    groups = np.split(active, np.flatnonzero(np.diff(active) > 40) + 1)
    intervals = []
    for group in groups:
        if len(group) < 2:
            continue
        a = max(0.0, group[0] / 10 - 0.55)
        b = min(len(audio) / SR, group[-1] / 10 + 0.85)
        intervals.extend((float(a), float(b)))
    return intervals or [0.0, len(audio) / SR]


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
    progress(45, "Προετοιμασία φωνής")
    peak = float(np.max(np.abs(audio)))
    if not np.isfinite(peak) or peak < 0.0001:
        if allow_empty:
            return [], options.language, None
        raise UserError("Δεν βρέθηκε αρκετό σήμα φωνής. Πρόσθεσε στίχους ή LRC και ξαναδοκίμασε.")
    audio *= 0.92 / peak
    clips = active_ranges(audio)
    model = load_model(options, progress)
    language, confidence = options.language, None
    if language == "auto":
        progress(50, "Αναγνώριση γλώσσας")
        sample = language_sample(audio[round(clips[0] * SR) : round(clips[-1] * SR)])
        _, _, scores = model.detect_language(audio=sample)
        scores = dict(scores)
        language = max(LANGUAGES, key=lambda key: scores.get(key, 0))
        confidence = float(scores.get(language, 0))
    caption = f"Συγχρονισμός λέξεων · {LANGUAGES[language]}"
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
            52 + min(1.0, seg.end / duration) * 20,
            f"{caption} · {min(100, round(seg.end / duration * 100))}%",
        )
        if TAG.fullmatch(seg.text.strip()) or not seg.words:
            continue
        if seg.no_speech_prob > 0.85 and seg.avg_logprob < -0.8:
            continue
        for token in seg.words:
            if token.word.strip() in {"♪", "♫", "♬"}:
                continue
            words.extend(split_token(token.word, token.start, token.end))
    if allow_empty and not words:
        return [], language, confidence
    return tighten_silence(tidy_recognition(words, duration), audio), language, confidence
