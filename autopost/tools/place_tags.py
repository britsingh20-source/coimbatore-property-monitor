"""Build the full-frame overlays from Bright's own tag PNGs (autopost/assets/tags/tag-<slug>.png).

Top tag: top-right corner. Bottom tag: centred on the Gemini sparkle logo (x 896, y 1740 in a 1080x1920 frame).
  python autopost/tools/place_tags.py [--bottom-width 520] [--margin 14]
"""
import argparse
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top-width", type=int, default=560)
    ap.add_argument("--top-y", type=int, default=70)
    ap.add_argument("--top-right", type=int, default=40, help="gap from the right edge")
    ap.add_argument("--bottom-width", type=int, default=520)
    ap.add_argument("--logo-x", type=int, default=896, help="Gemini sparkle centre in the 1080x1920 frame")
    ap.add_argument("--logo-y", type=int, default=1740)
    ap.add_argument("--margin", type=int, default=14)
    a = ap.parse_args()
    for tag in sorted((ROOT / "assets/tags").glob("tag-*.png")):
        slug = tag.stem[4:]
        t = Image.open(tag).convert("RGBA")
        t = t.crop(t.getbbox())
        ov = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
        top = t.resize((a.top_width, round(t.height * a.top_width / t.width)), Image.LANCZOS)
        ov.alpha_composite(top, (1080 - a.top_width - a.top_right, a.top_y))
        bot = t.resize((a.bottom_width, round(t.height * a.bottom_width / t.width)), Image.LANCZOS)
        # keep the logo inside the number part (right ~60% of the tag), stay inside the frame
        bx = min(1080 - a.bottom_width - a.margin, max(a.margin, a.logo_x - int(a.bottom_width * 0.62)))
        by = min(1920 - bot.height - a.margin, a.logo_y - bot.height // 2)
        ov.alpha_composite(bot, (bx, by))
        ov.save(ROOT / "assets/overlays" / f"{slug}.png")
        print("wrote", slug)


if __name__ == "__main__":
    main()
