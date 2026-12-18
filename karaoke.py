#!/usr/bin/env python3
"""Kyma — make a karaoke MP4 from a YouTube video, Spotify track match or local file."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from studio.common import LANGUAGES, MODELS, ROOT, THEMES, Options, UserError


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Kyma • Make karaoke videos with word-by-word highlighting"
    )
    p.add_argument(
        "source", nargs="?", help="YouTube link, Spotify track link or local audio/video file"
    )
    p.add_argument(
        "--audio", help="For a Spotify track, use this local file or YouTube link as audio"
    )
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--web", action="store_true", help="Open the studio in your browser")
    modes.add_argument("--demo", action="store_true", help="Export the built-in demo")
    modes.add_argument("--project", type=Path, help="Re-export a project folder or lyrics.json")
    p.add_argument(
        "--relisten", action="store_true", help="Run recognition again on saved project vocals"
    )
    p.add_argument("--output", "-o", type=Path, default=ROOT / "Videos", help="Output folder")
    p.add_argument("--language", "--lang", choices=["auto", *LANGUAGES], default="auto")
    p.add_argument("--model", choices=MODELS, default="small", help="Whisper model")
    p.add_argument(
        "--device", choices=["cpu", "cuda"], default="cpu", help="Device for speech recognition"
    )
    p.add_argument(
        "--vocals",
        type=int,
        default=0,
        metavar="0..100",
        help="Vocal level in percent. Use 100 to keep the original mix and skip separation.",
    )
    p.add_argument("--denoise", action="store_true", help="Run two passes of vocal separation")
    trim = p.add_mutually_exclusive_group()
    trim.add_argument(
        "--trim-silence",
        dest="trim",
        action="store_const",
        const="silence",
        help="Trim silence at the beginning and end of the original audio",
    )
    trim.add_argument(
        "--smart-trim",
        dest="trim",
        action="store_const",
        const="smart",
        help="Also trim short isolated sounds outside the song",
    )
    p.add_argument("--height", type=int, choices=[720, 1080], help="MP4 height in pixels")
    p.add_argument("--theme", choices=["random", *THEMES], help="Background color")
    p.add_argument("--title", help="Title shown in the video")
    p.add_argument(
        "--offset", type=float, help="Shift lyrics by seconds. A positive value delays the lyrics."
    )
    reference = p.add_mutually_exclusive_group()
    reference.add_argument("--lyrics", type=Path, help="Lyrics as TXT, LRC or a timed JSON file")
    reference.add_argument(
        "--lyrics-url", help="Import lyrics from a public HTTPS page, TXT or LRC link"
    )
    reference.add_argument(
        "--online", action="store_true", help="Look up lyrics by song title on LRCLIB"
    )
    p.add_argument(
        "--partial",
        action="store_true",
        help="Replace just the passage supplied in the TXT or LRC file",
    )
    p.add_argument(
        "--port", type=int, default=0, help="Local port for --web. Use 0 to pick a free port."
    )
    p.add_argument("--no-browser", action="store_true", help="Leave the browser closed.")
    return p


def report(percent: float, message: str) -> None:
    print(f"[{percent:5.1f}%] {message}", flush=True)


def resolve_source(value: str, audio: str | None = None) -> tuple[str | Path, str]:
    from studio import spotify
    from studio.media import youtube_url

    title = ""
    if re.match(r"^(?:(?:https?://)?open\.spotify\.com/|spotify:)", value, re.IGNORECASE):
        track = spotify.lookup(value)
        title = spotify.label(track)
        print(f"Spotify · {title}", flush=True)
        if not audio:
            if not sys.stdin.isatty():
                raise UserError("Add --audio with a local file or YouTube link you can use.")
            print(
                "Choose a recording you have permission to use. Spotify provides song details only."
            )
            try:
                rows = spotify.suggestions(track["title"], track["artist"], track["duration"])
            except UserError as error:
                print(error, file=sys.stderr)
                rows = []
            for i, row in enumerate(rows, 1):
                length = row["duration"]
                print(
                    f"{i}. {row['title']} · {row['channel']} · {length // 60}:{length % 60:02d} · {row['url']}"
                )
            choice = input(("Number, " if rows else "") + "YouTube link or file path > ").strip()
            if choice.isdecimal() and 1 <= int(choice) <= len(rows):
                audio = rows[int(choice) - 1]["url"]
            else:
                audio = choice
        value = audio.strip().strip('"')
    elif audio is not None:
        raise UserError("Use --audio with a Spotify track link.")
    if "://" not in value:
        candidate = Path(value).expanduser()
        try:
            if candidate.is_file():
                return candidate.resolve(), title
        except OSError:
            pass
    return youtube_url(value), title


def main(argv: list[str] | None = None) -> int:
    p = parser()
    args = p.parse_args(argv)
    if (args.web or args.demo or args.project) and (args.source or args.audio):
        p.error("Choose one input at a time.")
    if args.web and (args.lyrics or args.lyrics_url or args.online):
        p.error("Add lyrics inside the studio when using --web.")
    if args.relisten and not args.project:
        p.error("Use --relisten with --project.")
    if args.audio and not args.source:
        p.error("Use --audio with a Spotify track link.")
    if args.trim and (args.web or args.demo or args.project):
        p.error("Use a trim flag with a new song. In the studio, choose Trim silence.")
    if (
        args.partial
        and not args.lyrics_url
        and (not args.lyrics or args.lyrics.suffix.lower() == ".json")
    ):
        p.error("Provide a passage with --lyrics verse.txt, --lyrics verse.lrc or --lyrics-url.")
    if args.web:
        from studio.webapp import serve

        serve(args.output, args.port, open_browser=not args.no_browser)
        return 0
    from studio.engine import PROJECT, create, revise
    from studio.lyrics import read_json
    from studio.syncjob import Reference, realign

    lyrics_file = args.lyrics
    reference = Reference(online=args.online)
    if lyrics_file and lyrics_file.suffix.lower() != ".json":
        reference = Reference.from_file(lyrics_file, partial=args.partial)
        lyrics_file = None
    if args.demo and (lyrics_file or args.lyrics_url or args.online):
        p.error("The demo accepts TXT or LRC lyrics only.")
    if args.relisten and (lyrics_file or args.partial):
        p.error("Use --relisten with --project and optional complete lyrics.")
    if args.lyrics_url is not None:
        from studio.lyric_url import import_url

        result = import_url(args.lyrics_url)
        print(f"Imported {result['lines']} lines · {result['words']} words from {result['host']}")
        reference = Reference(result["text"], partial=args.partial)

    if args.project:
        folder = args.project.expanduser()
        if folder.is_file():
            if folder.name != PROJECT:
                raise UserError("Choose the project folder or its lyrics.json file.")
            folder = folder.parent
        changes = {
            key: getattr(args, key)
            for key in ("theme", "title", "height", "offset")
            if getattr(args, key) is not None
        }
        if reference.text or reference.online or args.relisten:
            retry = (
                Options(language=args.language, model=args.model, device=args.device)
                if args.relisten
                else None
            )
            changes.update(
                realign(folder, reference, lambda p, msg: report(p * 0.72, msg), retry=retry)
            )
        elif lyrics_file:
            changes["words"] = read_json(lyrics_file)["words"]
            changes["alignment"] = {}
        result = revise(folder, changes, report)
    else:
        source = None
        title = ""
        if not args.demo:
            value = (
                (args.source or input("YouTube link, Spotify track or file path > "))
                .strip()
                .strip('"')
            )
            if not value:
                raise UserError("Enter a link or choose a file.")
            source, title = resolve_source(value, args.audio)
        opts = Options(
            language=args.language,
            model=args.model,
            vocals=args.vocals,
            theme=args.theme or "random",
            height=args.height or 1080,
            title=args.title or title,
            offset=args.offset or 0.0,
            device=args.device,
            denoise=args.denoise,
            trim=args.trim or "off",
        )
        result = create(
            source,
            args.output,
            opts,
            report,
            lyrics=lyrics_file,
            demo=args.demo,
            reference=reference,
        )
    lang = result.project["language"]
    if lang in LANGUAGES:
        print("Language ·", LANGUAGES[lang])
    stats = result.project.get("alignment", {})
    if stats.get("total"):
        print(
            f"Matched · {stats['matches']}/{stats['total']} words, "
            f"{stats.get('estimated', 0)} timings to review"
        )
    if stats.get("repeats"):
        print("Repeats matched · " + ", ".join(f"{n} of {r}" for n, r in stats["repeats"]))
    if stats.get("notice"):
        print(stats["notice"])
    if stats.get("gaps"):
        print(
            f"Possible lyric gaps · {len(stats['gaps'])}. Open Edit lyrics → Check gaps to listen."
        )
    print("Video ·", result.video)
    print("Lyrics ·", result.folder / PROJECT)
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    try:
        sys.exit(main())
    except ModuleNotFoundError as e:
        print(
            f"Missing module {e.name}. Run python -m pip install -r requirements.txt",
            file=sys.stderr,
        )
        sys.exit(1)
    except (UserError, OSError, ValueError, RuntimeError) as e:
        print(f"Error · {e}", file=sys.stderr)
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        sys.exit(130)
