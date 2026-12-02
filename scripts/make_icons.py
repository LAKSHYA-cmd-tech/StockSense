"""Render the PWA PNG icons (web/public/icon-192.png, icon-512.png). Needs Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "web" / "public"


def render(size: int) -> Image.Image:
    s = size / 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bg = Image.new("RGBA", (size, size), (11, 16, 32, 255))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=int(112 * s), fill=255)
    img.paste(bg, (0, 0), mask)
    grad = Image.new("RGBA", (size, size))
    a, b = (139, 92, 246), (34, 211, 238)
    px = grad.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
    inner = Image.new("L", (size, size), 0)
    ImageDraw.Draw(inner).rounded_rectangle([48 * s, 48 * s, 464 * s, 464 * s], radius=int(96 * s), fill=255)
    img.paste(grad, (0, 0), inner)
    d = ImageDraw.Draw(img)
    pts = [(112 * s, 340 * s), (212 * s, 240 * s), (282 * s, 310 * s), (400 * s, 182 * s)]
    d.line(pts, fill=(255, 255, 255, 255), width=int(40 * s), joint="curve")
    r = 20 * s
    for x, y in (pts[0], pts[-1]):
        d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 255))
    return img


for n in (192, 512):
    render(n).save(OUT / f"icon-{n}.png")
    print("wrote", OUT / f"icon-{n}.png")
