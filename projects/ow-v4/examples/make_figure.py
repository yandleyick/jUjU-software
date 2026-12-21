"""Draw the two middle-frame comparisons from the PNGs saved by compare_v4.py."""
import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid", type=Path)
    parser.add_argument("hud", type=Path)
    parser.add_argument("output", type=Path, help="New PNG file")
    args = parser.parse_args()
    sheet = Image.new("RGB", (1232, 518), "#f7f6f2")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=30)
    panels = [("reference", "Reference"), ("bicubic", "Bicubic"), ("v4", "OW-Synth V4")]
    rows = [(args.grid, "moving-grid-v1", (32, 43, 96, 85), 64),
            (args.hud, "hud-v1", (32, 50, 96, 78), 330)]
    for folder, fixture, box, top in rows:
        if json.loads((folder / "scores.json").read_text(encoding="utf-8"))["fixture"] != fixture:
            parser.error(f"Expected {fixture} results in {folder}")
        for col, (name, title) in enumerate(panels):
            left = 24 + col * 400
            if top == 64:
                draw.text((left + 192, 33), title, font=font, fill="#16161c", anchor="mm")
            with Image.open(folder / f"{name}-04.png") as image:
                crop = image.crop(box)
                size = (6 * crop.width, 6 * crop.height)
                sheet.paste(crop.resize(size, Image.Resampling.NEAREST), (left, top))
    with args.output.open("xb") as stream:
        sheet.save(stream, "PNG", optimize=True)


if __name__ == "__main__":
    main()
