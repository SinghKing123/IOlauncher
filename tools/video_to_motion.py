"""
video_to_motion.py  -  turn a POV ride video into an EXTREME full 6-DOF motion file
for the DOF Reality H6.

Upgrades over the 3-DOF version:
  * Drives ALL SIX axes: surge, sway, heave, roll, pitch, yaw.
  * Event reactions layered on top of the base camera motion, so it feels "designed",
    not just a mush of average pan:
       - BUMP / HIT impulses  -> sharp damped shake on heave+roll (shell hits, karts
         bumping you, hard landings). Detected from sudden high-frequency jolts.
       - BOOST / CANNON surge -> a hard shove in surge (and a heave pop). Detected from
         strong forward-zoom acceleration bursts.
       - TURN banking         -> lean/roll + sway INTO the turn, yaw follows heading.
       - GLIDE / airtime float -> during long smooth stretches, a gentle sustained pitch
         so glider sections feel like floating.
  * Tuned to use a lot of the H6 envelope (this is meant to be a wild ride, not a demo).
    --intensity is the master knob; drop it if it's too much.

USAGE
  py video_to_motion.py INPUT.mp4 --out ride.csv
  py video_to_motion.py INPUT.mp4 --out ride.csv --intensity 1.4
  py video_to_motion.py INPUT.mp4 --out ride.csv --intensity 1.0 --max-seconds 30   (quick test)

OUTPUT
  CSV columns: time_s, surge_mm, sway_mm, heave_mm, roll_deg, pitch_deg, yaw_deg
  plus a preview PNG of all six curves (red dotted = rig limit).

TUNING
  --intensity     overall strength (default 1.4 = extreme). Lower for calmer.
  --bump-gain     strength of shell-hit / car-bump jolts (default 1.0)
  --boost-gain    strength of cannon / boost surge shoves (default 1.0)
  If an axis feels backwards, flip its sign in MAP below (one number).
"""
import argparse
import csv
import numpy as np
import cv2
from scipy.signal import butter, filtfilt
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# ---- H6 envelope, pushed for an EXTREME ride. Sim Racing Studio still clamps to the rig's own limits. ----
LIMITS = {"surge": 120.0, "sway": 120.0, "heave": 120.0,   # mm
          "roll": 20.0, "pitch": 18.0, "yaw": 20.0}          # deg

# ---- base mapping weights (flip a sign here if an axis feels reversed) ----
MAP = {
    "surge_from_zoom":   1.0,   # forward acceleration (zoom in) -> pushed back in seat
    "sway_from_hpan":    1.0,   # slide sideways with lateral camera motion
    "heave_from_vjerk":  1.0,   # vertical jolts -> bumps / air
    "roll_from_imgroll": 1.0,   # image horizon tilt -> bank
    "roll_from_hpan":    0.8,   # lean INTO horizontal turns
    "pitch_from_vpan":   1.0,   # camera tilt up/down -> nose up/down (climbs, dives, glide)
    "yaw_from_hpan":     1.0,   # heading change -> yaw the whole rig into the turn
}


def estimate_motion(path, proc_width, max_seconds):
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise SystemExit(f"Could not open {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    max_frames = int(max_seconds * fps) if max_seconds else None

    prev = None
    tx, ty, rot, zoom, bright = [], [], [], [], []
    idx, cuts = 0, 0
    while True:
        ok, frame = cap.read()
        if not ok or (max_frames and idx >= max_frames):
            break
        h, w = frame.shape[:2]
        sh = int(h * proc_width / w)
        small = cv2.resize(frame, (proc_width, sh))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        b = float(gray.mean())

        dx = dy = da = dz = 0.0
        if prev is not None:
            p0 = cv2.goodFeaturesToTrack(prev, maxCorners=220, qualityLevel=0.01,
                                         minDistance=18, blockSize=7)
            if p0 is not None and len(p0) >= 12:
                p1, st, _ = cv2.calcOpticalFlowPyrLK(prev, gray, p0, None,
                                                     winSize=(21, 21), maxLevel=3)
                if p1 is not None:
                    g0, g1 = p0[st.ravel() == 1], p1[st.ravel() == 1]
                    if len(g0) >= 12:
                        M, _ = cv2.estimateAffinePartial2D(g0, g1, method=cv2.RANSAC)
                        if M is not None:
                            dx = M[0, 2] / proc_width
                            dy = M[1, 2] / proc_width
                            da = float(np.arctan2(M[1, 0], M[0, 0]))
                            dz = float(np.hypot(M[0, 0], M[1, 0]) - 1.0)
                            if abs(dx) > 0.15 or abs(dy) > 0.15:   # scene cut -> ignore
                                dx = dy = da = dz = 0.0
                                cuts += 1
        tx.append(dx); ty.append(dy); rot.append(da); zoom.append(dz); bright.append(b)
        prev = gray
        idx += 1
        if idx % 300 == 0:
            print(f"  ...{idx} frames ({idx / fps:.0f}s)")
    cap.release()
    print(f"  done: {idx} frames, {idx / fps:.1f}s, {cuts} cuts skipped")
    return (fps, np.array(tx), np.array(ty), np.array(rot),
            np.array(zoom), np.array(bright))


def bandpass(sig, fs, hp=0.10, lp=8.0):
    """Washout (high-pass, returns to centre) + smooth (low-pass), zero-phase."""
    ny = fs / 2.0
    b, a = butter(2, [hp / ny, min(lp, ny * 0.9) / ny], btype="band")
    return filtfilt(b, a, sig)


def impulse_train(n, fps, peak_idx, amps, f=6.0, tau=0.12):
    """Sum of damped-oscillation kicks (a bump / rattle) at each peak frame."""
    out = np.zeros(n)
    L = int(tau * 5 * fps)
    tt = np.arange(L) / fps
    shape = np.exp(-tt / tau) * np.sin(2 * np.pi * f * tt)
    for i, a in zip(peak_idx, amps):
        j0, j1 = i, min(n, i + L)
        out[j0:j1] += a * shape[:j1 - j0]
    return out


def surge_train(n, fps, peak_idx, amps, rise=0.10, tau=0.45):
    """Sum of shove impulses: fast rise, slow decay (a cannon / boost push)."""
    out = np.zeros(n)
    L = int((rise + tau * 4) * fps)
    tt = np.arange(L) / fps
    r = int(rise * fps) or 1
    shape = np.empty(L)
    shape[:r] = np.linspace(0, 1, r)
    shape[r:] = np.exp(-(tt[r:] - tt[r]) / tau)
    for i, a in zip(peak_idx, amps):
        j0, j1 = i, min(n, i + L)
        out[j0:j1] += a * shape[:j1 - j0]
    return out


def jump_train(n, fps, idx, amps, air=0.6):
    """Airtime shape: quick launch up, gentle float (sinking), then a hard landing thump."""
    L = int((air + 0.5) * fps)
    tt = np.arange(L) / fps
    r = int(0.15 * fps) or 1
    a_end = int(air * fps)
    shape = np.zeros(L)
    shape[:r] = np.linspace(0, 1, r)                                   # launch up
    shape[r:a_end] = np.exp(-(tt[r:a_end] - tt[r]) / (air * 0.8))      # float, slowly sinking
    lw = int(0.18 * fps) or 1
    tt2 = np.arange(lw) / fps
    if a_end + lw <= L:
        shape[a_end:a_end + lw] += -1.2 * np.exp(-tt2 / 0.05)          # landing thump (down)
    out = np.zeros(n)
    for i, a in zip(idx, amps):
        j0, j1 = i, min(n, i + L)
        out[j0:j1] += a * shape[:j1 - j0]
    return out


def find_peaks(sig, fps, k=2.2, min_gap_s=0.30):
    """Indices where sig rises k std above its mean, thinned by a refractory gap."""
    thr = sig.mean() + k * sig.std()
    gap = int(min_gap_s * fps)
    idx, last = [], -10 ** 9
    for i in range(1, len(sig) - 1):
        if sig[i] > thr and sig[i] >= sig[i - 1] and sig[i] > sig[i + 1] and i - last >= gap:
            idx.append(i); last = i
    return np.array(idx, dtype=int)


def build_cues(fps, tx, ty, rot, zoom, bright, intensity,
               bump_gain, boost_gain, drift_gain, jump_gain, rumble_gain):
    """SMOOTH CRUISING dark-ride feel. Each axis is its OWN clean, continuous, SENSITIVE
    map of the matching camera motion - no sharp impulses (no shocks), no dead spots, and
    kept in sync with the video (zero-phase smoothing, so a turn LEANS IN as the on-screen
    turn starts and holds through it). Soft tanh shaping means even gentle turns / hills /
    bumps register (nothing ignored) while never clipping harshly. A faint always-on floor
    keeps the rig alive at all times. Returns 6 DOF + a normalized `traction` (-1..1)."""
    n = len(tx)
    eps = 1e-6

    def lp(x, w):
        w = max(1, int(w))
        return np.convolve(x, np.ones(w) / w, mode="same")

    def smooth(x, s):                              # zero-phase low-pass by seconds (no lag)
        return lp(x, int(s * fps))

    def shape(x, pct):
        """Smooth, sensitive, self-scaling map to ~ -1..1. Low pct = more sensitive, so
        gentle moves still register; tanh compresses big moves instead of clipping."""
        sc = (np.percentile(np.abs(x), pct) or eps)
        return np.tanh(x / (sc + eps))

    # de-glitch the optical flow first: clip rare huge spikes (scene cuts / tracking pops)
    # to a robust bound so nothing can produce a jerk downstream.
    def deglitch(x):
        m = (np.median(np.abs(x)) or eps)
        return np.clip(x, -6.0 * m, 6.0 * m)
    tx, ty, rot, zoom = deglitch(tx), deglitch(ty), deglitch(rot), deglitch(zoom)

    tt = np.arange(n) / fps
    speed = smooth(np.abs(zoom) * 3 + np.abs(tx) + np.abs(ty), 0.4)
    speed_n = np.clip(speed / (np.percentile(speed, 90) or eps), 0, 1.5)

    # ===== EACH AXIS = ONE CLEAN, SMOOTH SIGNAL, WELL SYNCED =====

    # TURN: horizontal camera motion -> lean the whole car (yaw + roll + sway) + a slide.
    # Smoothed just enough to be smooth but still start as the turn starts.
    turn = smooth(tx, 0.30)
    T  = shape(turn, 82)                         # proportional: gentle turns register, strong turns near limit
    yaw   = drift_gain * 0.80 * T
    roll  = drift_gain * 0.75 * T
    sway  = drift_gain * 0.62 * T
    traction = drift_gain * 0.80 * shape(turn, 90)   # the harder-committed part = slide

    # SLOPE: vertical camera drift -> sustained pitch (uphill / downhill), obvious + held.
    pitch = 0.85 * shape(smooth(ty, 0.6), 80)

    # SURGE: forward acceleration / braking -> smooth push, no shove-shock.
    facc = smooth(np.gradient(smooth(zoom, 0.3)), 0.25)
    surge = boost_gain * 0.72 * shape(facc, 82)

    # HEAVE: vertical swell (crests / dips / bumps) rendered as a SMOOTH rise-fall, not a jolt.
    heave = jump_gain * 0.55 * shape(smooth(np.gradient(ty), 0.20), 82)

    # soft roll texture from image tilt (gentle, never a shock)
    roll += bump_gain * 0.15 * shape(smooth(rot, 0.25), 85)

    # ALWAYS-MOVING floor: faint continuous multi-sine per axis (never dead, never random).
    def idle(f1, a1, f2, a2, ph):
        return a1 * np.sin(2 * np.pi * f1 * tt) + a2 * np.sin(2 * np.pi * f2 * tt + ph)
    live = 0.5 + 0.5 * np.clip(speed_n, 0, 1)
    surge += live * idle(0.11, 0.09, 0.19, 0.05, 0.7)
    sway  += live * idle(0.09, 0.11, 0.17, 0.06, 1.9)
    heave += live * idle(0.13, 0.09, 0.23, 0.05, 0.3)
    roll  += live * idle(0.08, 0.06, 0.15, 0.04, 2.7)
    pitch += live * idle(0.07, 0.05, 0.12, 0.03, 1.1)
    yaw   += live * idle(0.10, 0.05, 0.16, 0.03, 0.5)

    # ---- FINAL SMOOTHING PASS: guarantee smooth cruising, kill any single-frame shock
    # (zero-phase, ~0.13s, so it stays synced but nothing can jerk) ----
    surge = smooth(surge, 0.16); sway = smooth(sway, 0.16); heave = smooth(heave, 0.16)
    roll  = smooth(roll, 0.16);  pitch = smooth(pitch, 0.16); yaw = smooth(yaw, 0.16)
    traction = smooth(traction, 0.16)

    # ---- finish: scale, soft-limit, clamp ----
    def finish(x, lim):
        return np.clip(x * intensity, -1.0, 1.0) * lim

    return {
        "surge": finish(surge, LIMITS["surge"]),
        "sway":  finish(sway,  LIMITS["sway"]),
        "heave": finish(heave, LIMITS["heave"]),
        "roll":  finish(roll,  LIMITS["roll"]),
        "pitch": finish(pitch, LIMITS["pitch"]),
        "yaw":   finish(yaw,   LIMITS["yaw"]),
        "traction": np.clip(traction * intensity, -1.0, 1.0),   # normalized -1..1
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", default=None)
    ap.add_argument("--intensity", type=float, default=1.05)   # events reach the rails, base stays calm
    ap.add_argument("--bump-gain", type=float, default=0.4)     # Disney/Universal: very few sharp jolts
    ap.add_argument("--boost-gain", type=float, default=1.2)    # launches = a real surge
    ap.add_argument("--drift-gain", type=float, default=1.25)   # sweeping lean + yaw + traction in corners
    ap.add_argument("--jump-gain", type=float, default=1.2)     # drops = pitch over the edge + heave
    ap.add_argument("--rumble-gain", type=float, default=0.8)   # firm landing shake (not constant rumble)
    ap.add_argument("--max-seconds", type=float, default=None)
    ap.add_argument("--proc-width", type=int, default=480)
    args = ap.parse_args()
    out = args.out or (args.video.rsplit(".", 1)[0] + "-motion.csv")

    print(f"Analyzing {args.video} ...")
    fps, tx, ty, rot, zoom, bright = estimate_motion(args.video, args.proc_width, args.max_seconds)
    cues = build_cues(fps, tx, ty, rot, zoom, bright, args.intensity,
                      args.bump_gain, args.boost_gain,
                      args.drift_gain, args.jump_gain, args.rumble_gain)
    n = len(cues["surge"])
    t = np.arange(n) / fps

    cols = ["surge", "sway", "heave", "roll", "pitch", "yaw", "traction"]
    units = {"surge": "mm", "sway": "mm", "heave": "mm", "roll": "deg",
             "pitch": "deg", "yaw": "deg", "traction": ""}
    plim = {**LIMITS, "traction": 1.0}
    hdr = {"traction": "traction"}                 # traction has no unit suffix
    with open(out, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["time_s"] + [hdr.get(c, f"{c}_{units[c]}") for c in cols])
        for i in range(n):
            wr.writerow([f"{t[i]:.3f}"] + [f"{cues[c][i]:.3f}" for c in cols])
    print(f"\nWrote {out}  ({n} rows @ {fps:.1f} fps)")

    for c in cols:
        x = cues[c]
        print(f"  {c:8s} peak +-{np.max(np.abs(x)):6.1f}{units[c]:3s}  rms {np.sqrt(np.mean(x**2)):5.2f}{units[c]}")

    png = out.rsplit(".", 1)[0] + "-preview.png"
    fig, ax = plt.subplots(len(cols), 1, figsize=(12, 12), sharex=True)
    for a, c in zip(ax, cols):
        lim = plim[c]
        a.plot(t, cues[c], lw=0.7)
        a.axhline(lim, color="r", ls=":", lw=0.6); a.axhline(-lim, color="r", ls=":", lw=0.6)
        a.set_ylabel(f"{c} ({units[c]})"); a.grid(alpha=0.3)
    ax[-1].set_xlabel("time (s)")
    fig.suptitle("Cinematic 6-DOF + traction motion cues (red = rig limit)")
    fig.tight_layout()
    fig.savefig(png, dpi=90)
    print(f"Wrote {png}")


if __name__ == "__main__":
    main()
