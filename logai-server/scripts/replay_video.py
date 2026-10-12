"""Replay a video as if the necklace were wearing it: one frame every N seconds,
posted to /api/v1/uploads through the episode pipeline.

  SUPABASE_URL=... SUPABASE_ANON_KEY=... LOGAI_EMAIL=... LOGAI_PASSWORD=... \\
    python scripts/replay_video.py meal.mp4 --api http://localhost:8077

Frames are sent in real time (the server stamps them on arrival), so a 3 minute
video takes 3 minutes. --interval 2 runs it faster for a quick check. The episode
closes after the idle window, then the meal shows up on Home.
"""
import argparse
import glob
import os
import subprocess
import tempfile
import time

import requests


def login() -> str:
    r = requests.post(
        f"{os.environ['SUPABASE_URL']}/auth/v1/token?grant_type=password",
        headers={"apikey": os.environ["SUPABASE_ANON_KEY"]},
        json={"email": os.environ["LOGAI_EMAIL"], "password": os.environ["LOGAI_PASSWORD"]},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()["access_token"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--api", default="http://localhost:8077")
    ap.add_argument("--interval", type=float, default=10, help="seconds between frames (necklace: 10)")
    ap.add_argument("--start", default="0", help="start offset, e.g. 00:00:30")
    ap.add_argument("--max-frames", type=int, default=60)
    args = ap.parse_args()

    token = login()
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-ss", args.start, "-i", args.video,
             "-vf", f"fps=1/{args.interval},scale=1024:-2", "-frames:v", str(args.max_frames),
             f"{tmp}/f_%03d.jpg"],
            check=True,
        )
        frames = sorted(glob.glob(f"{tmp}/f_*.jpg"))
        print(f"{len(frames)} frames, one every {args.interval}s")
        for i, path in enumerate(frames, 1):
            with open(path, "rb") as fh:
                r = requests.post(
                    f"{args.api}/api/v1/uploads",
                    headers={"Authorization": f"Bearer {token}"},
                    files={"photo": ("frame.jpg", fh, "image/jpeg")},
                    data={"pipeline": "episode"},
                    timeout=60,
                )
            print(f"frame {i}/{len(frames)}: {r.status_code} {r.text[:80]}")
            if i < len(frames):
                time.sleep(args.interval)


if __name__ == "__main__":
    main()
