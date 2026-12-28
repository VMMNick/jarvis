"""Іконка Jarvis: голосова хвиля з вузлів нейромережі, що світиться кольором стану."""

import colorsys
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

FILE = Path(__file__).with_name("jarvis.ico")
COLOR = "#35d6ff"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

_DETAILED_FROM = 40
# Усі розміри нижче - у відсотках сторони. Висоти смужок зліва направо.
_HEIGHTS, _STEP, _BAR = (14, 34, 60, 88, 60, 34, 14), 14, 7
# Біля годинника зв'язки злилися б, тому там лише п'ять широких смужок.
_SMALL_HEIGHTS, _SMALL_STEP, _SMALL_BAR = (22, 52, 84, 52, 22), 20, 11
_NODE = 2.4
# Наскільки смужки коротшають на піку пульсу.
_SHRINK = 0.3

_Point = tuple[float, float]
_Bar = tuple[_Point, _Point]


def draw(size: int, color: str = COLOR, pulse: float = 0.0) -> Image.Image:
    """pulse від 0 до 1 стискає хвилю й робить її яскравішою."""
    detailed = size >= _DETAILED_FROM
    side = max(size * 4, 256)
    if detailed:
        heights, step, width = _HEIGHTS, _STEP, _BAR
    else:
        heights, step, width = _SMALL_HEIGHTS, _SMALL_STEP, _SMALL_BAR
    bars = _bars(heights, step, width, 1 - _SHRINK * pulse)

    wave = Image.new("L", (side, side))
    pen = ImageDraw.Draw(wave)
    for top, bottom in bars:
        _line(pen, side, top, bottom, width)
    paint = _gradient(side, color, 1 + 0.15 * pulse)
    image = Image.new("RGBA", (side, side), color)
    image.putalpha(_glow(wave, 0.6 + 0.3 * pulse))
    if detailed:
        image.alpha_composite(_cut(paint, _links(side, bars)))
    image.alpha_composite(_cut(paint, wave))
    if detailed:
        pen = ImageDraw.Draw(image)
        for x, y in (point for bar in bars for point in bar):
            _dot(pen, side, x, y, _NODE, "#ffffff")
    return image.resize((size, size), Image.Resampling.LANCZOS)


def save(path: Path = FILE) -> None:
    """Файл для вікна налаштувань та інсталятора: python -m jarvis.icon"""
    pictures = [draw(size) for size in SIZES]
    pictures[-1].save(
        path,
        sizes=[(size, size) for size in SIZES],
        append_images=pictures[:-1],
        bitmap_format="png",
    )


def _bars(heights: tuple[int, ...], step: float, width: float, stretch: float) -> list[_Bar]:
    """Центри заокруглених кінців кожної смужки."""
    left = 50 - step * (len(heights) - 1) / 2
    bars = []
    for number, height in enumerate(heights):
        x, reach = left + step * number, max(0, height * stretch - width) / 2
        bars.append(((x, 50 - reach), (x, 50 + reach)))
    return bars


def _links(side: int, bars: list[_Bar]) -> Image.Image:
    mask = Image.new("L", (side, side))
    pen = ImageDraw.Draw(mask)
    for (top, bottom), (next_top, next_bottom) in pairwise(bars):
        for start, end in ((top, next_bottom), (bottom, next_top)):
            _line(pen, side, start, end, 1.1, 180)
        for start, end in ((top, next_top), (bottom, next_bottom)):
            _line(pen, side, start, end, 1.7, 180)
    return mask


def _line(pen, side: int, start: _Point, end: _Point, width: float, fill: int = 255) -> None:
    zoom = side / 100
    pen.line([value * zoom for value in (*start, *end)], fill, max(1, round(width * zoom)))
    for x, y in (start, end):
        _dot(pen, side, x, y, width / 2, fill)


def _dot(pen, side: int, x: float, y: float, radius: float, fill) -> None:
    zoom = side / 100
    box = (x - radius, y - radius, x + radius, y + radius)
    pen.ellipse([value * zoom for value in box], fill)


def _glow(mask: Image.Image, strength: float) -> Image.Image:
    # Розмиття дороге, а деталей у сяйві немає, тому рахуємо його на малому зображенні.
    small = mask.resize((128, 128)).filter(ImageFilter.GaussianBlur(4))
    return small.point(lambda value: min(255, int(value * strength))).resize(mask.size)


def _gradient(side: int, color: str, light: float) -> Image.Image:
    """Від світлішого кута до сусіднього відтінку: блакитний переходить у синій."""
    small = 32
    ramp = Image.new("L", (small, small))
    ramp.putdata([(x + y) * 255 // (2 * small - 2) for y in range(small) for x in range(small)])
    size = (side, side)
    first = Image.new("RGB", size, _tint(color, -0.25, 1.12 * light))
    last = Image.new("RGB", size, _tint(color, 0.7, 0.95 * light))
    return Image.composite(last, first, ramp.resize(size, Image.Resampling.BICUBIC))


def _tint(color: str, turn: float, light: float) -> tuple[int, int, int]:
    """turn - частка найбільшого повороту відтінку."""
    hue, lightness, saturation = colorsys.rgb_to_hls(
        *(value / 255 for value in bytes.fromhex(color[1:]))
    )
    # Синій витримує великий поворот, а інші стани мають лишатися впізнаваними.
    # Червоний повертаємо до рожевого, бо помаранчевий уже означає помилку.
    red = hue < 0.03 or hue > 0.95
    degrees = -25 if red else 78 if 0.45 < hue < 0.58 else 30
    hue = (hue + degrees * turn / 360) % 1
    red, green, blue = colorsys.hls_to_rgb(hue, min(1, lightness * light), saturation)
    return round(red * 255), round(green * 255), round(blue * 255)


def _cut(paint: Image.Image, mask: Image.Image) -> Image.Image:
    layer = paint.convert("RGBA")
    layer.putalpha(mask)
    return layer


if __name__ == "__main__":
    save()
