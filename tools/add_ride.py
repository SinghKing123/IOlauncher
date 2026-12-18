"""add_ride.py - turn any POV video into a ride, from the command line.

    py tools/add_ride.py "C:\\Videos\\my coaster.mp4" --title "My Coaster"
    py tools/add_ride.py clip.mp4 --title "Night Flight" --auto-motion
    py tools/add_ride.py big.mp4 --title "Space Walk" --move

It creates  rides/<name>/  with the video, a thumbnail and a ready-to-edit config.json.
The ride then shows up in IOlauncher automatically.

  --auto-motion   also generate motion.csv from the video (tools/video_to_motion.py).
                  Without it the ride plays with no motion until you record or generate some.
  --intensity N   strength of the generated motion (1.0 calm ... 1.8 wild, default 1.05)
  --move          move the video into the ride folder instead of copying it
  --name NAME     folder name to use (default: made from the title)

(You can also import a video from inside the app: RIDES tab -> "Import a video".)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RIDES = os.path.join(ROOT, "rides")
VIDEO_EXT = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")

DEFAULT_CONFIG = {
    "title": "",
    "video": "video.mp4",
    "motion": "motion.csv",
    "icon": "",
    "mirror": True,
    "crop_bottom": 0.0,
    "cockpit": False,
    "motion_comp": 0.30,
    "screen": {"radius": 18, "phiStart": 160, "phiLength": 220, "thetaStart": 28, "thetaLength": 124},
}


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s or "ride"


def make_icon(video_path, out_png):
    try:
        import cv2
    except ImportError:
        return False
    cap = cv2.VideoCapture(video_path)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, min(n - 1, n // 2)))
    ok, frame = cap.read()
    cap.release()
    if not ok:
        return False
    cv2.imwrite(out_png, cv2.resize(frame, (320, 180)))
    return True


def main():
    ap = argparse.ArgumentParser(description="Add a video to IOlauncher as a new ride.")
    ap.add_argument("video", help="path to the video file")
    ap.add_argument("--title", help="name shown in the menu (default: the file name)")
    ap.add_argument("--name", help="ride folder name (default: made from the title)")
    ap.add_argument("--auto-motion", action="store_true", help="generate motion.csv from the video")
    ap.add_argument("--intensity", type=float, default=1.05, help="strength of generated motion")
    ap.add_argument("--move", action="store_true", help="move the video instead of copying it")
    a = ap.parse_args()

    src = os.path.abspath(a.video)
    if not os.path.isfile(src):
        sys.exit(f"video not found: {src}")
    ext = os.path.splitext(src)[1].lower()
    if ext not in VIDEO_EXT:
        print(f"warning: '{ext}' is not a usual video type {VIDEO_EXT}; browsers play .mp4 (H.264) most reliably")

    title = a.title or os.path.splitext(os.path.basename(src))[0]
    key = base = slugify(a.name or title)
    i = 2
    while os.path.exists(os.path.join(RIDES, key)):
        key = f"{base}-{i}"
        i += 1
    folder = os.path.join(RIDES, key)
    os.makedirs(folder)

    vid_name = "video" + (ext or ".mp4")
    dst = os.path.join(folder, vid_name)
    print(f"{'moving' if a.move else 'copying'} video -> {dst}")
    (shutil.move if a.move else shutil.copy2)(src, dst)

    cfg = dict(DEFAULT_CONFIG, title=title, video=vid_name)
    if make_icon(dst, os.path.join(folder, "icon.png")):
        cfg["icon"] = "icon.png"
    with open(os.path.join(folder, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)

    if a.auto_motion:
        print("generating motion from the video (this reads every frame, give it a few minutes)...")
        cmd = [sys.executable, os.path.join(ROOT, "tools", "video_to_motion.py"), dst,
               "--out", os.path.join(folder, "motion.csv"), "--intensity", str(a.intensity)]
        if subprocess.call(cmd) != 0:
            print("motion generation failed - the ride is still added, just without motion.\n"
                  "install the extras with:  py -m pip install -r requirements-tools.txt")

    print(f"\nadded ride '{title}'  ->  rides/{key}/")
    print("open IOlauncher and it will be in the menu. Tune the picture in rides/%s/config.json (see docs/RIDES.md)." % key)


if __name__ == "__main__":
    main()
