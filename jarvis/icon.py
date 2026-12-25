"""Іконка Jarvis: кристал, що світиться кольором стану."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

FILE = Path(__file__).with_name("jarvis.ico")
COLOR = "#35d6ff"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

_LIGHT, _DARK = "#ffffff", "#1a0b4a"
_TOP, _BOTTOM = (52, 8), (46, 92)
_LEFT, _LOW_LEFT, _RIGHT, _LOW_RIGHT = (17, 31), (22, 66), (82, 26), (80, 62)
_INNER, _LOW_INNER = (42, 36), (58, 62)
_OUTLINE = (_TOP, _RIGHT, _LOW_RIGHT, _BOTTOM, _LOW_LEFT, _LEFT)
# Грань і її відтінок: домішка білого або темного до кольору стану.
_FACETS = (
    ((_TOP, _LEFT, _INNER), _LIGHT, 0.35),
    ((_TOP, _INNER, _RIGHT), _LIGHT, 0.75),
    ((_LEFT, _LOW_LEFT, _INNER), _DARK, 0.35),
    ((_LOW_LEFT, _INNER, _LOW_INNER), _DARK, 0.12),
    ((_INNER, _RIGHT, _LOW_INNER), _LIGHT, 0.12),
    ((_RIGHT, _LOW_RIGHT, _LOW_INNER), _DARK, 0.5),
    ((_LOW_LEFT, _LOW_INNER, _BOTTOM), _DARK, 0.62),
    ((_LOW_INNER, _LOW_RIGHT, _BOTTOM), _DARK, 0.8),
)
# На менших розмірах ребра злилися б, тому їх немає, а кристал займає всю іконку.
_DETAILED_FROM = 40
_ENLARGE = 1.16


def draw(size: int, color: str = COLOR, pulse: float = 0.0) -> Image.Image:
    """pulse від 0 до 1 робить кристал яскравішим."""
    detailed = size >= _DETAILED_FROM
    side = max(size * 4, 256)
    zoom = side / 100 * (1 if detailed else _ENLARGE)

    def place(points) -> list[tuple[float, float]]:
        return [(side / 2 + (x - 50) * zoom, side / 2 + (y - 50) * zoom) for x, y in points]

    color = _mix(color, _LIGHT, 0.2 * pulse)
    image = _glow(side, place(_OUTLINE), color, 0.7 + 0.5 * pulse)
    pen = ImageDraw.Draw(image)
    for points, tone, share in _FACETS:
        pen.polygon(place(points), _mix(color, tone, share))
    if detailed:
        edge, width = _mix(color, _LIGHT, 0.6), max(1, round(zoom * 0.7))
        for points, _, _ in _FACETS:
            corners = place(points)
            for start, end in zip(corners, corners[1:] + corners[:1], strict=True):
                pen.line((start, end), edge, width)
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


def _glow(side: int, outline, color: str, strength: float) -> Image.Image:
    # Розмиття дороге, а деталей у сяйві немає, тому рахуємо його на малому зображенні.
    small = 128
    mask = Image.new("L", (small, small))
    ImageDraw.Draw(mask).polygon([(x * small / side, y * small / side) for x, y in outline], 255)
    mask = mask.filter(ImageFilter.GaussianBlur(small * 0.03))
    layer = Image.new("RGBA", (side, side), color)
    layer.putalpha(mask.point(lambda value: min(255, int(value * strength))).resize((side, side)))
    return layer


def _mix(first: str, second: str, share: float) -> str:
    pairs = zip(bytes.fromhex(first[1:]), bytes.fromhex(second[1:]), strict=True)
    return "#" + "".join(f"{round(a + (b - a) * share):02x}" for a, b in pairs)


if __name__ == "__main__":
    save()
