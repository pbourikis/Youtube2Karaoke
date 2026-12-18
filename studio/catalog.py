"""Opt-in LRCLIB search. Only song metadata is sent, never audio or lyrics."""

from __future__ import annotations

import math
import re
import statistics

import requests
import yaml
from rapidfuzz import fuzz

from .alignment import match
from .common import UserError, clean_text
from .lyrics import Word
from .reference import MAX_TEXT, key, parse, plain, stamp

SERVICE = "https://lrclib.net/api/search"
AGENT = "Kyma Karaoke/1.0 (https://github.com/pbourikis/Youtube2Karaoke)"
NOISE = re.compile(
    r"(?i)\s*[\[(]?\b(?:official(?:\s+music)?\s+(?:video|audio)|lyrics?(?:\s+video)?|"
    r"video\s+clip|official|audio|υποτιτλοι|στίχοι|letra|hd|4k)\b[\])]?\s*"
)


class _Scalars(yaml.BaseLoader):
    """Treat all YAML values as strings and reject references and recursive aliases."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise ValueError("YAML aliases are unsupported")
        return super().compose_node(parent, index)


def _word_lrc(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 400_000:
        return ""
    data = yaml.load(value, Loader=_Scalars)
    result = []
    for line in data.get("lines", []):
        text = clean_text(line.get("text", ""))
        if not text:
            continue
        a = float(line["start_ms"]) / 1000
        prefix = f"[{stamp(a)}]"
        tags = []
        last = -1.0
        for word in line.get("words", []):
            value = clean_text(word.get("text", ""))
            start = float(word["start_ms"]) / 1000
            if not value or start <= last:
                continue
            tags.append(f"<{stamp(start)}>{value}")
            last = start
        # Some catalogues split syllables into separate entries. Do not invent spaces.
        tokens = [tag.split(">", 1)[1] for tag in tags]
        if tags and [key(t) for t in tokens] == [key(t) for t in text.split()]:
            b = float(line.get("end_ms") or 0) / 1000
            suffix = f"<{stamp(b)}>" if b > last else ""
            result.append(prefix + " ".join(tags) + suffix)
        else:
            result.append(prefix + text)
    return "\n".join(result)


def _candidate(row: dict) -> dict | None:
    if row.get("instrumental") is True:
        return None
    content = ""
    if row.get("hasWordSync") and row.get("lyricsfile"):
        try:
            content = _word_lrc(row["lyricsfile"])
        except (yaml.YAMLError, ValueError, TypeError, RecursionError, KeyError, AttributeError):
            pass
    for reference in (content, row.get("syncedLyrics"), row.get("plainLyrics")):
        if not isinstance(reference, str) or len(reference) > MAX_TEXT or not reference.strip():
            continue
        try:
            cues = parse(reference)
        except (UserError, ValueError):
            continue
        quality = (
            "word"
            if any(c.precision == "word" for c in cues)
            else "line"
            if any(c.precision == "line" for c in cues)
            else "plain"
        )
        duration = float(row.get("duration") or 0)
        return {
            "id": int(row["id"]),
            "title": clean_text(row.get("trackName") or row["name"])[:180],
            "artist": clean_text(row.get("artistName") or "")[:160],
            "album": clean_text(row.get("albumName") or "")[:160],
            "duration": round(duration, 2) if 0 < duration < 86400 else 0,
            "quality": quality,
            "reference": reference,
            "text": plain(cues),
        }
    return None


def search(query: str, artist: str = "") -> list[dict]:
    q, by = clean_text(query), clean_text(artist)
    if not q or len(q) > 240 or len(by) > 160:
        raise UserError("Enter the song title to search.")
    params = {"track_name": q, "artist_name": by} if by else {"q": q}
    try:
        response = requests.get(
            SERVICE,
            params=params,
            headers={"User-Agent": AGENT},
            timeout=(6, 18),
            allow_redirects=False,
        )
        if response.status_code == 429:
            raise UserError("LRCLIB is limiting requests. Try again later or paste your lyrics.")
        response.raise_for_status()
        if len(response.content) > 8_000_000:
            raise UserError("Too many results from LRCLIB. Add the artist name.")
        rows = response.json()
        if not isinstance(rows, list):
            raise TypeError("Invalid catalogue response")
    except (requests.RequestException, ValueError, TypeError) as error:
        raise UserError(
            "Could not reach LRCLIB. Check your connection or paste your lyrics."
        ) from error
    candidates = []
    for row in rows[:20]:
        try:
            item = _candidate(row)
        except (TypeError, AttributeError, KeyError, ValueError, OverflowError, UserError):
            continue
        if item:
            candidates.append(item)
    return candidates


def _same_recording(item: dict, heard: list[Word], duration: float) -> bool:
    """Allow an edit with a different intro or outro only if many lyric times agree."""
    if len(heard) < 8 or item["quality"] == "plain":
        return False
    cues = parse(item["reference"])
    if len(cues) * len(heard) > 20_000_000:
        return False
    pairs = match(cues, heard).pairs
    if len(pairs) < max(8, min(len(cues), len(heard)) * 0.35):
        return False
    offsets = [
        (cues[i].start, heard[j].start - cues[i].start, key(cues[i].text))
        for i, j in pairs.items()
        if cues[i].start is not None
    ]
    if len(offsets) < 6:
        return False
    shift = statistics.median(delta for _, delta, _ in offsets)
    inliers = [(t, w) for t, delta, w in offsets if abs(delta - shift) <= 0.9]
    return (
        len(inliers) >= max(6, len(offsets) * 0.70)
        and len({w for _, w in inliers}) >= 4
        and inliers[-1][0] - inliers[0][0] >= max(15, duration * 0.30)
    )


def auto_search(title: str, duration: float, heard: list[Word], artist: str = "") -> dict | None:
    """Replace a transcript automatically only when the musical version is plausible."""
    query = NOISE.sub(" ", title).strip(" .-–—|")
    if len(key(query)) < 2:
        return None
    candidates = [] if artist else search(query)
    if not artist and not candidates:
        # Spotify and many YouTube titles use "Artist - Song". Reuse the same
        # collaboration handling as a local recording with separate tags.
        parts = re.split(r"\s[-–—|]\s", query, maxsplit=1)
        if len(parts) == 2 and 0 < len(parts[0]) <= 160 and len(key(parts[1])) >= 2:
            artist, query = parts
    if artist:
        # A recording can credit several performers while the lyrics catalogue
        # lists only the first artist. Always try the complete credit first.
        candidates = search(query, artist)
        lead = re.split(
            r"[/;,]|\s+(?:&|feat\.?|ft\.?|featuring)\s+", artist, maxsplit=1, flags=re.IGNORECASE
        )[0].strip()
        if not candidates and lead and lead != artist:
            candidates = search(query, lead)
        if not candidates:
            candidates = search(query)
    original = " ".join(key(w.text) for w in heard)
    best = None
    best_score = -1.0
    for item in candidates:
        if (
            artist
            and max(fuzz.ratio(key(credit), key(item["artist"])) for credit in (artist, lead)) < 75
        ):
            continue
        labels = (
            item["title"],
            item["artist"] + " " + item["title"],
            item["title"] + " " + item["artist"],
        )
        similarity = max(fuzz.ratio(key(query), key(label)) / 100 for label in labels)
        error = abs(duration - item["duration"]) if item["duration"] else float("inf")
        closeness = math.exp(-error / 7)
        content = " ".join(key(t) for t in item["text"].split())
        overlap = fuzz.ratio(original, content) / 100 if original else 0.0
        if not (
            (similarity >= 0.75 and error <= 10 and overlap >= 0.30)
            or (similarity >= 0.90 and error <= 3 and not heard and item["quality"] != "plain")
            or (overlap >= 0.67 and similarity >= 0.50)
            or (
                similarity >= 0.85
                and overlap >= 0.40
                and error <= 45
                and _same_recording(item, heard, duration)
            )
        ):
            continue
        bonus = {"plain": 0.0, "line": 0.04, "word": 0.08}[item["quality"]]
        score = 0.35 * similarity + 0.45 * overlap + 0.20 * closeness + bonus
        if score > best_score:
            best_score, best = score, item
    return best
