"""Extract plain, editable lyric lines from static HTML. Never execute page content."""

from __future__ import annotations

import json
import re
from collections import Counter
from html.parser import HTMLParser

from .common import UserError, clean_text
from .reference import LINE, MAX_TEXT, REPEAT, key, parse

NO_LYRICS = (
    "No clear lyrics found. This page may need JavaScript or sign-in. "
    "Try another public lyrics page or paste the text."
)
VOID = frozenset(
    [
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    ]
)
BREAK = frozenset(
    [
        "article",
        "section",
        "aside",
        "div",
        "p",
        "pre",
        "br",
        "hr",
        "li",
        "tr",
        "blockquote",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
    ]
)
IGNORE = frozenset(
    [
        "script",
        "style",
        "iframe",
        "noscript",
        "template",
        "svg",
        "canvas",
        "audio",
        "video",
        "object",
        "nav",
        "form",
        "button",
        "footer",
        "aside",
        "dialog",
        "select",
        "textarea",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
    ]
)
CLUTTER = re.compile(
    r"(?:^|[\s_-])(?:ads?|adverts?|advertisement|banner|breadcrumbs?|cookie|comments?|"
    r"credits?|footer|menu|navigation|related|recommendations?|share|sidebar|social|"
    r"sponsor|translations?|widgets?|toolbar|annotations?|hidden)(?:$|[\s_-])",
    re.IGNORECASE,
)
LYRIC_CLASS = re.compile(
    r"^(?:lyrics?|lyrics?[-_](?:container|body|text|content|block|lines|verse)|"
    r"song[-_]?lyrics?(?:div)?|lyrics?box|cnt-letra|letra|letra-original|"
    r"lyrics__content__.*|lyrics__container.*|lyricsroot__container.*)$",
    re.IGNORECASE,
)
ROLE = (
    r"(?:(?:pre|post)[ -]?)?(?:verse|chorus|bridge|hook|refrain|intro|outro|interlude|"
    r"estribillo|verso|estrofa|coro|puente|κουπλέ|ρεφρέν|στροφή|εισαγωγή)"
)
LABEL = re.compile(
    rf"^(?:(?P<name>[^()[\]:]{{1,55}})\s+(?=[(\[]))?[\[(]?{ROLE}\s*\d*(?:\s*[:\-]\s*[^()\[\]]+)?[\])]?:?$",
    re.IGNORECASE,
)
NOISE_LINE = re.compile(
    r"^(?:advertisement|ads? by .+|anuncio|embed|copy link|share lyrics|read more|"
    r"you might also like|report a problem|translate lyrics|lyrics provided by .+)$",
    re.IGNORECASE,
)


def _structured_lyrics(raw: str) -> str:
    """Only consider the lyrics field of a schema.org musical work."""
    if len(raw) > 500_000 or '"lyrics"' not in raw:
        return ""
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        return ""
    nodes = doc if isinstance(doc, list) else [doc]
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if isinstance(node.get("@graph"), list):
            nodes.extend(node["@graph"])
        if node.get("@type") not in ("MusicRecording", "MusicComposition", "Song"):
            continue
        lyrics = node.get("lyrics")
        if isinstance(lyrics, dict):
            lyrics = lyrics.get("text")
        if isinstance(lyrics, str):
            return re.sub(r"(?i)<br\s*/?>", "\n", lyrics)
    return ""


def _kind(tag: str, attrs: dict) -> str:
    labels = (attrs.get("id", "") + " " + attrs.get("class", "")).strip()
    if tag == "script" and attrs.get("type", "").lower() == "application/ld+json":
        return "structured"
    if (
        tag in IGNORE
        or "hidden" in attrs
        or attrs.get("aria-hidden", "").lower() == "true"
        or attrs.get("role") in ("navigation", "advertisement", "contentinfo")
        or re.search(
            r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", attrs.get("style", ""), re.IGNORECASE
        )
        or CLUTTER.search(labels)
    ):
        return "skip"
    if tag in ("h1", "title"):
        return "heading"
    if re.search(r"(?:^|\s)lyrics?[-_]+line(?:$|\s)", labels, re.IGNORECASE):
        return "line"
    if (
        "data-lyrics-container" in attrs
        or "lyrics" in attrs.get("itemprop", "").split()
        or any(LYRIC_CLASS.fullmatch(c) for c in labels.split())
    ):
        return "lyrics"
    if tag == "pre":
        return "pre"
    if tag in ("article", "main") or attrs.get("role") == "main":
        return "article"
    if tag == "div":
        return "block"
    return ""


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.stack: list[tuple[str, int, str]] = []
        self.regions: dict[str, list[tuple[int, int]]] = {
            k: [] for k in ("lyrics", "pre", "article", "block")
        }
        self.markers: list[int] = []
        self.headings: list[str] = []
        self.structured = ""
        self.pre = 0
        self.count = 0

    def handle_starttag(self, tag, attrs):
        self.count += 1
        if len(self.stack) > 150 or self.count > 60000:
            raise UserError(NO_LYRICS)
        attrs = {k: v or "" for k, v in attrs}
        kind = "skip" if self.stack and self.stack[-1][2] == "skip" else _kind(tag, attrs)
        if kind != "skip":
            if tag in BREAK or kind == "line":
                self.parts.append("\n")
            if attrs.get("id") == "konten":
                self.markers.append(len(self.parts))
        if tag not in VOID:
            self.stack.append((tag, len(self.parts), kind))
            self.pre += tag == "pre"

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        for i in reversed(range(len(self.stack))):
            if self.stack[i][0] == tag:
                while len(self.stack) > i:
                    self._finish()
                return

    def _finish(self):
        tag, start, kind = self.stack.pop()
        self.pre -= tag == "pre"
        if kind == "heading":
            if len(self.headings) < 6:
                self.headings.append(clean_text("".join(self.parts[start:]))[:500])
            self.parts[start:] = ["\n"]
        elif kind in self.regions and len(self.parts) > start:
            self.regions[kind].append((start, len(self.parts)))
        if (tag in BREAK or kind == "line") and kind != "skip":
            self.parts.append("\n")

    def handle_data(self, data):
        kind = self.stack[-1][2] if self.stack else ""
        if kind == "structured":
            if not self.structured:
                self.structured = _structured_lyrics(data)
        elif kind != "skip":
            self.parts.append(data if self.pre else re.sub(r"\s+", " ", data))

    def candidates(self):
        while self.stack:
            self._finish()
        # Some lyrics sites place identical empty dividers immediately before
        # and after the verses. Other material in the article is navigation.
        if len(self.markers) == 2:
            yield "".join(self.parts[self.markers[0] : self.markers[1]]), True
        if self.regions["lyrics"]:
            # Adjacent containers often split one song. Nested containers must
            # not duplicate their parent. Repeated choruses are intentional.
            chunks = []
            previous = -1
            for start, end in sorted(self.regions["lyrics"], key=lambda r: (r[0], -r[1])):
                if start >= previous:
                    chunks.append("".join(self.parts[start:end]))
                    previous = end
            yield "\n".join(chunks), True
        if self.structured:
            yield self.structured, True
        for kind in ("pre", "article", "block"):
            # Limit work on large pages with many overlapping layout wrappers.
            regions = sorted(self.regions[kind], key=lambda r: r[1] - r[0], reverse=True)
            for start, end in regions[:8]:
                yield "".join(self.parts[start:end]), kind == "pre"
        if re.search(r"lyrics|letra|στίχοι|στιχοι", " ".join(self.headings), re.IGNORECASE):
            yield "".join(self.parts), False


def _clean(raw: str, headings: str) -> list[str]:
    lines = [clean_text(line) for line in raw.splitlines() if line.strip()]
    counts = Counter(t.casefold() for t in lines)
    labels = set()
    for line in lines:
        role = LABEL.fullmatch(line)
        if role and role["name"]:
            labels.add(role["name"].strip().casefold())
        # A short repeated line beside a collaboration marker in the title is
        # a vocalist label. Never deduplicate ordinary lines or repeated refrains.
        name = line.casefold()
        if len(name) <= 50 and len(name.split()) <= 4 and counts[name] >= 2:
            escaped = re.escape(name)
            join = r"\s+(?:x|&|ft\.?|feat\.?|featuring)\s+"
            if re.search(rf"(?<!\w){escaped}{join}|{join}{escaped}(?!\w)", headings):
                labels.add(name)
    return [
        line
        for line in lines
        if key(line)
        and line.casefold() not in labels
        and not LABEL.fullmatch(line)
        and not NOISE_LINE.fullmatch(line)
        and not (
            line.startswith("[")
            and line.endswith("]")
            and not LINE.match(line)
            and not REPEAT.fullmatch(line)
        )
    ]


def extract(document: str) -> str:
    page = _Page()
    try:
        page.feed(document)
        page.close()
    except (ValueError, AssertionError) as error:
        raise UserError(NO_LYRICS) from error
    best = []
    for raw, marked in page.candidates():
        if not raw or len(raw) > MAX_TEXT * 2:
            continue
        lines = _clean(raw, " ".join(page.headings).casefold())
        if len(lines) < (2 if marked else 4):
            continue
        # Reject prose, cookie prompts and app shells that contain a few short labels.
        short = [line for line in lines if len(line.split()) <= 22 and len(line) <= 160]
        if len(short) < len(lines) * 0.85 or sum(len(line.split()) for line in lines) < (
            3 if marked else 10
        ):
            continue
        if marked:
            return "\n".join(lines)
        if len(lines) > len(best):
            best = lines
    if best:
        return "\n".join(best)
    raise UserError(NO_LYRICS)


def prepare(text: str, host: str) -> dict:
    """Keep line and word timestamps in direct LRC links, for the existing synchronizer."""
    if len(text) > MAX_TEXT:
        raise UserError("These lyrics are too long for one song.")
    lines = [clean_text(t) for t in text.splitlines() if t.strip()]
    text = "\n".join(lines)
    if len(lines) < 2 or len(text) > MAX_TEXT:
        raise UserError(NO_LYRICS)
    cues = parse(text)
    result = {"host": host, "text": text, "lines": len(lines), "words": len(cues)}
    if any(c.repeat > 1 for c in cues):
        result["repeat_marks"] = True
    return result
