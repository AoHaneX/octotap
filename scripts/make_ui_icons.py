"""Draw the small control images used by the stylesheet (check boxes, radio buttons, drop-down and spin arrows).

Run once after changing the palette: python scripts/make_ui_icons.py. The PNGs are committed.
"""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "src" / "octotap" / "assets" / "icons" / "ui"
SCALE = 8
CYAN, ABYSS, LINE, ARROW, WHITE = "#27E0FF", "#082D4D", "#2f7396", "#9fd8ee", "#FFFFFF"


def canvas(size: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGBA", (size * SCALE, size * SCALE), (0, 0, 0, 0))
    return image, ImageDraw.Draw(image)


def save(image: Image.Image, name: str, size: int) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    image.resize((size, size), Image.LANCZOS).save(OUT / name)


def box(checked: bool, name: str) -> None:
    n = 18
    image, d = canvas(n)
    s = SCALE
    d.rounded_rectangle(
        (1 * s, 1 * s, 17 * s, 17 * s),
        radius=4 * s,
        fill=CYAN if checked else ABYSS,
        outline=CYAN if checked else LINE,
        width=2 * s,
    )
    if checked:
        d.line(
            [(4.5 * s, 9.5 * s), (7.8 * s, 12.8 * s), (13.5 * s, 5.8 * s)],
            fill=ABYSS,
            width=int(2.2 * s),
            joint="curve",
        )
    save(image, name, n)


def radio(checked: bool, name: str) -> None:
    n = 18
    image, d = canvas(n)
    s = SCALE
    d.ellipse((1 * s, 1 * s, 17 * s, 17 * s), fill=ABYSS, outline=CYAN if checked else LINE, width=2 * s)
    if checked:
        d.ellipse((5 * s, 5 * s, 13 * s, 13 * s), fill=CYAN)
    save(image, name, n)


def arrow(up: bool, name: str) -> None:
    n = 12
    image, d = canvas(n)
    s = SCALE
    points = (
        [(2 * s, 8 * s), (6 * s, 4 * s), (10 * s, 8 * s)] if up else [(2 * s, 4 * s), (6 * s, 8 * s), (10 * s, 4 * s)]
    )
    d.line(points, fill=ARROW, width=int(1.8 * s), joint="curve")
    save(image, name, n)


def power(name: str) -> None:
    n = 20
    image, d = canvas(n)
    s = SCALE
    color = "#FF6B86"
    d.arc((4 * s, 5 * s, 16 * s, 17 * s), start=-60, end=240, fill=color, width=int(2.2 * s))
    d.line([(10 * s, 2.5 * s), (10 * s, 10 * s)], fill=color, width=int(2.2 * s))
    for x, y in ((10, 2.5), (10, 10)):  # round caps
        d.ellipse(((x - 1.1) * s, (y - 1.1) * s, (x + 1.1) * s, (y + 1.1) * s), fill=color)
    save(image, name, n)


power("power.png")
# minimize.png is the ReefKit pixel-art copper bar (not drawn here)
box(False, "box-off.png")
box(True, "box-on.png")
radio(False, "radio-off.png")
radio(True, "radio-on.png")
arrow(False, "arrow-down.png")
arrow(True, "arrow-up.png")
