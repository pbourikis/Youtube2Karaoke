"""Compose a timed ASS overlay. FFmpeg burns it into the MP4 at 30 fps."""

from __future__ import annotations

import math
import shutil
from pathlib import Path

from .common import THEMES
from .lyrics import Word
from .stage import (
    BAR_STEP,
    BAR_X,
    BAR_Y,
    FONT_PATH,
    LYRIC_SIZE,
    WHITE,
    bar_height,
    blend,
    clock,
    draw_stage,
    font,
)


def ass_time(seconds: float) -> str:
    minutes, cs = divmod(max(0, round(seconds * 100)), 6000)
    return f"{minutes // 60}:{minutes % 60:02d}:{cs // 100:02d}.{cs % 100:02d}"


def ink(color: str) -> str:
    return "&H" + color[5:7] + color[3:5] + color[1:3] + "&"


def literal(text: str) -> str:
    # User lyrics must never be able to inject ASS override sequences.
    return text.translate(str.maketrans({"\\": "＼", "{": "｛", "}": "｝", "\n": " ", "\r": " "}))


def rect(w: int, h: int, radius: int) -> str:
    """Rounded rectangle expressed in ASS drawing coordinates."""
    r = min(radius, w // 2, h // 2)
    k = round(0.45 * r)
    return (
        f"m {r} 0 l {w - r} 0 b {w - k} 0 {w} {k} {w} {r} "
        f"l {w} {h - r} b {w} {h - k} {w - k} {h} {w - r} {h} "
        f"l {r} {h} b {k} {h} 0 {h - k} 0 {h - r} "
        f"l 0 {r} b 0 {k} {k} 0 {r} 0"
    )


HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.601

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Kyma,Kyma Display,100,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


class Overlay:
    def __init__(self, theme: str, duration: float):
        self.base, _, _, self.accent = THEMES[theme]
        self.muted = "#{:02x}{:02x}{:02x}".format(*blend(self.base, WHITE, 0.67))
        self.duration = duration
        self.events = []

    def add(self, a, b, content, layer=2):
        a, b = max(0, a), min(self.duration, b)
        if round(b * 100) <= round(a * 100):
            return
        self.events.append(f"Dialogue: {layer},{ass_time(a)},{ass_time(b)},Kyma,,0,0,0,,{content}")

    def text(self, a, b, x, y, label, size, color, extra=""):
        # libass uses the font's Windows character height, Pillow uses its em square.
        fs = size * (2269 + 660) / 2048
        self.add(
            a,
            b,
            rf"{{\an5\pos({x:.1f},{y:.1f})\fs{fs:.2f}\1c{ink(color)}{extra}}}" + literal(label),
        )

    def box(self, a, b, x, y, w, h, radius, color, extra=""):
        self.add(
            a,
            b,
            rf"{{\an7\pos({x:.1f},{y:.1f})\p1\1c{ink(color)}{extra}}}"
            + rect(round(w), round(h), radius),
            layer=1,
        )

    def timeline(self, waveform: list[float]):
        d = self.duration
        x1 = BAR_X - 3
        x2 = BAR_X + (len(waveform) - 1) * BAR_STEP + 3
        size = 27 if len(clock(d)) <= 5 else 22
        for second in range(math.ceil(d)):
            self.text(second, second + 1, 120, BAR_Y, clock(second), size, WHITE)
        # One vector path, swept by a single moving clip. No per-frame Python loop.
        shapes = []
        for i, amplitude in enumerate(waveform):
            x = BAR_X + i * BAR_STEP
            h = bar_height(amplitude)
            shapes.append(
                f"m {x - 2} {BAR_Y - h} l {x + 3} {BAR_Y - h} {x + 3} {BAR_Y + h + 1} {x - 2} {BAR_Y + h + 1}"
            )
        ms = round(1000 * d)
        self.add(
            0,
            d,
            rf"{{\an7\pos(0,0)\p1\1c{ink(self.accent)}"
            rf"\clip(0,0,{x1},1080)\t(0,{ms},\clip(0,0,{x2},1080))}}" + " ".join(shapes),
            0,
        )
        self.add(
            0,
            d,
            rf"{{\an7\move({x1 - 3},{BAR_Y - 36},{x2 - 3},{BAR_Y - 36})\p1"
            rf"\1c{ink(self.accent)}}}" + rect(6, 72, 3),
        )

    def countdown(self, show: float, start: float):
        if start - show < 1.15:
            return
        for i in range(3):
            x = 920 + i * 40 - 9
            change = show + (start - show) * (i + 1) / 3
            self.box(show, change, x, 326, 18, 18, 9, self.accent)
            self.box(change, start, x, 326, 18, 18, 9, self.muted, r"\1a&H92&")

    def instrumental(self, a: float, b: float):
        if b - a < 0.8:
            return
        # A gentle equaliser between vocal sections.
        for frame in range(math.ceil((b - a) * 8)):
            t = a + frame / 8
            for i in range(9):
                height = (
                    35
                    + 48 * math.sin(frame * 0.39 + 0.84 * i) ** 2
                    + 76 * math.exp(-((i - 4) ** 2) / 6)
                )
                self.box(
                    t,
                    min(t + 0.125, b),
                    950 + (i - 4) * 35,
                    535 - height / 2,
                    20,
                    height,
                    10,
                    self.accent,
                )

    def line(self, line: list[Word], upcoming: list[Word], show: float, hide: float):
        current_y = 483 if upcoming else 535
        size = LYRIC_SIZE
        measure = font(size)
        widths = [measure.getlength(literal(w.text)) for w in line]
        space = measure.getlength(" ") + 10
        total = sum(widths) + space * (len(line) - 1)
        scale = min(1.0, 1640 / max(1.0, total))
        x = 960 - total * scale / 2
        self.countdown(show, line[0].start)
        for i, (word, width) in enumerate(zip(line, widths)):
            mid = x + width * scale / 2
            start = word.start
            end = min(hide, word.end)
            if i + 1 < len(line) and line[i + 1].start - end < 0.10:
                end = line[i + 1].start
            self.text(show, start, mid, current_y, word.text, size * scale, WHITE)
            self.box(
                start,
                end,
                x - 13 * scale,
                current_y - 64 * scale,
                (width + 26) * scale,
                138 * scale,
                22,
                self.accent,
            )
            self.text(start, end, mid, current_y, word.text, size * scale, self.base)
            self.text(end, hide, mid, current_y, word.text, size * scale, self.accent)
            x += (width + space) * scale
        if upcoming:
            label = " ".join(w.text for w in upcoming)
            size = 64 * min(1, 1500 / max(1, font(64).getlength(literal(label))))
            self.text(show, hide, 960, 657, label, size, self.muted)

    def lyrics(self, lines: list[list[Word]]):
        last_end = 0.0
        for i, line in enumerate(lines):
            first = line[0].start
            last = line[-1].end
            upcoming = lines[i + 1] if i + 1 < len(lines) else []
            next_start = upcoming[0].start if upcoming else self.duration
            show = max(last_end, first - 3)
            if show - last_end < 0.8:
                show = last_end
            if show > last_end:
                self.instrumental(last_end, show)
            gap = max(0, next_start - last)
            hold = min(gap * 0.2, 0.65) if upcoming else min(gap, 1.5)
            hide = last + hold
            self.line(line, upcoming if gap < 4.5 else [], show, hide)
            last_end = hide
        if self.duration - last_end > 0.8:
            self.instrumental(last_end, self.duration)


def compose(
    temp: Path,
    theme: str,
    title: str,
    duration: float,
    waveform: list[float],
    lines: list[list[Word]],
) -> None:
    draw_stage(temp / "stage.png", theme, title, duration, waveform)
    overlay = Overlay(theme, duration)
    overlay.timeline(waveform)
    overlay.lyrics(lines)
    (temp / "screen.ass").write_text(HEADER + "\n".join(overlay.events) + "\n", encoding="utf-8")
    (temp / "fonts").mkdir(exist_ok=True)
    shutil.copyfile(FONT_PATH, temp / "fonts" / FONT_PATH.name)
