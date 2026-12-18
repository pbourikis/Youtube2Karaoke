#!/usr/bin/env python3
"""Κύμα — make a karaoke MP4 from one YouTube video or local media file."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from studio.common import LANGUAGES, MODELS, ROOT, THEMES, Options, UserError


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Κύμα • Δημιουργία καραόκε με στίχους ανά λέξη")
    p.add_argument("source", nargs="?", help="URL του YouTube ή τοπικό αρχείο ήχου/βίντεο")
    modes = p.add_mutually_exclusive_group()
    modes.add_argument(
        "--web", action="store_true", help="Άνοιγμα του ελληνικού μενού στον browser"
    )
    modes.add_argument("--demo", action="store_true", help="Εξαγωγή του ενσωματωμένου δείγματος")
    modes.add_argument("--project", type=Path, help="Νέα εξαγωγή από φάκελο έργου ή lyrics.json")
    p.add_argument("--output", "-o", type=Path, default=ROOT / "Videos", help="Φάκελος εξόδου")
    p.add_argument("--language", "--lang", choices=["auto", *LANGUAGES], default="auto")
    p.add_argument("--model", choices=MODELS, default="small", help="Μοντέλο Whisper")
    p.add_argument("--device", choices=["cpu", "cuda"], default="cpu", help="Συσκευή Whisper")
    p.add_argument(
        "--vocals",
        type=int,
        default=0,
        metavar="0..100",
        help="Ποσοστό φωνής. Το 100 κρατά όλη τη μίξη και παραλείπει τον διαχωρισμό.",
    )
    p.add_argument("--denoise", action="store_true", help="Διπλός υπολογισμός του διαχωρισμού UVR")
    p.add_argument("--height", type=int, choices=[720, 1080], help="Ύψος MP4 σε pixel")
    p.add_argument("--theme", choices=["random", *THEMES], help="Χρώμα φόντου")
    p.add_argument("--title", help="Τίτλος που φαίνεται στο βίντεο")
    p.add_argument("--offset", type=float, help="Μετατόπιση σε δευτερόλεπτα. Θετική = αργότερα.")
    reference = p.add_mutually_exclusive_group()
    reference.add_argument("--lyrics", type=Path, help="Κείμενο TXT, LRC ή έτοιμο JSON με χρόνους")
    reference.add_argument(
        "--online", action="store_true", help="Αναζήτηση με τον τίτλο στο LRCLIB"
    )
    p.add_argument(
        "--partial", action="store_true", help="Αλλαγή μόνο του αποσπάσματος στο TXT ή LRC"
    )
    p.add_argument("--port", type=int, default=0, help="Τοπική θύρα για το --web. 0 για αυτόματη.")
    p.add_argument("--no-browser", action="store_true", help="Μην ανοίξεις αυτόματα browser.")
    return p


def report(percent: float, message: str) -> None:
    print(f"[{percent:5.1f}%] {message}", flush=True)


def main(argv: list[str] | None = None) -> int:
    p = parser()
    args = p.parse_args(argv)
    if (args.web or args.demo or args.project) and args.source:
        p.error("Διάλεξε ένα είδος εισόδου τη φορά.")
    if args.web and (args.lyrics or args.online):
        p.error("Πρόσθεσε στίχους μέσα από το μενού όταν επιλέγεις --web.")
    if args.partial and (not args.lyrics or args.lyrics.suffix.lower() == ".json"):
        p.error("Δώσε το απόσπασμα με --lyrics αρχείο.txt ή αρχείο.lrc.")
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
    if args.demo and (lyrics_file or args.online):
        p.error("Το δείγμα υποστηρίζει δικό σου TXT ή LRC.")

    if args.project:
        folder = args.project.expanduser()
        if folder.is_file():
            if folder.name != PROJECT:
                raise UserError("Δώσε τον φάκελο του έργου ή το αρχείο lyrics.json.")
            folder = folder.parent
        changes = {
            key: getattr(args, key)
            for key in ("theme", "title", "height", "offset")
            if getattr(args, key) is not None
        }
        if reference.text or reference.online:
            changes.update(realign(folder, reference, lambda p, msg: report(p * 0.72, msg)))
        elif lyrics_file:
            changes["words"] = read_json(lyrics_file)["words"]
            changes["alignment"] = {}
        result = revise(folder, changes, report)
    else:
        source = None
        if not args.demo:
            value = (
                (args.source or input("Σύνδεσμος YouTube ή διαδρομή αρχείου > ")).strip().strip('"')
            )
            if not value:
                raise UserError("Δεν δόθηκε σύνδεσμος ή αρχείο.")
            candidate = Path(value).expanduser()
            try:
                local = "://" not in value and candidate.is_file()
            except OSError:
                local = False
            source = candidate.resolve() if local else value
        opts = Options(
            language=args.language,
            model=args.model,
            vocals=args.vocals,
            theme=args.theme or "random",
            height=args.height or 1080,
            title=args.title or "",
            offset=args.offset or 0.0,
            device=args.device,
            denoise=args.denoise,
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
        print("Γλώσσα ·", LANGUAGES[lang])
    stats = result.project.get("alignment", {})
    if stats.get("total"):
        print(
            f"Αντιστοίχιση · {stats['matches']}/{stats['total']} λέξεις, "
            f"{stats.get('estimated', 0)} χρόνοι για έλεγχο"
        )
    if stats.get("notice"):
        print(stats["notice"])
    print("Βίντεο ·", result.video)
    print("Στίχοι ·", result.folder / PROJECT)
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    try:
        sys.exit(main())
    except ModuleNotFoundError as e:
        print(
            f"Λείπει το {e.name}. Εκτέλεσε python -m pip install -r requirements.txt",
            file=sys.stderr,
        )
        sys.exit(1)
    except (UserError, OSError, ValueError, RuntimeError) as e:
        print(f"Σφάλμα · {e}", file=sys.stderr)
        sys.exit(1)
    except (KeyboardInterrupt, EOFError):
        print("\nΗ διαδικασία σταμάτησε.")
        sys.exit(130)
