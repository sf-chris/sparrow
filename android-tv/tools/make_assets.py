"""Make the TV app's fonts, launcher icons and banner (run once; outputs are committed).

    python tools/make_assets.py <mark.png>

Needs fonttools, brotli and Pillow. <mark.png> is the 1024 px Sparrow mark (the
bird on channel teal), as the iPhone app's Mark.imageset holds it. The fonts are
static cuts of the web app's Archivo (SIL Open Font License, alongside).
"""

import shutil
import sys
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent.parent
REPO = HERE.parent
MAIN = HERE / "app/src/main"
WEIGHTS = {"400": 400, "600": 600, "800": 800}
TEAL = (21, 96, 104)
CREAM = (243, 242, 236)


def fonts():
    source = REPO / "frontend/src/product/assets/archivo-latin.woff2"
    out = MAIN / "assets/fonts"
    out.mkdir(parents=True, exist_ok=True)
    for name, weight in WEIGHTS.items():
        font = TTFont(source)
        static = instantiateVariableFont(font, {"wght": weight, "wdth": 100})
        static.flavor = None
        static.save(out / f"archivo-{name}.ttf")
    shutil.copy(REPO / "frontend/public/assets/font-licenses/archivo-OFL.txt", out / "archivo-OFL.txt")


def icons(mark: Image.Image):
    sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    for density, size in sizes.items():
        folder = MAIN / f"res/mipmap-{density}"
        folder.mkdir(parents=True, exist_ok=True)
        mark.resize((size, size), Image.LANCZOS).save(folder / "ic_launcher.png", optimize=True)


def banner(mark: Image.Image):
    # 320 x 180 dp at xhdpi: 640 x 360 px. The bird sits in the mark's middle.
    width, height = 640, 360
    image = Image.new("RGB", (width, height), TEAL)
    bird = mark.crop((190, 290, 810, 770)).resize((248, 192), Image.LANCZOS)
    image.paste(bird, (46, (height - 192) // 2))
    font = ImageFont.truetype(str(MAIN / "assets/fonts/archivo-800.ttf"), 76)
    draw = ImageDraw.Draw(image)
    box = draw.textbbox((0, 0), "Sparrow", font=font)
    text_h = box[3] - box[1]
    draw.text((300, (height - text_h) // 2 - box[1]), "Sparrow", font=font, fill=CREAM)
    folder = MAIN / "res/drawable-xhdpi"
    folder.mkdir(parents=True, exist_ok=True)
    image.save(folder / "banner.png", optimize=True)


if __name__ == "__main__":
    mark = Image.open(sys.argv[1]).convert("RGB")
    fonts()
    icons(mark)
    banner(mark)
    print("Made fonts, icons and banner.")
