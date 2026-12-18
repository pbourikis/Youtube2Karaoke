"""Orchestrate one new song or a revision of an existing local project."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import media
from .common import (
    ASSETS,
    LANGUAGES,
    Options,
    Progress,
    UserError,
    choose_theme,
    clean_text,
    project_folder,
)
from .lyrics import Word, lrc, phrases, read_json, read_words, shifted
from .stage import BARS, width
from .syncjob import SPEECH, Reference, review_gaps, synchronize
from .visual import compose

PROJECT = "lyrics.json"
TRACK = "music.flac"
VIDEO = "karaoke.mp4"
LRC = "lyrics.lrc"
GUIDE = "guide.m4a"


@dataclass(frozen=True)
class Result:
    folder: Path
    project: dict

    @property
    def video(self) -> Path:
        return self.folder / VIDEO


def render(
    folder: Path,
    track: Path,
    words: list[Word],
    title: str,
    language: str,
    confidence: float | None,
    opts: Options,
    progress: Progress,
    *,
    heard: list[dict] | None = None,
    alignment: dict | None = None,
    trim: dict | None = None,
) -> Result:
    progress(73, "Laying out the lyrics")
    duration, waveform = media.envelope(track, BARS)
    theme = choose_theme(opts.theme)
    timed = shifted(words, opts.offset, duration)
    lines = phrases(timed, width)
    data = {
        "version": 2,
        "model": opts.model,
        "alignment": alignment or {},
        "heard": heard or [],
        "title": title,
        "language": language,
        "confidence": confidence,
        "duration": round(duration, 5),
        "theme": theme,
        "height": opts.height,
        "vocals": opts.vocals,
        "offset": opts.offset,
        "trim": trim or {},
        "words": [asdict(w) for w in words],
    }
    # Keep the new files separate until all generation has succeeded. If a browser
    # or video player holds an old MP4 open, its lyric file is left intact.
    with tempfile.TemporaryDirectory(dir=folder, prefix=".render-") as name:
        temp = Path(name)
        (temp / PROJECT).write_text(
            json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        (temp / LRC).write_text(lrc(lines), encoding="utf-8")
        compose(temp, theme, title, duration, waveform, lines)
        media.encode(temp, track, folder / VIDEO, opts.height, duration, progress)
        for path in (PROJECT, LRC):
            os.replace(temp / path, folder / path)
    progress(100, "Your video is ready")
    return Result(folder, data)


def create(
    source: str | Path | None,
    parent: Path,
    opts: Options,
    progress: Progress,
    *,
    lyrics: Path | None = None,
    demo: bool = False,
    local_title: str = "",
    reference: Reference | None = None,
) -> Result:
    """The web interface passes remote URLs as str, trusted local uploads as Path."""
    parent = parent.expanduser().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".kyma-") as temp_name:
        temp = Path(temp_name)
        reference = reference or Reference()
        if demo:
            source, lyrics = ASSETS / "demo.flac", ASSETS / "demo.json"
            local_title = "Waves of Light"
        if isinstance(source, Path):
            if not source.is_file():
                raise UserError("Could not find the local file.")
            media_file = source
            original_title = local_title or source.stem
        elif isinstance(source, str):
            media_file, original_title = media.download(source, temp, progress)
        else:
            raise UserError("Enter a YouTube link or choose a local file.")
        title = clean_text(opts.title) or clean_text(original_title)[:200] or "Karaoke"
        progress(10, "Reading stereo audio")
        track = temp / TRACK
        trim = {}
        if demo:
            shutil.copyfile(media_file, track)
            duration, _ = media.envelope(track, BARS)
        else:
            raw = temp / "input.f32"
            mix = media.decode(media_file, raw)
            try:
                if opts.trim != "off":
                    progress(10.3, "Checking the start and end for silence")
                    left, right = media.trim_bounds(mix, smart=opts.trim == "smart")
                    trim = {
                        "mode": opts.trim,
                        "leading": left / media.RATE,
                        "trailing": (len(mix) - right) / media.RATE,
                    }
                    if left or right < len(mix):
                        mix = mix[left:right]
                        raw = temp / "trimmed.f32"
                        mix.tofile(raw)
                    progress(
                        10.7,
                        f"Trimmed {trim['leading']:.2f}s at the start and {trim['trailing']:.2f}s at the end",
                    )
                duration = len(mix) / media.RATE
                music, voice = temp / "backing.f32", temp / "vocal.f32"
                if opts.vocals == 100:
                    music = voice = raw
                    peak = float(np.max(np.abs(mix)))
                    if not np.isfinite(peak):
                        raise UserError("The audio contains invalid samples.")
                    gain = min(1.0, 0.99 / max(peak, 1e-8))
                else:
                    from .separate import separate

                    gain = separate(mix, music, voice, opts.vocals, progress, opts.denoise)
            finally:
                # Close the mapping before Windows tries to remove the source file.
                mix._mmap.close()
            media.save_track(music, track, gain)
        staging = temp / "project"
        staging.mkdir()
        speech = None
        if lyrics is not None:
            data = read_json(lyrics)
            original = duration + trim.get("leading", 0) + trim.get("trailing", 0)
            heard = read_words(data["words"], original)
            if trim:
                heard = shifted(heard, -trim["leading"], duration)
            language = data.get("language", opts.language)
            if language not in (*LANGUAGES, "auto", "multi"):
                language = opts.language
            confidence = None
        else:
            from .recognize import transcribe

            speech = media.for_recognition(voice)

            def transcription_progress(percent, msg):
                progress(percent if percent <= 52 else 52 + 0.65 * (percent - 52), msg)

            heard, language, confidence = transcribe(
                speech,
                duration,
                opts,
                transcription_progress,
                allow_empty=bool(reference.text or reference.online),
            )
            # Preserve the exact mono signal that the model heard for later corrections.
            speech_file = temp / "speech.f32"
            speech.astype("<f4", copy=False).tofile(speech_file)
            media.convert(
                "-f",
                "f32le",
                "-ac",
                1,
                "-ar",
                16000,
                "-i",
                speech_file,
                "-c:a",
                "flac",
                "-sample_fmt",
                "s16",
                staging / SPEECH,
            )
        tags = None
        if reference.online and not opts.title.strip() and isinstance(source, Path) and not demo:
            tags = media.song_tags(media_file)
        words, stats = synchronize(
            reference,
            title,
            duration,
            heard,
            speech,
            language,
            opts,
            lambda ratio, msg: progress(65 + ratio * 7, msg),
            trimmed_start=trim.get("leading", 0),
            song_tags=tags,
        )
        review_gaps(words, speech, opts, stats)
        os.replace(track, staging / TRACK)
        if not demo and opts.vocals < 100:
            # Compact original mix so corrections can be auditioned against the singer.
            media.convert(
                *media.raw_args(raw),
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                staging / GUIDE,
            )
        result = render(
            staging,
            staging / TRACK,
            words,
            title,
            language,
            confidence,
            opts,
            progress,
            heard=[asdict(w) for w in heard],
            alignment=stats,
            trim=trim,
        )
        folder = project_folder(parent, title)
        try:
            for file in staging.iterdir():
                os.replace(file, folder / file.name)
        except OSError:
            # Only the directory made by this call can be rolled back.
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return Result(folder, result.project)


def revise(folder: Path, changes: dict, progress: Progress) -> Result:
    folder = folder.resolve()
    data = read_json(folder / PROJECT)
    track = folder / TRACK
    if not track.is_file():
        raise UserError("Keep music.flac in the same folder as lyrics.json.")
    duration, _ = media.envelope(track, BARS)
    words = read_words(changes.get("words", data["words"]), duration)
    if changes.get("recognition"):
        updated = changes["recognition"]
        Options(language=updated["language"], model=updated["model"])
        confidence = updated.get("confidence")
        if confidence is not None and not 0 <= float(confidence) <= 1:
            raise UserError("Invalid language confidence.")
        heard = read_words(updated["heard"], duration) if updated["heard"] else []
        data.update(
            model=updated["model"],
            language=updated["language"],
            confidence=confidence,
            heard=[asdict(w) for w in heard],
        )
    title = clean_text(changes.get("title", data.get("title", folder.name))) or "Karaoke"
    opts = Options(
        title=title,
        vocals=int(data.get("vocals", 0)),
        model=data.get("model", "small"),
        height=int(changes.get("height", data.get("height", 1080))),
        theme=changes.get("theme", data.get("theme", "random")),
        offset=float(changes.get("offset", data.get("offset", 0))),
    )
    return render(
        folder,
        track,
        words,
        title,
        data.get("language", "auto"),
        data.get("confidence"),
        opts,
        progress,
        heard=data.get("heard"),
        alignment=changes.get("alignment", data.get("alignment")),
        trim=data.get("trim"),
    )
