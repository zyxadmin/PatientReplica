"""Generate and draw short, case-insensitive login and registration codes."""

import secrets
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ"
_DIGITS = "23456789"


def generate_code() -> str:
    while True:
        code = "".join(secrets.choice(_LETTERS + _DIGITS) for _ in range(5))
        if not code.isalpha() and not code.isdigit():
            return code


def render_png(code: str) -> bytes:
    # Use the Aileron font supplied by Pillow, independent of installed OS fonts.
    font = ImageFont.load_default(size=36)
    image = Image.new("RGB", (180, 60), "#f4f8fa")
    draw = ImageDraw.Draw(image)
    rng = secrets.SystemRandom()
    for _ in range(80):
        draw.point((rng.randrange(180), rng.randrange(60)), fill="#91adb8")
    for _ in range(3):
        points = [(x, rng.randrange(6, 54)) for x in range(0, 181, 45)]
        draw.line(points, fill=rng.choice(("#98c8c8", "#c2b9cd", "#a8c7e5")), width=2)
    for index, char in enumerate(code):
        glyph = Image.new("L", (52, 52))
        ImageDraw.Draw(glyph).text((26, 25), char, fill=255, font=font, anchor="mm", stroke_width=1)
        mask = glyph.rotate(rng.randint(-14, 14), resample=Image.Resampling.BICUBIC)
        x = 22 + 34 * index - 26
        color = rng.choice(("#155270", "#223854", "#285259", "#443969"))
        y = rng.randint(0, 8)
        image.paste(color, (x, y, x + 52, y + 52), mask)
    with BytesIO() as buffer:
        image.save(buffer, format="PNG")
        return buffer.getvalue()
