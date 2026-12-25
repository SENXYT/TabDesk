"""Erzeugt die App-Symbole. Nur für Entwickler, die PNGs liegen fertig im Repository."""

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "web/icons"
S = 1024


def draw(maskable: bool) -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, S - 1, S - 1), 0 if maskable else 220, fill="#12525a")
    k = 0.74 if maskable else 0.92

    def box(x0, y0, x1, y1, r, fill):
        d.rounded_rectangle([S / 2 + (v - 0.5) * S * k for v in (x0, y0, x1, y1)], r * S * k, fill=fill)

    box(.12, .20, .88, .80, .07, "#e8f3f2")  # Tablet
    box(.17, .25, .83, .75, .03, "#2f8a90")
    box(.24, .31, .60, .58, .03, "#f0b545")  # hinteres Fenster
    box(.40, .40, .76, .66, .03, "#ffffff")  # vorderes Fenster
    box(.40, .40, .76, .465, .03, "#12343b")
    box(.17, .69, .83, .75, .02, "#12343b")  # Taskleiste
    return img


for name, size, mask in (("icon-192", 192, False), ("icon-512", 512, False), ("icon-maskable-512", 512, True)):
    draw(mask).resize((size, size), Image.LANCZOS).save(OUT / f"{name}.png", optimize=True)
