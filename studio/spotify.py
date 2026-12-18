"""Public Spotify track metadata and user-selected YouTube recordings.

Only request the canonical public track page or the public oEmbed endpoint.
The audio source always remains a separate YouTube video or local file.
"""

from __future__ import annotations

import math
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

import requests
from rapidfuzz import fuzz

from .common import UserError, clean_text
from .media import youtube_url
from .reference import key

BASE = "https://open.spotify.com"
ID = r"[a-zA-Z0-9]{22}"
BAD_LINK = "Use Copy Song Link in Spotify. Choose a single track, not an album or playlist."
MAX_PAGE = 1024 * 1024


def spotify_url(value: str) -> str:
    """Discard tracking parameters and never follow a URL supplied by the user."""
    value = value.strip()
    uri = re.fullmatch(rf"spotify:track:({ID})", value)
    if uri:
        return f"{BASE}/track/{uri[1]}"
    if "://" not in value:
        value = "https://" + value
    try:
        parts = urlsplit(value)
    except ValueError as error:
        raise UserError(BAD_LINK) from error
    match = re.fullmatch(rf"/(?:intl-[a-zA-Z-]+/)?(?:embed/)?track/({ID})/?", parts.path)
    if (
        parts.scheme not in ("https", "http")
        or parts.netloc.lower() != "open.spotify.com"
        or not match
    ):
        raise UserError(BAD_LINK)
    return f"{BASE}/track/{match[1]}"


class _TrackHead(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = {}
        self.artists = []

    def handle_starttag(self, tag, attrs):
        if tag != "meta":
            return
        attrs = dict(attrs)
        name = attrs.get("property") or attrs.get("name")
        value = clean_text(attrs.get("content") or "")
        if name == "music:musician_description" and value and value not in self.artists:
            self.artists.append(value)
        elif name in ("og:title", "og:description", "music:duration"):
            self.tags[name] = value

    def track(self):
        title = self.tags.get("og:title", "")
        artist = ", ".join(self.artists)
        description = self.tags.get("og:description", "")
        if not artist and " · " in description:
            artist = description.split(" · ", 1)[0]
        if not title or title.casefold() in {"spotify", "spotify – web player"}:
            return None
        return _track(title, artist, self.tags.get("music:duration"))


def _seconds(value):
    try:
        n = float(value)
        return round(n) if 0 < n < 86400 else 0
    except (ValueError, TypeError, OverflowError):
        return 0


def _track(title, artist, duration):
    return {
        "title": clean_text(title)[:180],
        "artist": clean_text(artist)[:160],
        "duration": _seconds(duration),
    }


def lookup(value: str) -> dict:
    url = spotify_url(value)
    headers = {
        "Accept-Language": "en",
        "User-Agent": "Kyma Karaoke (https://github.com/pbourikis/Youtube2Karaoke)",
    }
    try:
        with requests.get(
            url, headers=headers, allow_redirects=False, stream=True, timeout=(6, 12)
        ) as page:
            if page.status_code == 200:
                data = bytearray()
                for part in page.iter_content(16384):
                    data.extend(part)
                    if b"</head>" in data or len(data) >= MAX_PAGE:
                        break
                parser = _TrackHead()
                parser.feed(data.split(b"</head>", 1)[0].decode("utf-8", "replace"))
                track = parser.track()
                if track:
                    return {**track, "url": url}
    except (requests.RequestException, ValueError):
        pass
    # Spotify's lightweight fallback may only have a title. Do not invent an artist.
    try:
        response = requests.get(
            f"{BASE}/oembed",
            params={"url": url},
            headers=headers,
            allow_redirects=False,
            timeout=(6, 12),
        )
        if response.status_code == 200 and len(response.content) < 64000:
            data = response.json()
            if (
                isinstance(data, dict)
                and isinstance(data.get("title"), str)
                and data["title"].strip()
            ):
                return {**_track(data["title"], "", None), "url": url}
    except (requests.RequestException, ValueError):
        pass
    raise UserError(
        "Could not read this Spotify track. Check the link or use YouTube or File directly."
    )


def label(track: dict) -> str:
    return " - ".join(filter(None, (track["artist"], track["title"])))[:200]


def _rank(track, item):
    """Sort suggestions, never select or download one without a choice."""
    title = key(item["title"])
    text = title + key(item["channel"])
    name, artist = key(track["title"]), key(track["artist"])
    score = 0.6 * fuzz.partial_ratio(name, title)
    score += 0.2 * (fuzz.partial_ratio(artist, text) if artist else 100)
    if track["duration"] and item["duration"]:
        score += 20 * math.exp(-abs(track["duration"] - item["duration"]) / 12)
    for variant in ("karaoke", "instrumental", "cover", "remix", "spedup", "slowed", "live"):
        if variant in title and variant not in name:
            score -= 15
    return score


def suggestions(title: str, artist: str = "", duration=0) -> list[dict]:
    """Search flat YouTube metadata only. URLs are built solely from valid IDs."""
    import yt_dlp

    track = _track(title, artist, duration)
    if not track["title"]:
        raise UserError("Enter a track title.")
    query = " ".join(filter(None, (track["artist"], track["title"], "audio")))
    options = {
        "extract_flat": True,
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "cachedir": False,
        "socket_timeout": 12,
        "retries": 1,
        "extractor_retries": 1,
        "playlistend": 6,
    }
    try:
        with yt_dlp.YoutubeDL(options) as client:
            response = client.extract_info("ytsearch6:" + query, download=False)
            entries = list((response or {}).get("entries") or [])
    except (yt_dlp.utils.YoutubeDLError, OSError) as exc:
        raise UserError(
            "YouTube search is unavailable. Paste a video link or use a file instead."
        ) from exc
    items = {}
    for entry in entries[:6]:
        if (
            not isinstance(entry, dict)
            or entry.get("is_live")
            or entry.get("live_status") in {"is_live", "is_upcoming"}
        ):
            continue
        video_id = entry.get("id")
        if not isinstance(video_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{11}", video_id):
            continue
        if not entry.get("title") or entry.get("_type") == "playlist":
            continue
        items[video_id] = {
            "url": youtube_url("https://youtu.be/" + video_id),
            "title": clean_text(entry["title"])[:200],
            "channel": clean_text(entry.get("channel") or entry.get("uploader") or "")[:160],
            "duration": _seconds(entry.get("duration")),
        }
    return sorted(items.values(), key=lambda item: _rank(track, item), reverse=True)
