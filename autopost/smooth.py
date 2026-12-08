"""AI slow motion (RIFE) - even, smooth motion like VN's "smooth" option.

Makes every output frame at the exact in-between moment it belongs to, so motion is evenly spaced
(ffmpeg's minterpolate gives uneven steps = the little skips Bright saw). At hard cuts it does not blend
two rooms together; it just holds the nearest real frame.

  python autopost/smooth.py --clip clip.mp4 --slow 3.1 --fps 30 --out smooth.mp4
Runs on CPU (gpuid -1); no GPU needed.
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
    return [np.frombuffer(raw[i:i + size], np.uint8).reshape(h, w, 3) for i in range(0, len(raw) - size + 1, size)]


def make_rife(threads: int):
    import os
    import re
    import sys

    import rife_ncnn_vulkan_python as pkg
    from rife_ncnn_vulkan_python import Rife
    mdir = os.path.join(os.path.dirname(pkg.__file__), "models")
    names = sorted(os.listdir(mdir)) if os.path.isdir(mdir) else []
    print("models available:", names, file=sys.stderr)

    def ver(name):
        m = re.match(r"rife-v(\d+)(?:\.(\d+))?", name)
        return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)

    picks = sorted([n for n in names if n.startswith("rife-v4") and "lite" not in n and "ensemble" not in n],
                   key=ver, reverse=True) or names
    errors = []
    for model in picks:
        try:
            return Rife(gpuid=-1, model=model, num_threads=threads), model
        except Exception as exc:
            errors.append(f"{model}: {exc}")
    raise RuntimeError("no RIFE model could be loaded: " + " | ".join(errors[:5]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clip", required=True)
    ap.add_argument("--slow", type=float, required=True)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--out", required=True)
    ap.add_argument("--duration", type=float, default=0, help="output seconds (default: clip x slow)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--cut", type=float, default=18.0, help="mean pixel difference that counts as a hard cut")
    a = ap.parse_args()

    w, h, src_fps = probe(a.clip)
    frames = read_frames(a.clip, w, h)
    n = len(frames)
    diffs = [float(np.abs(frames[i + 1].astype(np.int16) - frames[i]).mean()) for i in range(n - 1)]
    rife, model = make_rife(a.threads)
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
            img = np.asarray(rife.process_cv2(frames[i], frames[i + 1], timestep=frac), dtype=np.uint8)
            made += 1
        enc.stdin.write(np.ascontiguousarray(img).tobytes())
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("encoding failed")
    print(json.dumps({"model": model, "frames": count, "ai_frames": made, "seconds": round(time.time() - t0, 1)}))


if __name__ == "__main__":
    main()
