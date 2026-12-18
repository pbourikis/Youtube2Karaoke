"""YouTube acquisition, lossless intermediate audio and final MP4 encoding."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np

from .common import Progress, UserError, clean_text, threads

RATE = 44100
LOCAL_FORMATS = (
    "aac,ac3,aiff,alac,amr,ape,asf,avi,caf,dts,eac3,flac,flv,matroska,webm,"
    "mov,mp4,m4a,3gp,3g2,mj2,mp3,mpeg,mpegts,ogg,opus,wav,wv"
)
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "music.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}


def youtube_url(value: str) -> str:
    """Only allow a single YouTube video. Strip redirects, playlist and tracking data."""
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    try:
        parts = urlsplit(value)
        host = parts.hostname
        invalid = (
            parts.scheme not in ("http", "https")
            or host not in YOUTUBE_HOSTS
            or parts.port is not None
            or parts.username is not None
        )
    except ValueError:
        invalid = True
    video = ""
    if not invalid:
        route = parts.path.strip("/").split("/")
        if host in {"youtu.be", "www.youtu.be"} and len(route) == 1:
            video = route[0]
        elif route == ["watch"]:
            video = parse_qs(parts.query).get("v", [""])[0]
        elif len(route) == 2 and route[0] in {"shorts", "embed", "v", "live"}:
            video = route[1]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", video):
        raise UserError("Paste a link to a single YouTube video.")
    return "https://www.youtube.com/watch?v=" + video


def download(url: str, temp: Path, progress: Progress) -> tuple[Path, str]:
    import yt_dlp

    url = youtube_url(url)
    progress(2, "Connecting to YouTube")
    deno = shutil.which(
        "deno", path=os.pathsep.join((str(Path(sys.executable).parent), os.environ.get("PATH", "")))
    )
    if not deno:
        raise UserError(
            "Deno is missing. Restore your portable folder or update the source dependencies."
        )

    def report(info):
        total = info.get("total_bytes") or info.get("total_bytes_estimate")
        if total:
            p = min(1, info.get("downloaded_bytes", 0) / total)
            progress(2 + 8 * p, f"Downloading audio · {round(p * 100)}%")

    def only_recordings(info, *, incomplete=False):
        if info.get("is_live") or info.get("live_status") == "is_upcoming":
            return "Choose a recorded video. Live streams are unsupported."
        return None

    options = {
        "format": "bestaudio/best",
        "outtmpl": str(temp / "source.%(ext)s"),
        "noplaylist": True,
        "js_runtimes": {"deno": {"path": deno}},
        "match_filter": only_recordings,
        "progress_hooks": [report],
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "socket_timeout": 30,
        "retries": 3,
        "fixup": "never",
        "cachedir": False,
        "overwrites": False,
    }
    try:
        with yt_dlp.YoutubeDL(options) as client:
            info = client.extract_info(url, download=True)
            if not info or info.get("_type") == "playlist":
                raise UserError("Choose a single recorded video.")
            path = Path(client.prepare_filename(info))
    except yt_dlp.utils.YoutubeDLError as error:
        detail = str(error).splitlines()[0][:240]
        raise UserError(
            "Could not download from YouTube. Check the link and your connection, "
            "update yt-dlp or choose a local file.\n" + detail
        ) from error
    if not path.is_file() or path.parent.resolve() != temp.resolve():
        raise UserError("The download did not produce an audio file.")
    return path, clean_text(info.get("title") or "Karaoke")[:200]


@lru_cache(maxsize=1)
def ffmpeg() -> str:
    import imageio_ffmpeg

    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except RuntimeError as error:
        raise UserError(
            "FFmpeg is missing. Restore the portable folder or install imageio-ffmpeg."
        ) from error


def command(*args: object) -> list[str]:
    return [ffmpeg(), "-nostdin", "-v", "error", "-y", *(str(arg) for arg in args)]


def convert(*args: object) -> bytes:
    result = subprocess.run(command(*args), capture_output=True, check=False)
    if result.returncode:
        reason = result.stderr.decode("utf-8", "replace").strip()
        raise UserError("FFmpeg could not process the audio.\n" + reason[-500:])
    return result.stdout


def audio_input(path: Path) -> list[str]:
    # Refuse network protocols, manifests and external references in user-provided files.
    return [
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        LOCAL_FORMATS,
        "-i",
        str(path.resolve()),
        "-map",
        "0:a:0",
        "-vn",
    ]


def song_tags(path: Path) -> tuple[str, str] | None:
    """Read just the song title and artist for an opted-in local file lookup."""
    import av

    try:
        options = {"format_whitelist": LOCAL_FORMATS, "protocol_whitelist": "file"}
        with path.open("rb") as raw, av.open(raw, mode="r", options=options) as container:
            tags = {
                k.lower(): v
                for k, v in container.metadata.items()
                if k.lower() in ("artist", "title") and len(v) <= 200
            }
    except (av.FFmpegError, OSError, EOFError, ValueError, RuntimeError):
        return None
    title, artist = (clean_text(tags.get(k, "")) for k in ("title", "artist"))
    if not title or not artist or len(artist) > 160:
        return None
    return title, artist


def decode(source: Path, raw: Path) -> np.memmap:
    convert(*audio_input(source), "-ac", 2, "-ar", RATE, "-f", "f32le", raw)
    if raw.stat().st_size < 8 * RATE // 4:
        raise UserError("This file has too little audio.")
    return np.memmap(raw, mode="r", dtype="<f4").reshape(-1, 2)


def trim_bounds(mix: np.ndarray, *, smart: bool = False) -> tuple[int, int]:
    """Return one continuous slice of the original mix, before vocal separation.

    Check both channels independently in 20 ms frames. Keep 250 ms of breathing
    room, including a recording that starts or fades out very quietly.
    """
    frame = RATE // 50
    block = frame * 500
    if len(mix) < RATE:
        return 0, len(mix)
    levels = []
    for pos in range(0, len(mix), block):
        samples = mix[pos : pos + block]
        if len(samples) % frame:
            samples = np.pad(samples, ((0, -len(samples) % frame), (0, 0)))
        # Bound temporary allocations even for a long WAV.
        square = np.square(samples.reshape(-1, frame, 2))
        levels.append(np.sqrt(square.mean(axis=1).max(axis=1)))
    rms = np.concatenate(levels)
    if not np.isfinite(rms).all():
        raise UserError("The audio contains invalid samples.")
    reference = max(float(np.percentile(rms, 95)), float(rms.max()) * 0.12)
    threshold = min(10 ** (-52 / 20), reference * 0.012)
    active = np.flatnonzero(rms > threshold)
    if len(active) < 3:
        return 0, len(mix)
    if smart:
        # Ignore only sparse sounds on the far side of a long silent gap.
        # A late note or count-in might be intentional, so this is a separate opt-in.
        gaps = np.flatnonzero(np.diff(active) - 1 >= 125)
        first, last = 0, len(active) - 1
        for i in gaps:
            if i + 1 <= 60 and active[i + 1] - active[0] <= 750:
                first = i + 1
            if len(active) - i - 1 <= 60 and active[-1] - active[i] <= 750:
                last = min(last, i)
        if last - first >= 250:
            active = active[first : last + 1]
    start = int(active[0]) * frame
    end = (int(active[-1]) + 1) * frame
    guard, minimum = RATE // 4, round(RATE * 0.75)
    left = start - guard if start >= minimum else 0
    right = end + guard if len(mix) - end >= minimum else len(mix)
    return left, right


def raw_args(path: Path) -> list[str]:
    return ["-f", "f32le", "-ac", "2", "-ar", str(RATE), "-i", str(path.resolve())]


def save_track(raw: Path, flac: Path, gain: float = 1.0) -> None:
    convert(
        *raw_args(raw),
        "-af",
        f"volume={gain:.9f}",
        "-c:a",
        "flac",
        "-sample_fmt",
        "s32",
        "-bits_per_raw_sample",
        24,
        flac,
    )


def for_recognition(raw: Path) -> np.ndarray:
    data = convert(
        *raw_args(raw), "-ac", 1, "-ar", 16000, "-af", "highpass=f=65", "-f", "f32le", "pipe:1"
    )
    return np.frombuffer(data, dtype="<f4").copy()


def envelope(path: Path, bars: int) -> tuple[float, list[float]]:
    data = convert(*audio_input(path), "-ar", 8000, "-ac", 2, "-f", "f32le", "pipe:1")
    signal = np.frombuffer(data, dtype="<f4").reshape(-1, 2)
    if not len(signal):
        raise UserError("The music file is empty.")
    rms = np.array(
        [np.sqrt(np.mean(chunk**2)) if len(chunk) else 0 for chunk in np.array_split(signal, bars)]
    )
    norm = max(float(np.percentile(rms, 98)), 1e-6)
    return len(signal) / 8000, np.minimum(rms / norm, 1).tolist()


def encode(
    temp: Path, track: Path, target: Path, height: int, duration: float, progress: Progress
) -> None:
    # All filter filenames are constant and relative to cwd, even on Windows.
    # Decode and scale the background once, then repeat the frame before libass.
    filters = (
        f"scale={height * 16 // 9}:{height}:flags=lanczos,"
        "format=yuv420p,loop=loop=-1:size=1:start=0,setpts=N,ass=screen.ass:fontsdir=fonts:shaping=complex"
    )
    args = command(
        "-progress",
        "pipe:1",
        "-nostats",
        "-framerate",
        30,
        "-i",
        "stage.png",
        "-i",
        track.resolve(),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-t",
        f"{duration:.6f}",
        "-vf",
        filters,
        "-c:v",
        "libx264",
        "-threads",
        threads(),
        "-crf",
        17,
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "320k",
        "-ac",
        2,
        "-movflags",
        "+faststart",
        "-map_metadata",
        "-1",
        "video.mp4",
    )
    progress(75, f"Rendering video · {height}p")
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(args, cwd=temp, stdout=subprocess.PIPE, stderr=log)
        try:
            for line in proc.stdout:
                if line.startswith(b"out_time_us="):
                    us = line.split(b"=", 1)[1].strip()
                    if us.isdigit():
                        ratio = min(1.0, int(us) / 1e6 / duration)
                        progress(75 + 24 * ratio, f"Exporting MP4 · {ratio:.0%}")
            if proc.wait():
                log.seek(0)
                raise UserError(
                    "Export failed. FFmpeg needs libass and libx264.\n"
                    + log.read().decode("utf-8", "replace")[-600:]
                )
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
    # Caller keeps temp on the same filesystem so a failed encode never replaces a good file.
    os.replace(temp / "video.mp4", target)
