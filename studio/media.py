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
        raise UserError("Βάλε σύνδεσμο για ένα συγκεκριμένο βίντεο YouTube.")
    return "https://www.youtube.com/watch?v=" + video


def download(url: str, temp: Path, progress: Progress) -> tuple[Path, str]:
    import yt_dlp

    url = youtube_url(url)
    progress(2, "Σύνδεση με το YouTube")
    deno = shutil.which(
        "deno", path=os.pathsep.join((str(Path(sys.executable).parent), os.environ.get("PATH", "")))
    )
    if not deno:
        raise UserError("Λείπει το Deno. Τρέξε ξανά την εγκατάσταση του προγράμματος.")

    def report(info):
        total = info.get("total_bytes") or info.get("total_bytes_estimate")
        if total:
            p = min(1, info.get("downloaded_bytes", 0) / total)
            progress(2 + 8 * p, f"Λήψη ήχου · {round(p * 100)}%")

    def only_recordings(info, *, incomplete=False):
        if info.get("is_live") or info.get("live_status") == "is_upcoming":
            return "Χρειάζεται ολοκληρωμένο βίντεο."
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
                raise UserError("Χρειάζεται ένα ολοκληρωμένο βίντεο.")
            path = Path(client.prepare_filename(info))
    except yt_dlp.utils.YoutubeDLError as error:
        detail = str(error).splitlines()[0][:240]
        raise UserError(
            "Η λήψη από το YouTube απέτυχε. Έλεγξε τον σύνδεσμο και τη σύνδεση, "
            "ενημέρωσε το yt-dlp ή επίλεξε το τοπικό αρχείο σου.\n" + detail
        ) from error
    if not path.is_file() or path.parent.resolve() != temp.resolve():
        raise UserError("Η λήψη δεν παρήγαγε αρχείο ήχου.")
    return path, clean_text(info.get("title") or "Karaoke")[:200]


@lru_cache(maxsize=1)
def ffmpeg() -> str:
    import imageio_ffmpeg

    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except RuntimeError as error:
        raise UserError("Λείπει το FFmpeg. Εγκατάστησε το imageio-ffmpeg.") from error


def command(*args: object) -> list[str]:
    return [ffmpeg(), "-nostdin", "-v", "error", "-y", *(str(arg) for arg in args)]


def convert(*args: object) -> bytes:
    result = subprocess.run(command(*args), capture_output=True, check=False)
    if result.returncode:
        reason = result.stderr.decode("utf-8", "replace").strip()
        raise UserError("Το FFmpeg δεν μπόρεσε να επεξεργαστεί τον ήχο.\n" + reason[-500:])
    return result.stdout


def audio_input(path: Path) -> list[str]:
    # Refuse network protocols, manifests and external references in user-provided files.
    return [
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        (
            "aac,ac3,aiff,alac,amr,ape,asf,avi,caf,dts,eac3,flac,flv,matroska,webm,"
            "mov,mp4,m4a,3gp,3g2,mj2,mp3,mpeg,mpegts,ogg,opus,wav,wv"
        ),
        "-i",
        str(path.resolve()),
        "-map",
        "0:a:0",
        "-vn",
    ]


def decode(source: Path, raw: Path) -> np.memmap:
    convert(*audio_input(source), "-ac", 2, "-ar", RATE, "-f", "f32le", raw)
    if raw.stat().st_size < 8 * RATE // 4:
        raise UserError("Δεν βρέθηκε αρκετός ήχος στο αρχείο.")
    return np.memmap(raw, mode="r", dtype="<f4").reshape(-1, 2)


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
        raise UserError("Το αρχείο μουσικής είναι κενό.")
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
    progress(75, f"Δημιουργία βίντεο · {height}p")
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(args, cwd=temp, stdout=subprocess.PIPE, stderr=log)
        try:
            for line in proc.stdout:
                if line.startswith(b"out_time_us="):
                    us = line.split(b"=", 1)[1].strip()
                    if us.isdigit():
                        ratio = min(1.0, int(us) / 1e6 / duration)
                        progress(75 + 24 * ratio, f"Εξαγωγή MP4 · {ratio:.0%}")
            if proc.wait():
                log.seek(0)
                raise UserError(
                    "Η εξαγωγή απέτυχε. Το FFmpeg πρέπει να διαθέτει libass και libx264.\n"
                    + log.read().decode("utf-8", "replace")[-600:]
                )
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
    # Caller keeps temp on the same filesystem so a failed encode never replaces a good file.
    os.replace(temp / "video.mp4", target)
