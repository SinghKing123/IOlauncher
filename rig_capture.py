"""RIG CAPTURE: record how the H6 REALLY moves during a ride, once, with a Quest controller strapped
to the seat frame - then every later ride replays that exact rotation to keep the VR world still
relative to you (no controller needed, no guessing about SRS smoothing / limits / lag).

The page streams the controller's rotation (relative to the level rig at ride start) against the
VIDEO time. Saved per ride:
  rides/<key>/rig_pose.csv   time_s,qx,qy,qz,qw   (tracking-space quaternion, rest = identity)
  rides/<key>/rig_pose.json  {motion_md5, intensity, date, samples, seconds}
A capture is only used while the ride's motion + launcher intensity are the same as when captured."""
import csv, hashlib, json, os, threading, time

_lock = threading.Lock()
_cap = {"on": False, "ride": "", "hand": "", "rows": [], "saved": "", "t_last": 0.0}


def _md5(path):
    try:
        with open(path, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    except Exception:
        return ""


def start(ride, hand):
    with _lock:
        _cap.update(on=True, ride=ride, hand=hand, rows=[], saved="", t_last=0.0)


def cancel():
    with _lock:
        _cap.update(on=False, rows=[])


def state():
    with _lock:
        rows = _cap["rows"]
        secs = (rows[-1][0] - rows[0][0]) if len(rows) > 1 else 0.0
        return {"on": _cap["on"], "ride": _cap["ride"], "hand": _cap["hand"], "n": len(rows),
                "secs": secs, "saved": _cap["saved"], "fresh": time.perf_counter() - _cap["t_last"] < 1.0}


def add(data):
    """data = 't,qx,qy,qz,qw;t,qx,...' from the page"""
    out = []
    for item in data.split(";"):
        p = item.split(",")
        if len(p) == 5:
            try:
                out.append(tuple(float(v) for v in p))
            except Exception:
                pass
    with _lock:
        if _cap["on"]:
            _cap["rows"].extend(out); _cap["t_last"] = time.perf_counter()


def finish(rides_dir, intensity, dbg=""):
    """save the capture (keeps it sorted by video time, drops duplicates); returns the message"""
    with _lock:
        if not _cap["on"]:
            return ""
        ride, rows = _cap["ride"], sorted(_cap["rows"], key=lambda r: r[0])
        _cap["on"] = False
    clean = []
    for r in rows:
        if not clean or r[0] > clean[-1][0] + 1e-4:
            clean.append(r)
    if len(clean) < 30:
        msg = explain(len(clean), dbg)
        with _lock:
            _cap["saved"] = msg
        return msg
    clean = smooth(clean)
    d = os.path.join(rides_dir, ride)
    with open(os.path.join(d, "rig_pose.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["time_s", "qx", "qy", "qz", "qw"])
        for r in clean:
            w.writerow(["%.4f" % r[0]] + ["%.6f" % v for v in r[1:]])
    cfg = {}
    try:
        cfg = json.load(open(os.path.join(d, "config.json"), encoding="utf-8"))
    except Exception:
        pass
    meta = {"motion_md5": _md5(os.path.join(d, cfg.get("motion", "motion.csv"))), "intensity": intensity,
            "date": time.strftime("%Y-%m-%d %H:%M"), "samples": len(clean),
            "seconds": round(clean[-1][0] - clean[0][0], 1), "frame": "rig"}
    json.dump(meta, open(os.path.join(d, "rig_pose.json"), "w"), indent=2)
    msg = "SAVED: %d samples, %.0fs of real rig motion for this ride." % (len(clean), meta["seconds"])
    with _lock:
        _cap["saved"] = msg
    print("[rig capture]", ride, msg)
    return msg


SMOOTH_HZ = 4.0      # the H6 moves well below this; controller wobble / tracking noise sits above it


def smooth(rows, hz=SMOOTH_HZ):
    """zero-phase low-pass of the rotation (no time shift): resample to a steady 100 Hz, keep the
    quaternion sign continuous, Butterworth forward+backward, renormalise, sample back"""
    try:
        import numpy as np
        from scipy.signal import butter, filtfilt
    except Exception:
        return rows
    a = np.array(rows, float)
    if len(a) < 50:
        return rows
    t, q = a[:, 0], a[:, 1:5].copy()
    for i in range(1, len(q)):                      # q and -q are the same rotation: keep them continuous
        if np.dot(q[i], q[i - 1]) < 0:
            q[i] = -q[i]
    tg = np.arange(t[0], t[-1], 0.01)
    if len(tg) < 50:
        return rows
    qg = np.stack([np.interp(tg, t, q[:, k]) for k in range(4)], 1)
    b, aa = butter(2, hz / 50.0)
    qf = filtfilt(b, aa, qg, axis=0)
    qf /= np.linalg.norm(qf, axis=1, keepdims=True)
    qo = np.stack([np.interp(t, tg, qf[:, k]) for k in range(4)], 1)
    qo /= np.linalg.norm(qo, axis=1, keepdims=True)
    return [tuple([float(t[i])] + [float(v) for v in qo[i]]) for i in range(len(t))]


def explain(n, dbg):
    """turn the headset's report into a plain reason"""
    d = dict(kv.split("=", 1) for kv in (dbg or "").split() if "=" in kv)
    if not dbg:
        return ("Not saved - the VR page never reported in. It was probably an OLD ride window: close every "
                "ride window, then press Start capture run again.")
    if d.get("vr") != "1":
        return "Not saved - the page wasn't in VR. Enter VR in the headset before pressing START."
    want, seen = d.get("want", "none"), d.get("seen", "nothing")
    if want == "none":
        return "Not saved - the page didn't know which controller is strapped on. Press Start capture run again."
    if want not in seen:
        return ("Not saved - the headset did not see the %s controller (it saw: %s). Wake it up (press a button "
                "once before strapping), check its battery, and make sure it's paired." % (want.upper(), seen))
    return "Not saved - only %d samples (%s)." % (n, dbg)


def check(rides_dir, ride, intensity):
    """is there a usable capture for this ride?  -> (ok, text)"""
    d = os.path.join(rides_dir, ride)
    mp = os.path.join(d, "rig_pose.json")
    if not (os.path.exists(mp) and os.path.exists(os.path.join(d, "rig_pose.csv"))):
        return False, "no capture yet"
    try:
        meta = json.load(open(mp))
        cfg = json.load(open(os.path.join(d, "config.json"), encoding="utf-8"))
    except Exception:
        return False, "capture unreadable"
    if meta.get("frame") != "rig":
        return False, "old format - please capture again"
    if meta.get("motion_md5") != _md5(os.path.join(d, cfg.get("motion", "motion.csv"))):
        return False, "out of date - the ride's motion changed since %s" % meta.get("date", "?")
    if meta.get("intensity") != intensity:
        return False, "out of date - intensity was %s, now %s" % (meta.get("intensity"), intensity)
    return True, "captured %s (%ss)" % (meta.get("date", "?"), meta.get("seconds", "?"))


def delete(rides_dir, ride):
    for n in ("rig_pose.csv", "rig_pose.json"):
        p = os.path.join(rides_dir, ride, n)
        if os.path.exists(p):
            os.remove(p)
