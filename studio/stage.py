"""Artwork for the video. A dark centre protects the contrast of the lyrics."""

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFont

from .common import ASSETS, THEMES

WIDTH, HEIGHT = 1920, 1080
FONT_PATH = ASSETS / "KymaDisplay.ttf"
WHITE = "#FFFEFF"
LYRIC_SIZE = 103
BARS, BAR_STEP = 151, 10
BAR_X, BAR_Y = 210, 957


@lru_cache(maxsize=32)
def font(size: int):
    return ImageFont.truetype(str(FONT_PATH), size)


def width(text: str) -> float:
    return font(LYRIC_SIZE).getlength(text)


def clock(seconds: float) -> str:
    minutes, s = divmod(int(seconds), 60)
    if minutes > 59:
        return f"{minutes // 60}:{minutes % 60:02d}:{s:02d}"
    return f"{minutes}:{s:02d}"


def blend(a: str, b: str, fraction: float) -> tuple[int, int, int]:
    return tuple(
        round(x * (1 - fraction) + y * fraction)
        for x, y in zip(ImageColor.getrgb(a), ImageColor.getrgb(b))
    )


def gradient(theme: str) -> Image.Image:
    base, first, second, _ = THEMES[theme]
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    x, y = x / WIDTH, y / HEIGHT
    # Soft coloured light in opposite corners and restrained, static dithering.
    top = 0.94 * np.exp(-((x - 0.94) ** 2 * 4.8 + (y + 0.18) ** 2 * 6.0))
    bottom = 0.87 * np.exp(-((x - 0.05) ** 2 * 5 + (y - 1.15) ** 2 * 6.5))
    side = 0.24 * np.exp(-((x + 0.55 * y + 0.04) ** 2 * 4.0))
    rgba = [np.array(ImageColor.getrgb(col), dtype="f") for col in (base, first, second)]
    bg = (
        rgba[0]
        + (top + side)[..., None] * (rgba[1] - rgba[0])
        + bottom[..., None] * (rgba[2] - rgba[0])
    )
    grain = np.random.default_rng(42).standard_normal((HEIGHT, WIDTH, 1), dtype="f") * 0.87
    image = Image.fromarray(np.clip(bg + grain, 0, 255).astype("uint8"))

    # Two families of fine sweeping curves, kept away from the words.
    layer = Image.new("RGBA", (WIDTH * 2, HEIGHT * 2))
    pen = ImageDraw.Draw(layer)
    for lower, shade in ((False, first), (True, second)):
        color = blend(shade, WHITE, 0.63)
        for line in range(32):
            a = line / 31
            points = []
            for t in range(0, 1361, 4):
                u = t / 1360
                x0 = WIDTH - t
                y0 = (
                    335
                    + a * 95
                    - 600 * u
                    + 108 * math.sin(7.7 * u - 1.4 + a * 1.65)
                    - 112 * a * math.cos(8 * u + 0.35)
                )
                if lower:
                    x0, y0 = t, HEIGHT - y0 - 20
                points.append((round(x0 * 2), round(y0 * 2)))
            pen.line(points, fill=(*color, round(13 + 36 * math.sin(math.pi * a) ** 2)), width=2)
    image.paste(
        layer.resize(image.size, Image.Resampling.LANCZOS),
        (0, 0),
        layer.getchannel("A").resize(image.size, Image.Resampling.LANCZOS),
    )
    return image


def title_text(text: str) -> str:
    label = text.strip() or "Karaoke"
    if font(36).getlength(label) < 1210:
        return label
    while label and font(36).getlength(label + "…") > 1210:
        label = label[:-1]
    return label.rstrip() + "…"


def bar_height(value: float) -> int:
    return 3 + round(value * 24)


def draw_stage(path: Path, theme: str, title: str, duration: float, waveform: list[float]) -> None:
    base, _, _, accent = THEMES[theme]
    image = gradient(theme)
    draw = ImageDraw.Draw(image)
    # A small custom sound mark alongside the actual title.
    for i, size in enumerate((16, 33, 54, 27, 38, 17)):
        x = 106 + i * 11
        draw.rounded_rectangle((x, 106 - size / 2, x + 7, 106 + size / 2), 4, fill=accent)
    draw.text((193, 104), title_text(title), fill=WHITE, font=font(36), anchor="lm")
    draw.text((1819, 106), "K A R A O K E", fill=WHITE, font=font(24), anchor="rm")
    quiet = blend(base, WHITE, 0.35)
    for i, amp in enumerate(waveform):
        x = BAR_X + i * BAR_STEP
        h = bar_height(amp)
        draw.rounded_rectangle((x - 2, BAR_Y - h, x + 2, BAR_Y + h), 2, fill=quiet)
    label = clock(duration)
    timer_size = 27 if len(label) <= 5 else 22
    draw.text((1800, BAR_Y - 1), label, font=font(timer_size), fill=WHITE, anchor="mm")
    image.save(path, compress_level=2)
