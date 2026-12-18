"""
smooth_motion.py  -  clean up a HAND-RECORDED motion.csv (from motion_recorder.py).

Removes hand jitter, eases the return-to-centre, and clamps to the rig limits.
Runs 100% locally.

RUN
  py tools/smooth_motion.py my-ride
  py tools/smooth_motion.py my-ride --smooth 0.20   (stronger smoothing, seconds)

It backs up the old file to motion.pre-smooth.csv and writes a preview PNG.
"""
import os, sys, csv, shutil, argparse
import numpy as np
from scipy.signal import butter, filtfilt
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root (rides/ lives there)
DOFS = ["surge", "sway", "heave", "roll", "pitch", "yaw"]
LIMITS = {"surge": 120.0, "sway": 120.0, "heave": 120.0,
          "roll": 20.0, "pitch": 18.0, "yaw": 20.0}
UNITS = {"surge": "mm", "sway": "mm", "heave": "mm",
         "roll": "deg", "pitch": "deg", "yaw": "deg"}


def lowpass(x, fps, smooth_s):
    if smooth_s <= 0:
        return x
    fc = 1.0 / (2.0 * np.pi * smooth_s)      # cutoff from a time constant
    ny = fps / 2.0
    fc = min(fc, ny * 0.9)
    b, a = butter(2, fc / ny, btype="low")
    return filtfilt(b, a, x)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ride", help="ride folder name under rides/")
    ap.add_argument("--smooth", type=float, default=0.12,
                    help="smoothing time constant in seconds (bigger = smoother)")
    ap.add_argument("--drift", type=float, default=0.0,
                    help="0..1 pull slow drift back to centre (0=keep sustained lean)")
    args = ap.parse_args()

    folder = os.path.join(HERE, "rides", args.ride)
    path = os.path.join(folder, "motion.csv")
    if not os.path.exists(path):
        sys.exit(f"No motion.csv at {path}")

    with open(path) as f:
        rd = csv.reader(f)
        header = next(rd)
        rows = [r for r in rd]
    t = np.array([float(r[0]) for r in rows])
    fps = 1.0 / np.median(np.diff(t)) if len(t) > 1 else 30.0

    col = {}
    for c, name in enumerate(header):
        for d in DOFS:
            if name.startswith(d):
                col[d] = c

    data = {}
    for d in DOFS:
        if d in col:
            data[d] = np.array([float(r[col[d]]) for r in rows])
        else:
            data[d] = np.zeros(len(t))

    for d in DOFS:
        x = lowpass(data[d], fps, args.smooth)
        if args.drift > 0:                    # remove very slow offset
            slow = lowpass(x, fps, 2.0)
            x = x - args.drift * slow
        data[d] = np.clip(x, -LIMITS[d], LIMITS[d])

    shutil.copy(path, os.path.join(folder, "motion.pre-smooth.csv"))
    with open(path, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["time_s"] + [f"{d}_{UNITS[d]}" for d in DOFS])
        for i in range(len(t)):
            wr.writerow([f"{t[i]:.3f}"] + [f"{data[d][i]:.3f}" for d in DOFS])

    print(f"Smoothed {path}  (smooth={args.smooth}s drift={args.drift})")
    for d in DOFS:
        x = data[d]
        print(f"  {d:6s} peak +-{np.max(np.abs(x)):6.1f}{UNITS[d]:3s}  rms {np.sqrt(np.mean(x**2)):5.1f}")

    png = os.path.join(folder, "motion-preview.png")
    fig, ax = plt.subplots(6, 1, figsize=(12, 11), sharex=True)
    for a, d in zip(ax, DOFS):
        a.plot(t, data[d], lw=0.7)
        a.axhline(LIMITS[d], color="r", ls=":", lw=0.6)
        a.axhline(-LIMITS[d], color="r", ls=":", lw=0.6)
        a.set_ylabel(f"{d}\n{UNITS[d]}")
    ax[-1].set_xlabel("time (s)")
    fig.tight_layout()
    fig.savefig(png, dpi=90)
    print(f"Preview: {png}")


if __name__ == "__main__":
    main()
