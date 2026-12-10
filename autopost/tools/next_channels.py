"""Print which channel the next N new videos should go to, continuing the rotation.

  python autopost/tools/next_channels.py 6
Rotation order = order of "channels" in config/channels.json. The last assigned channel is the
channel of the most recently created job in state/jobs/.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import JOBS_DIR, load_config, read_json  # noqa: E402


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 6
    order = [c["slug"] for c in load_config()["channels"] if c.get("rotation", True)]
    jobs = [read_json(p, {}) for p in JOBS_DIR.glob("*.json")]
    jobs = [j for j in jobs if j.get("channel") in order and j.get("status") != "rejected"]
    jobs.sort(key=lambda j: (j.get("created_at") or "", j.get("job_id") or ""))
    start = (order.index(jobs[-1]["channel"]) + 1) % len(order) if jobs else 0
    for i in range(n):
        print(order[(start + i) % len(order)])


if __name__ == "__main__":
    main()
