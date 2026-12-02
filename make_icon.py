"""Draws the Remote Typer app icon (icon.png, 1024x1024). Needs Pillow.

A flat design that matches the logo inside the app: one solid blue rounded square
with a white keyboard (the Lucide "keyboard" icon, ISC License, redrawn here).
"""
from PIL import Image, ImageDraw

S = 1024
SS = 4                      # draw 4x larger, then scale down for smooth edges
BLUE = (47, 91, 211, 255)   # #2F5BD3, the app's fallback accent colour
WHITE = (255, 255, 255, 255)

big = Image.new("RGBA", (S * SS, S * SS), (0, 0, 0, 0))
d = ImageDraw.Draw(big)


def r(v):
    return int(round(v * SS))


# background: the macOS icon grid leaves about 100 px around an 824 px rounded square
d.rounded_rectangle((r(100), r(100), r(924), r(924)), radius=r(185), fill=BLUE)

# keyboard glyph on a 24-unit grid, like the Lucide icon used in the app
u = 560 / 24                 # size of one grid unit in pixels
ox = oy = 512 - 12 * u       # top-left of the 24x24 grid, centred
stroke = 2 * u


def p(x, y):
    return ox + x * u, oy + y * u


x0, y0 = p(2, 4)
x1, y1 = p(22, 20)
half = stroke / 2
d.rounded_rectangle((r(x0 - half), r(y0 - half), r(x1 + half), r(y1 + half)),
                    radius=r(2 * u + half), fill=WHITE)
d.rounded_rectangle((r(x0 + half), r(y0 + half), r(x1 - half), r(y1 - half)),
                    radius=r(max(1.0, 2 * u - half)), fill=BLUE)
for kx, ky in ((6, 8), (10, 8), (14, 8), (18, 8), (8, 12), (12, 12), (16, 12)):
    cx, cy = p(kx, ky)
    d.ellipse((r(cx - half), r(cy - half), r(cx + half), r(cy + half)), fill=WHITE)
sx0, sy = p(7, 16)
sx1, _ = p(17, 16)
d.rounded_rectangle((r(sx0 - half), r(sy - half), r(sx1 + half), r(sy + half)), radius=r(half), fill=WHITE)

big.resize((S, S), Image.LANCZOS).save("icon.png")
print("wrote icon.png")
