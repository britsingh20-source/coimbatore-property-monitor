"""Draw the glowing number tags (top pill + bottom-right badge) for every channel.

Writes one full-frame 1080x1920 transparent PNG per channel to autopost/assets/overlays/<slug>.png.
The edit step lays that PNG over the whole video. Re-run this when a phone number, colour or the
bottom badge position changes:  python autopost/tools/render_overlays.py --bottom-right 30 --bottom 30
Needs: pip install playwright && playwright install chromium
"""
import argparse
import base64
import asyncio
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PH = ('<svg viewBox="0 0 24 24" width="{s}" height="{s}"><path fill="currentColor" d="M6.6 10.8a15 15 0 0 0 6.6 6.6l2.2-2.2a1 1 0 0 1 1-.25 '
      '11.4 11.4 0 0 0 3.6.57 1 1 0 0 1 1 1V20a1 1 0 0 1-1 1A17 17 0 0 1 3 4a1 1 0 0 1 1-1h3.5a1 1 0 0 1 1 1c0 1.25.2 2.45.57 3.57a1 1 0 0 1-.25 1z"/></svg>')


def page(ch: dict, right: int, bottom: int, top: int) -> str:
    dark, light = ch["colors"]["dark"], ch["colors"]["light"]
    name, num = ch["name"].upper(), ch["phone_display"]
    font = "data:font/ttf;base64," + base64.b64encode((ROOT / "assets/fonts/Montserrat-Black.ttf").read_bytes()).decode()
    return f"""<html><head><style>
@font-face{{font-family:MB;src:url('{font}')}}
body{{margin:0;width:1080px;height:1920px;background:transparent;font-family:MB}}
.tag{{position:absolute;display:flex;align-items:center;gap:16px;white-space:nowrap;color:#fff;
 background:linear-gradient(180deg,rgba(255,255,255,.35) 0%,rgba(255,255,255,.08) 45%,rgba(0,0,0,0) 50%,rgba(0,0,0,.25) 100%),
  repeating-linear-gradient(135deg,rgba(255,255,255,.07) 0 6px,rgba(0,0,0,0) 6px 14px),
  radial-gradient(circle at 20% 0%,{light},{dark} 70%);
 box-shadow:0 0 0 4px #ffd75e,0 0 0 7px #a86f00,0 0 22px 8px rgba(255,200,40,.85),0 0 60px 18px rgba(255,170,0,.45),
  inset 0 2px 6px rgba(255,255,255,.5),inset 0 -6px 12px rgba(0,0,0,.45)}}
.tag::after{{content:"";position:absolute;inset:0;border-radius:inherit;background:linear-gradient(115deg,transparent 30%,rgba(255,255,255,.45) 42%,transparent 54%)}}
.ic{{width:58px;height:58px;border-radius:50%;display:flex;align-items:center;justify-content:center;color:{dark};
 background:radial-gradient(circle at 35% 30%,#fff6c8,#ffd23f 45%,#c98a00);box-shadow:0 0 14px 4px rgba(255,210,60,.9),inset 0 -3px 5px rgba(0,0,0,.35)}}
.num{{font-size:56px;line-height:1;letter-spacing:1px;text-shadow:0 0 10px rgba(255,230,140,.95),0 0 22px rgba(255,190,30,.8),0 3px 0 rgba(0,0,0,.45)}}
.lab{{font-size:19px;line-height:1.25;color:#ffe08a;text-shadow:0 0 8px rgba(255,200,50,.7)}}
.top{{left:50%;transform:translateX(-50%);top:{top}px;border-radius:70px;padding:12px 34px 12px 14px}}
.bot{{right:{right}px;bottom:{bottom}px;border-radius:26px;padding:12px 24px 12px 14px}}
.bot .num{{font-size:48px}} .bot .ic{{width:50px;height:50px}}
</style></head><body>
<div class="tag top"><span class="ic">{PH.format(s=32)}</span><span class="num">{num}</span><span class="lab">{name}<br>CALL / WHATSAPP</span></div>
<div class="tag bot"><span class="ic">{PH.format(s=28)}</span><div><div class="lab">{name} · CALL / WHATSAPP</div><div class="num">{num}</div></div></div>
</body></html>"""


async def main(args) -> None:
    from playwright.async_api import async_playwright

    cfg = json.loads((ROOT / "config/channels.json").read_text(encoding="utf-8"))
    out = ROOT / "assets/overlays"
    out.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        kw = {"executable_path": args.chrome} if args.chrome else {}
        browser = await p.chromium.launch(**kw)
        tab = await browser.new_page(viewport={"width": 1080, "height": 1920})
        for ch in cfg["channels"]:
            await tab.set_content(page(ch, args.bottom_right, args.bottom, args.top))
            await tab.wait_for_timeout(300)
            await tab.screenshot(path=str(out / f"{ch['slug']}.png"), omit_background=True)
            print("wrote", out / f"{ch['slug']}.png")
        await browser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--bottom-right", type=int, default=30, help="px from the right edge for the bottom badge")
    ap.add_argument("--bottom", type=int, default=30, help="px from the bottom edge for the bottom badge")
    ap.add_argument("--top", type=int, default=175, help="px from the top edge for the top pill")
    ap.add_argument("--chrome", default="", help="optional path to a Chrome binary")
    asyncio.run(main(ap.parse_args()))
