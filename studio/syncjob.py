"""Reference selection and repeatable alignment for new and existing songs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import media
from .alignment import sync
from .catalog import auto_search
from .common import LANGUAGES, Options, Progress, UserError
from .forced import refine
from .lyrics import Word, read_json, read_words
from .reference import MAX_TEXT, parse

SPEECH = "voice.flac"


@dataclass(frozen=True)
class Reference:
    text: str = ""
    partial: bool = False
    online: bool = False
    catalog_id: int | None = None

    def __post_init__(self):
        if not isinstance(self.text, str) or len(self.text) > MAX_TEXT:
            raise UserError("Έλεγξε το κείμενο των στίχων.")
        if type(self.online) is not bool or type(self.partial) is not bool:
            raise UserError("Άγνωστη επιλογή στίχων.")
        if self.catalog_id is not None and type(self.catalog_id) is not int:
            raise UserError("Μη έγκυρο αποτέλεσμα αναζήτησης.")
        if self.text:
            parse(self.text)
        if self.partial and not self.text:
            raise UserError("Πρόσθεσε το απόσπασμα που θέλεις να διορθώσεις.")
        if self.text and self.online:
            raise UserError("Διάλεξε κείμενο ή αυτόματη αναζήτηση.")

    @classmethod
    def from_file(cls, path: Path, partial=False):
        try:
            return cls(path.read_text(encoding="utf-8-sig"), partial=partial)
        except (UnicodeError, OSError) as exc:
            raise UserError("Δώσε αρχείο στίχων TXT ή LRC σε κωδικοποίηση UTF-8.") from exc


def synchronize(
    reference: Reference,
    title: str,
    duration: float,
    heard: list[Word],
    audio: np.ndarray | None,
    language: str,
    opts: Options,
    progress: Progress,
) -> tuple[list[Word], dict]:
    """Progress here is a fraction from zero to one relative to the alignment stage."""
    stats = {}
    text, catalog_id = reference.text, reference.catalog_id
    if reference.online:
        progress(0.01, "Αναζήτηση στίχων στο LRCLIB")
        try:
            found = auto_search(title, duration, heard)
        except UserError as error:
            if not heard:
                raise
            return heard, {"notice": f"{error} Διατηρήθηκε η αυτόματη μεταγραφή."}
        if found:
            text, catalog_id = found["reference"], found["id"]
        else:
            stats["notice"] = (
                "Δεν βρέθηκε αρκετά κοντινή έκδοση στο LRCLIB. "
                "Δοκίμασε αναζήτηση με καλλιτέχνη ή επικόλληση."
            )
    if not text:
        if not heard:
            raise UserError(
                "Δεν βρέθηκαν στίχοι. Πάτησε «Προσθήκη στίχων» για κείμενο ή αναζήτηση."
            )
        return heard, stats

    progress(0.08, "Αντιστοίχιση στίχων με τις λέξεις που ακούστηκαν")
    warning = ""

    def check_audio(cues, initial):
        nonlocal warning
        if audio is None or language not in LANGUAGES:
            return {}
        try:
            return refine(
                audio, language, opts, cues, initial, lambda p, msg: progress(0.08 + 0.9 * p, msg)
            )
        except (RuntimeError, ValueError, OSError) as exc:
            # Missing attention weights in a particular model should not invalidate
            # matches that already have reliable acoustic or LRC timestamps.
            warning = "Δεν ολοκληρώθηκε ο έλεγχος με τη φωνή. Έλεγξε τους εκτιμώμενους χρόνους."
            print("Whisper alignment:", exc)
            return {}

    adjusted, stats = sync(
        text, heard, duration, audio=audio, partial=reference.partial, refine=check_audio
    )
    if catalog_id is not None:
        stats["lrclib_id"] = catalog_id
    if warning:
        stats["notice"] = warning
    elif stats["matches"] < stats["total"] * 0.22 and not stats.get("timed"):
        stats["notice"] = (
            "Λίγες λέξεις ταιριάζουν με την αναγνώριση. "
            "Έλεγξε ότι είναι η σωστή εκτέλεση και άκουσε τους χρόνους."
        )
    progress(1, f"Αντιστοιχίστηκαν {stats['matches']} από {stats['total']} λέξεις")
    return adjusted, stats


def realign(
    folder: Path, reference: Reference, progress: Progress, current: list[dict] | None = None
) -> dict:
    """Preview a new alignment. Nothing is saved until the user chooses export."""
    data = read_json(folder / "lyrics.json")
    duration = float(data["duration"])
    if reference.partial:
        base = current if current is not None else data["words"]
    else:
        base = data.get("heard") or data["words"]
    heard = read_words(base, duration)
    speech = folder / SPEECH
    audio = None
    if speech.is_file() and not speech.is_symlink():
        pcm = media.convert(
            *media.audio_input(speech), "-ac", 1, "-ar", 16000, "-f", "f32le", "pipe:1"
        )
        audio = np.frombuffer(pcm, dtype="<f4")
    opts = Options(model=data.get("model", "small"))
    words, stats = synchronize(
        reference,
        data["title"],
        duration,
        heard,
        audio,
        data["language"],
        opts,
        lambda ratio, msg: progress(1 + 98 * ratio, msg),
    )
    return {"words": [asdict(word) for word in words], "alignment": stats}
