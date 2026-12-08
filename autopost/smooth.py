"""AI slow motion (RIFE) - even, smooth motion like VN's "smooth" option.

Makes every output frame at the exact in-between moment it belongs to, so motion is evenly spaced
(ffmpeg's minterpolate gives uneven steps = the little skips Bright saw). At hard cuts it does not blend
two rooms together; it just holds the nearest real frame.

  python autopost/smooth.py --clip clip.mp4 --slow 3.1 --fps 30 --out smooth.mp4
Runs on CPU with PyTorch; no GPU needed. Weights: autopost/rife/README.md.
"""
import argparse
import json
import subprocess
import time

import numpy as np


def probe(clip: str):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate", "-of", "json", clip],
                         capture_output=True, text=True, check=True).stdout
    s = json.loads(out)["streams"][0]
    n, d = s["r_frame_rate"].split("/")
    return int(s["width"]), int(s["height"]), float(n) / float(d)


def read_frames(clip: str, w: int, h: int) -> list:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", clip, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         capture_output=True, check=True).stdout
    size = w * h * 3
    return [np.frombuffer(raw[i:i + size], np.uint8).reshape(h, w, 3).copy() for i in range(0, len(raw) - size + 1, size)]


class TorchRife:
    """RIFE v4.6 on CPU with PyTorch (same network VN-style apps use)."""

    def __init__(self, weights: str, w: int, h: int, threads: int):
        import math
        import sys
        from pathlib import Path

        import torch
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from rife.ifnet_v4_6 import IFNet

        torch.set_num_threads(threads)
        self.torch = torch
        sd = torch.load(weights, map_location="cpu")
        sd = {k.replace("module.", ""): v for k, v in sd.items() if "module." in k} or sd
        self.net = IFNet(1.0, False)
        self.net.load_state_dict(sd, strict=False)
        self.net.eval()
        self.w, self.h = w, h
        self.pw, self.ph = math.ceil(w / 32) * 32, math.ceil(h / 32) * 32
        self.div = torch.tensor([(self.pw - 1.0) / 2.0, (self.ph - 1.0) / 2.0])
        hor = torch.linspace(-1.0, 1.0, self.pw).view(1, 1, 1, self.pw).expand(-1, -1, self.ph, -1)
        ver = torch.linspace(-1.0, 1.0, self.ph).view(1, 1, self.ph, 1).expand(-1, -1, -1, self.pw)
        self.grid = torch.cat([hor, ver], 1)
        self._cache = {}

    def _t(self, idx: int, img):
        if idx not in self._cache:
            if len(self._cache) > 4:
                self._cache.clear()
            t = self.torch.from_numpy(img).permute(2, 0, 1).unsqueeze(0).float() / 255.0
            self._cache[idx] = self.torch.nn.functional.pad(t, (0, self.pw - self.w, 0, self.ph - self.h))
        return self._cache[idx]

    def mid(self, i: int, a, b, frac: float):
        torch = self.torch
        with torch.inference_mode():
            t = torch.full([1, 1, self.ph, self.pw], float(frac))
            out = self.net(self._t(i, a), self._t(i + 1, b), t, self.div, self.grid)
        out = out[0, :, : self.h, : self.w].clamp(0, 1).mul(255).round().byte().permute(1, 2, 0).numpy()
        return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clip", required=True)
    ap.add_argument("--slow", type=float, required=True)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--out", required=True)
    ap.add_argument("--duration", type=float, default=0, help="output seconds (default: clip x slow)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--weights", default="/tmp/rife/flownet_v4.6.pkl")
    ap.add_argument("--cut", type=float, default=18.0, help="mean pixel difference that counts as a hard cut")
    a = ap.parse_args()

    w, h, src_fps = probe(a.clip)
    frames = read_frames(a.clip, w, h)
    n = len(frames)
    diffs = [float(np.abs(frames[i + 1].astype(np.int16) - frames[i]).mean()) for i in range(n - 1)]
    rife, model = TorchRife(a.weights, w, h, a.threads), "rife-v4.6 (torch)"
    total = a.duration or (n / src_fps) * a.slow
    count = int(round(total * a.fps))
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
                            "-r", str(a.fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14",
                            "-pix_fmt", "yuv420p", a.out], stdin=subprocess.PIPE)
    t0, made = time.time(), 0
    for k in range(count):
        p = (k / a.fps) / a.slow * src_fps
        i = min(int(p), n - 1)
        frac = p - i
        if i >= n - 1 or frac < 0.02:
            img = frames[i]
        elif frac > 0.98:
            img = frames[i + 1]
        elif diffs[i] > a.cut:  # hard cut: hold the nearer real frame, never blend two rooms
            img = frames[i] if frac < 0.5 else frames[i + 1]
        else:
            img = rife.mid(i, frames[i], frames[i + 1], frac)
            made += 1
        enc.stdin.write(np.ascontiguousarray(img).tobytes())
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("encoding failed")
    print(json.dumps({"model": model, "frames": count, "ai_frames": made, "seconds": round(time.time() - t0, 1)}))


if __name__ == "__main__":
    main()
