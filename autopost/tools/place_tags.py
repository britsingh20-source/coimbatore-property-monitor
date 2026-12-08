"""Build the full-frame overlays from Bright's own tag PNGs (autopost/assets/tags/tag-<slug>.png).

Top tag: centred, 760 px wide, 170 px from the top. Bottom tag: 520 px wide, bottom-right, over the Gemini logo.
  python autopost/tools/place_tags.py [--bottom-width 520] [--margin 14]
"""
import argparse
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top-width", type=int, default=760)
    ap.add_argument("--top-y", type=int, default=170)
    ap.add_argument("--bottom-width", type=int, default=520)
    ap.add_argument("--margin", type=int, default=14)
    a = ap.parse_args()
    for tag in sorted((ROOT / "assets/tags").glob("tag-*.png")):
        slug = tag.stem[4:]
        t = Image.open(tag).convert("RGBA")
        t = t.crop(t.getbbox())
        ov = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
        top = t.resize((a.top_width, round(t.height * a.top_width / t.width)), Image.LANCZOS)
        ov.alpha_composite(top, ((1080 - a.top_width) // 2, a.top_y))
        bot = t.resize((a.bottom_width, round(t.height * a.bottom_width / t.width)), Image.LANCZOS)
        ov.alpha_composite(bot, (1080 - a.bottom_width - a.margin, 1920 - bot.height - a.margin))
        ov.save(ROOT / "assets/overlays" / f"{slug}.png")
        print("wrote", slug)


if __name__ == "__main__":
    main()
