"""Draws the Remote Typer app icon (icon.png, 1024x1024). Needs Pillow."""
from PIL import Image, ImageDraw, ImageFilter

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

# rounded-square background with an indigo -> violet diagonal gradient
grad = Image.new("RGBA", (S, S))
gp = grad.load()
c1, c2 = (79, 70, 229), (147, 51, 234)
for y in range(S):
    for x in range(S):
        t = (x + y) / (2 * (S - 1))
        gp[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3)) + (255,)
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((90, 90, S - 90, S - 90), radius=190, fill=255)
img.paste(grad, (0, 0), mask)

# soft shadow under the keyboard
shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(shadow).rounded_rectangle((206, 430, 818, 740), radius=60, fill=(20, 10, 60, 110))
img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(24)))

# keyboard body
d = ImageDraw.Draw(img)
d.rounded_rectangle((196, 410, 828, 720), radius=56, fill=(255, 255, 255, 245))

# key caps: three centred rows plus a space bar
key, gap = 44, 10
y = 450
for n in (10, 9, 8):
    x0 = 512 - (n * key + (n - 1) * gap) // 2
    for i in range(n):
        x = x0 + i * (key + gap)
        d.rounded_rectangle((x, y, x + key, y + key), radius=11, fill=(99, 102, 241, 255))
    y += key + gap
d.rounded_rectangle((372, y, 652, y + key), radius=11, fill=(124, 58, 237, 255))

# clipboard tab at the top (the "paste" half of the app)
d.rounded_rectangle((392, 200, 632, 360), radius=36, fill=(255, 255, 255, 235))
d.rounded_rectangle((452, 168, 572, 232), radius=24, fill=(196, 181, 253, 255))
for i, w in enumerate((150, 110)):
    yy = 262 + i * 42
    d.rounded_rectangle((437, yy, 437 + w, yy + 18), radius=9, fill=(129, 140, 248, 255))

img.save("icon.png")
print("wrote icon.png")
