"""Shared validation and progress reporting. No heavy imports on startup."""

from __future__ import annotations

import os
import re
import secrets
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
LANGUAGES = {"el": "Greek", "es": "Spanish", "en": "English"}
MODELS = ("small", "large-v3-turbo", "medium", "tiny", "base", "large-v3")
# Every palette has a dark centre, two complementary light sources and a bright accent.
THEMES = {
    "violet": ("#151032", "#5533A5", "#B43586", "#FFE36B"),
    "ocean": ("#091D34", "#1852AF", "#008984", "#6FF7DB"),
    "plum": ("#2B102B", "#8F285C", "#5935A7", "#FFDC78"),
    "forest": ("#062623", "#007267", "#2255A0", "#D1FF78"),
    "night": ("#13153A", "#4439B4", "#1D70BC", "#9BF9E8"),
    "ember": ("#2A1421", "#AB412F", "#782653", "#FFE68D"),
}
Progress = Callable[[float, str], None]


class UserError(Exception):
    """An actionable error suitable for display in either user interface."""


def clean_text(value: str) -> str:
    """Normalise accents and remove line breaks and invisible directional controls."""
    if not isinstance(value, str):
        raise UserError("Enter valid UTF-8 text.")
    value = unicodedata.normalize("NFC", value)
    return " ".join("".join(c for c in value if c.isprintable() or c.isspace()).split())


def safe_stem(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*]', "_", clean_text(title))[:72].strip(". ")
    if not name or re.match(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name, re.IGNORECASE):
        name = "Kyma"
    return name


def project_folder(parent: Path, title: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    name = safe_stem(title)
    for n in range(1, 10000):
        candidate = parent / (name if n == 1 else f"{name} ({n})")
        try:
            candidate.mkdir()
        except FileExistsError:
            continue
        return candidate
    raise UserError("Choose a different title or output folder.")


def choose_theme(key: str) -> str:
    if key == "random":
        return secrets.choice(tuple(THEMES))
    if key not in THEMES:
        raise UserError("Unknown background color.")
    return key


def threads() -> int:
    return min(6, max(1, (os.cpu_count() or 2) - 1))


@dataclass(frozen=True)
class Options:
    language: str = "auto"
    model: str = "small"
    vocals: int = 0
    theme: str = "random"
    height: int = 1080
    title: str = ""
    offset: float = 0.0
    device: str = "cpu"
    denoise: bool = False
    trim: str = "off"

    def __post_init__(self):
        if self.language not in ("auto", *LANGUAGES):
            raise UserError("Choose Auto-detect, Greek, Spanish or English.")
        if self.model not in MODELS:
            raise UserError("Unknown recognition model.")
        if self.theme not in ("random", *THEMES):
            raise UserError("Unknown background.")
        if self.height not in (720, 1080):
            raise UserError("Choose 720p or 1080p.")
        if self.trim not in ("off", "silence", "smart"):
            raise UserError("Choose Off, Silence only or Smart trim.")
        if type(self.vocals) is not int or not 0 <= self.vocals <= 100:
            raise UserError("Choose a vocal level between 0 and 100%.")
        if not -60 <= self.offset <= 60:
            raise UserError("Set the offset between −60 and 60 seconds.")
        if self.device not in ("cpu", "cuda"):
            raise UserError("Choose cpu or cuda.")
        if not isinstance(self.title, str) or len(self.title) > 200:
            raise UserError("Use up to 200 characters for the title.")
