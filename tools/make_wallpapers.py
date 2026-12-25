"""Erzeugt die Hintergrundbilder als kleine SVG-Dateien. Nur für Entwickler."""

from math import sin
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "web/wallpaper"
W, H = 1600, 1000

# Name: Himmel oben, Himmel unten, Lichtschein, dann Wellen von hinten nach vorn (Farbe links, Farbe rechts)
THEMES = {
    "lagune": ("#0b2a4a", "#1b6f8f", "#ff9e7a", [("#1f8aa6", "#5fd0c5"), ("#14628c", "#2fb3b8"), ("#0f4a78", "#1c8aa3"), ("#0a3158", "#125f86"), ("#071f3d", "#0d4266")]),
    "abendrot": ("#2a1a4f", "#a33a6f", "#ffc56b", [("#e2557b", "#ffa36c"), ("#b83a7c", "#f0707a"), ("#7f2f80", "#cf4a80"), ("#50266f", "#8d3580"), ("#2b1850", "#552a70")]),
    "nordlicht": ("#081c2c", "#12506b", "#8dffcf", [("#2aa78f", "#9be8a0"), ("#1b8088", "#4fc9a0"), ("#145f78", "#28988f"), ("#0e4058", "#176f78"), ("#082538", "#0f465a")]),
    "graphit": ("#16181d", "#3a404c", "#aab6cc", [("#5b6475", "#8e99ad"), ("#474e5d", "#6d778a"), ("#353b48", "#535b6c"), ("#252a34", "#3b4250"), ("#171a21", "#272c37")]),
}


def wave(i: int) -> str:
    base, height = 430 + i * 118, 150 - i * 14
    ys = [base + height * sin(i * 1.7 + x * 1.25) * (0.55 + 0.45 * sin(i + x)) for x in range(6)]
    step = W / 5
    d = f"M0 {ys[0]:.0f}"
    for k in range(5):
        x = k * step
        d += f"C{x + step / 2:.0f} {ys[k]:.0f} {x + step / 2:.0f} {ys[k + 1]:.0f} {x + step:.0f} {ys[k + 1]:.0f}"
    return d + f"V{H}H0z"


for name, (top, bottom, glow, waves) in THEMES.items():
    defs = [f'<linearGradient id="s" x2=".25" y2="1"><stop stop-color="{top}"/><stop offset=".75" stop-color="{bottom}"/></linearGradient>',
            f'<radialGradient id="g" cx=".76" cy=".3" r=".5"><stop stop-color="{glow}" stop-opacity=".85"/><stop offset=".3" stop-color="{glow}" stop-opacity=".35"/><stop offset="1" stop-color="{glow}" stop-opacity="0"/></radialGradient>']
    body = [f'<path fill="url(#s)" d="M0 0h{W}v{H}H0z"/><path fill="url(#g)" d="M0 0h{W}v{H}H0z"/>']
    for i, (left, right) in enumerate(waves):
        defs.append(f'<linearGradient id="w{i}" y2=".5"><stop stop-color="{left}"/><stop offset="1" stop-color="{right}"/></linearGradient>')
        body.append(f'<path fill="url(#w{i})" fill-opacity=".9" d="{wave(i)}"/>')
    (OUT / f"{name}.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" preserveAspectRatio="xMidYMid slice"><defs>{"".join(defs)}</defs>{"".join(body)}</svg>\n')
