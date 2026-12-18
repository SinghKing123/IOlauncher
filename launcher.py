"""
launcher.py  -  IOlauncher web server + motion engine.

One shortcut opens a menu where you pick a ride,
then it plays that ride on a giant curved VR screen AND streams its EXTREME 6-DOF
motion to Sim Racing Studio (SRS), in sync.

FLOW
  1. Double-click IOlauncher.bat. Browser opens the menu; a small control
     window opens on your PC.
  2. Pick a ride (in the browser menu, or with the Load buttons in the PC window).
  3. Click the VR goggles button on the page, put the headset on -> idle screen shows.
  4. Press START in the PC window. Video + motion start together, in sync.
  5. Press Space (or RE-CENTRE) to reset the forward view (MSFS-VR style).
  6. TEST MOTION gently rocks the rig so you can confirm SRS is receiving and
     dial in the SRS gains before a full ride.

CONFIG
  PORT_WEB 8080 . Sim Racing Studio (SRS) API: 127.0.0.1:33001 .
  Motion is sent as the official SRS telemetry packet (236 bytes, default
  struct alignment). SRS already knows the H6 (motor mapping + safety limits),
  so it turns this telemetry into motion for us. Just have SRS running.
Each ride is a folder under rides/ with a config.json, video, and motion.csv.
"""
import http.server
import socketserver
import subprocess
import threading
import socket
import struct
import csv
import time
import os
import sys
import json
import math
import webbrowser
from ctypes import Structure, c_char, c_uint, c_int, c_float

if getattr(sys, "frozen", False):                      # running as a bundled .exe
    HERE   = os.path.dirname(sys.executable)
else:
    HERE   = os.path.dirname(os.path.abspath(__file__))
import settings
RIDES_DIR  = os.path.join(HERE, "rides")
PORT_WEB   = settings.WEB_PORT

# ---- Sim Racing Studio (SRS) developer API ----------------------------------
# SRS listens for telemetry on this port (changeable in SRS's config.ini).
# SRS applies its own H6 motion profile, so we feed it game-style telemetry:
#   orientation (pitch/roll/yaw in degrees) + accelerations (surge/sway/heave in G).
SRS_HOST = settings.SRS_HOST
SRS_PORT = settings.SRS_PORT
SRS_API_VERSION = 102

# How our generated motion maps into SRS telemetry.
# These are cranked for a VERY intense ride. SRS's own per-axis gain is the final
# amplifier, so turn SRS gains up too. Lower these if it ever feels too violent.
MM_FULLSCALE      = 120.0   # the generator's translational limit (mm)
ACCEL_FULLSCALE_G = 5.0     # 120 mm -> 5.0. SRS "Max Telemetry" = the value that means FULL travel,
                            # so set SRS Max Telemetry for sway / surge accel / surge decel / heave
                            # to 5: our full cue = the rig's full travel, never beyond it (going far
                            # beyond it, e.g. 9-10 vs 1-8, looked like a CRASH to SRS and cut motion).
G_MAX             = 5.0     # hard cap, = SRS Max Telemetry
DEG_SCALE         = 1.0     # roll/pitch degrees sent ~ as-is (H6 useful tilt is about +-15 deg)

# YAW and TRACTION LOSS are now SEPARATE (SRS has both effects enabled on this H6):
#   yaw     -> the `yaw` degrees field (SRS Yaw effect)
#   traction-> `lateral_velocity` (SRS Traction Loss effect). Range confirmed +-10.
# The motion CSV carries an optional normalized `traction` column (-1..1); if absent it is 0.
TRACTION_MAX      = 10.0    # lateral_velocity full-scale (confirmed SRS traction-loss range)

# ---- SURGE via SPEED (fix: our surge was leaking into SRS's pitch tilt) ----------------
# SRS is a racing tool: its *Surge* effect (accel/braking) is driven by CHANGES IN SPEED,
# which is what the SRS surge test slider drives. We used to send a CONSTANT speed (100),
# so SRS's Surge never fired and the raw longitudinal G we sent got turned into a PITCH
# tilt by SRS's G-force effect. Fix: build a speed profile whose acceleration == our surge
# cue, and (by default) stop sending the raw longitudinal G so it can't tilt pitch.
SURGE_VIA_ACCEL   = True    # SRS docs: Surge comes ONLY from longitudinal_acceleration (speed = wind)   # False = drive SRS Surge through SPEED (recommended). If your
                            #         SRS Surge is set to read telemetry G instead, set True.
ENGINE_IDLE_RPM   = 80.0    # SRS Engine effect ~1% of max_rpm (8000) the whole ride; config 'haptics' push it to 100%
SPEED_BASE        = 90.0    # baseline "speed" so SRS effects run
SURGE_SPEED_GAIN  = 1.1     # surge cue (mm) -> speed rate; tune up/down for stronger surge
SPEED_DECAY       = 0.90    # leaky integrator so speed self-centres (no drift)

# Motion runs this many seconds AHEAD of the video, a small lead to cancel SRS/hardware
# latency (kept small now that motion follows the video's real playback time).
MOTION_LEAD_S     = 0.10


class SRSPacket(Structure):
    # Must match SimRacingStudio's official api packet (default alignment = 236 bytes).
    _fields_ = [("api_mode", c_char * 3), ("version", c_uint),
                ("game", c_char * 50), ("vehicle_name", c_char * 50),
                ("location", c_char * 50),
                ("speed", c_float), ("rpm", c_float), ("max_rpm", c_float),
                ("gear", c_int),
                ("pitch", c_float), ("roll", c_float), ("yaw", c_float),
                ("lateral_velocity", c_float),
                ("lateral_acceleration", c_float),      # sway
                ("vertical_acceleration", c_float),     # heave
                ("longitudinal_acceleration", c_float), # surge
                ("susp_fl", c_float), ("susp_fr", c_float),
                ("susp_rl", c_float), ("susp_rr", c_float),
                ("terr_fl", c_uint), ("terr_fr", c_uint),
                ("terr_rl", c_uint), ("terr_rr", c_uint)]


# ---- MATCH SRS EXACTLY -------------------------------------------------------------------
# SRS "Max Telemetry" = the value that means FULL rig travel on that effect. We read the user's
# own values from SRS (profile.db, read-only) and scale so OUR full motion = THEIR full travel:
# full range, never pinned against the end stops, never crash-sized spikes.
OUR_FULL = {"pitch": 16.0, "roll": 17.0, "yaw": 10.0, "sway": MM_FULLSCALE, "heave": MM_FULLSCALE,
            "surge": MM_FULLSCALE}
# What we SEND at full motion, fitted to the user's own SRS profile (Max Telemetry pitch/roll/
# yaw/heave 1, surge/sway 3; they found 100% of that far too small, and SRS keeps scaling above
# Max Telemetry). Full motion = ~4-5x their "1" on rotations/heave, 2x on surge/sway: big, but
# not the 16x that pinned the rig at its end stops. Fixed numbers (never auto-follow SRS).
SRS_FULL = {"pitch": 5.0, "roll": 5.0, "yaw": 4.0, "sway": 6.0, "heave": 4.0, "surge": 6.0,
            "traction": 1.0}
SRS_PROFILE_DB = os.path.join(os.path.expanduser("~"), "OneDrive", "Documents", "SimRacingStudio 2.0", "profile.db")


def load_srs_full(vehicle="VR Ride"):
    """read |Max Telemetry| per effect from SRS (vehicle override first, then the api profile)"""
    try:
        import sqlite3, pickle
        dbp = SRS_PROFILE_DB if os.path.exists(SRS_PROFILE_DB) else \
            os.path.join(os.path.expanduser("~"), "Documents", "SimRacingStudio 2.0", "profile.db")
        c = sqlite3.connect("file:" + dbp + "?mode=ro", uri=True)
        d = pickle.loads(c.execute("select value from unnamed where key='api'").fetchone()[0]); c.close()
        m = dict(d.get("max_telemetry_vars", {}))
        m.update(d.get("vehicles", {}).get(vehicle, {}).get("max_telemetry_vars", {}))
        pick = {"pitch": "pitch", "roll": "roll", "yaw": "yaw", "sway": "sway", "heave": "heave",
                "surge": "surge_acceleration", "traction": "traction_loss"}
        # REPORT ONLY. We do NOT follow SRS any more: auto-matching cancelled every change the user
        # made to Max Telemetry, which made SRS behave "randomly". Fixed contract instead:
        #   our full motion = pitch 16, roll 17, yaw 10 (deg) / sway, surge, heave 5 / traction 1
        # so SRS Max Telemetry works as documented: LOWER value = MORE movement.
        print("[srs] SRS Max Telemetry (for reference):",
              {k: abs(float(m.get(sk, 0) or 0)) for k, sk in pick.items()}, "| we send full =", SRS_FULL)
    except Exception as e:
        print("[srs] could not read SRS settings, using defaults:", e)
    return SRS_FULL


# INTENSITY: boosts small/medium moves toward full travel while rounding off smoothly at the
# top (tanh curve), so it gets much stronger WITHOUT pinning against the end stops.
INTENSITY_LEVELS = {"Mild": 1.0, "Medium": 1.8, "Strong": 2.6, "Max": 3.5}
INTENSITY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "intensity.txt")


def get_intensity():
    return "Max"                      # intensity is no longer a setting: always Max


def set_intensity(name):
    _INT["g"] = INTENSITY_LEVELS["Max"]


_INT = {"g": INTENSITY_LEVELS[get_intensity()]}


def _scale(axis, v):
    full = SRS_FULL[axis]
    u = max(-1.5, min(1.5, v / OUR_FULL[axis]))
    g = _INT["g"]
    y = u if g <= 1.0 else math.tanh(g * u) / math.tanh(g)
    return max(-full, min(full, y * full))


def _g(mm, axis="surge"):
    """map a translational channel (mm) to SRS telemetry: our full scale -> SRS full travel"""
    return _scale(axis, mm)


def _srs_packet(surge, sway, heave, roll, pitch, yaw, traction=0.0, title="VR Ride",
                game="VR Ride", speed=None, rpm=None):
    p = SRSPacket()
    p.api_mode = b"api"
    p.version  = SRS_API_VERSION
    # `game` is the SRS profile selector. Default "VR Ride" = the one shared profile.
    # A ride can set "srs_game" in its config.json to auto-switch SRS to a dedicated
    # profile (SRS loads the profile whose game name matches). Unknown -> SRS won't move,
    # so only set srs_game once that profile exists in SRS.
    p.game     = (game or "VR Ride").encode("utf-8")[:49]
    p.vehicle_name = title.encode("utf-8")[:49]
    p.location = b"VR"
    # speed carries the SURGE (its acceleration = our surge cue) so SRS's Surge effect fires
    p.speed   = speed if speed is not None else (SPEED_BASE + surge * 0.2)
    p.rpm     = ENGINE_IDLE_RPM if rpm is None else max(0.0, min(8000.0, rpm))
    p.max_rpm = 8000.0
    p.gear    = 3
    p.pitch = _scale("pitch", pitch)
    p.roll  = _scale("roll", roll)
    p.yaw   = _scale("yaw", yaw)                                 # SRS Yaw effect
    tfull = SRS_FULL["traction"]                                 # traction 0.1 = full slide
    p.lateral_velocity          = max(-tfull, min(tfull, traction * 10.0 * tfull))  # Traction Loss
    p.lateral_acceleration      = _g(sway, "sway")
    p.vertical_acceleration     = _g(heave, "heave")
    # only send raw longitudinal G if configured to; otherwise 0 so SRS can't tilt it to pitch
    p.longitudinal_acceleration = _g(surge, "surge") if SURGE_VIA_ACCEL else 0.0
    return bytes(p)

# axis -> possible CSV column names (so both the new 6-DOF and old 3-DOF CSVs work)
AXES = ["surge", "sway", "heave", "roll", "pitch", "yaw", "traction"]
COLS = {"surge": ["surge_mm", "surge"], "sway": ["sway_mm", "sway"],
        "heave": ["heave_mm", "heave"], "roll": ["roll_deg", "roll"],
        "pitch": ["pitch_deg", "pitch"], "yaw": ["yaw_deg", "yaw"],
        "traction": ["traction", "traction_norm"]}   # optional; -1..1, 0 if absent

_state = {"ride": "", "go": False, "recenter": 0, "estop": 0, "tracker": ""}

# RIG TRACKER: "" = off, "left"/"right" = that Quest controller is strapped to the moving
# platform, so the ride page can move the ride vehicle with the H6's REAL motion.
TRACKER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tracker.txt")
try:
    _state["tracker"] = open(TRACKER_FILE).read().strip() if os.path.exists(TRACKER_FILE) else ""
except Exception:
    pass


def set_tracker(hand):
    hand = hand if hand in ("left", "right") else ""
    with _lock:
        _state["tracker"] = hand
    try:
        with open(TRACKER_FILE, "w") as f:
            f.write(hand)
    except Exception:
        pass
    return hand
_lock = threading.Lock()
_motion_gen = 0
_test = {"on": False}
# latest video playback time reported by the browser, for exact motion<->video sync
_vtime = {"t": 0.0, "recv": 0.0}
_vrlog = []                 # WebXR diagnostic history from the ride page


def list_rides():
    out = []
    if os.path.isdir(RIDES_DIR):
        for key in sorted(os.listdir(RIDES_DIR)):
            cfgp = os.path.join(RIDES_DIR, key, "config.json")
            if os.path.isfile(cfgp):
                try:
                    c = json.load(open(cfgp, encoding="utf-8"))
                except Exception:
                    continue
                out.append({"key": key, "title": c.get("title", key), "icon": c.get("icon", "")})
    return out


def _load_motion(key):
    cfgp = os.path.join(RIDES_DIR, key, "config.json")
    c = json.load(open(cfgp, encoding="utf-8"))
    path = os.path.join(RIDES_DIR, key, c.get("motion", "motion.csv"))
    rows = []
    with open(path, newline="") as f:
        rd = csv.DictReader(f)
        headers = rd.fieldnames or []
        pick = {}
        for ax in AXES:
            pick[ax] = next((h for h in COLS[ax] if h in headers), None)
        for r in rd:
            row = {"time_s": float(r["time_s"])}
            for ax in AXES:
                row[ax] = float(r[pick[ax]]) if pick[ax] else 0.0
            rows.append(row)
    return rows


# ---- RIDE & RECORD: your controller drives the H6 LIVE while you ride, and is recorded ----
# source() (set by the app) returns {dof: value in mm/deg} for the axes you bound; those axes
# replace the ride's motion live, the rest keep playing motion.csv. Every frame is recorded
# against the VIDEO clock, so the take lines up with the picture when saved.
_perform = {"on": False, "ride": "", "source": None, "take": [], "done": False, "active": False,
            "base": None}
DRAFT_NAME = "motion_draft.csv"


def _load_rows(path):
    """csv -> (times list, list of row dicts keyed surge..traction)"""
    rows = []
    with open(path, newline="") as f:
        rd = csv.DictReader(f)
        for r in rd:
            row = {"time_s": float(r["time_s"])}
            for ax in AXES:
                h = next((c for c in COLS[ax] if c in r), None)
                row[ax] = float(r[h]) if h else 0.0
            rows.append(row)
    return [r["time_s"] for r in rows], rows
_live_pose = {"t": 0.0, "pose": None}
_page = {"ready": False, "invr": False, "started": False, "t": 0.0}   # what the VR page reports


def set_perform(on, ride="", source=None, play_draft=False):
    """AI motion is MUTED while recording: the rig only moves with your stick (plus, if
    play_draft, the passes you already kept in the draft)."""
    base = None
    if on and play_draft:
        p = os.path.join(RIDES_DIR, ride, DRAFT_NAME)
        if os.path.exists(p):
            try:
                base = _load_rows(p)
            except Exception:
                base = None
    with _lock:
        _perform.update(on=bool(on), ride=ride or "", source=source, take=[], done=False,
                        active=False, base=base)
    print("[perform] " + (("ON for " + ride) if on else "off"))


def ensure_draft(key):
    """the draft starts EMPTY (all axes zero) on the ride's timeline"""
    p = os.path.join(RIDES_DIR, key, DRAFT_NAME)
    if not os.path.exists(p):
        src = os.path.join(RIDES_DIR, key, "motion.csv")
        with open(src, newline="") as f:
            rd = csv.reader(f); next(rd)
            times = [r[0] for r in rd if r]
        with open(p, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time_s", "surge_mm", "sway_mm", "heave_mm", "roll_deg", "pitch_deg", "yaw_deg", "traction"])
            for tt in times:
                w.writerow([tt, "0.000", "0.000", "0.000", "0.000", "0.000", "0.000", "0.000"])
    return p


def send_draft_to_ride(key):
    """the draft becomes the ride's motion (old motion backed up; undo restores it)"""
    import shutil as _sh
    d = ensure_draft(key)
    m = os.path.join(RIDES_DIR, key, "motion.csv")
    bak = "motion_before_send_" + time.strftime("%Y%m%d_%H%M%S") + ".csv"
    _sh.copy2(m, os.path.join(RIDES_DIR, key, bak))
    _sh.copy2(d, m)
    with open(os.path.join(RIDES_DIR, key, "last_send_backup.txt"), "w") as f:
        f.write(bak)
    print("[perform] draft sent to " + key + " (backup " + bak + ")")
    return bak


def undo_send(key):
    import shutil as _sh
    p = os.path.join(RIDES_DIR, key, "last_send_backup.txt")
    if not os.path.exists(p):
        return None
    bak = open(p).read().strip()
    src = os.path.join(RIDES_DIR, key, bak)
    if not os.path.exists(src):
        return None
    _sh.copy2(src, os.path.join(RIDES_DIR, key, "motion.csv"))
    os.remove(p)
    print("[perform] undo send: " + key + " restored from " + bak)
    return bak


def save_take(key, take, smooth_hz=4.0, target="motion.csv", backup=True):
    """merge a recorded take into rides/<key>/motion.csv (bound axes only, over the recorded
    span). The old file is backed up first. Returns (backup_name, axes, seconds)."""
    import numpy as _np
    path = ensure_draft(key) if target == DRAFT_NAME else os.path.join(RIDES_DIR, key, target)
    with open(path, newline="") as f:
        rd = csv.reader(f)
        header = next(rd)
        rows = [list(map(float, r)) for r in rd if r]
    data = _np.array(rows)
    t = data[:, 0]
    take = sorted(take, key=lambda x: x[0])
    tt = _np.array([x[0] for x in take])
    keep = _np.concatenate([[True], _np.diff(tt) > 1e-4])
    take = [x for x, k in zip(take, keep) if k]
    tt = tt[keep]
    axes = sorted({d for _, vals in take for d in vals})
    col = {h.split("_")[0]: i for i, h in enumerate(header)}
    m = (t >= tt.min()) & (t <= tt.max())
    for d in axes:
        if d not in col:
            continue
        vv = _np.array([vals.get(d, _np.nan) for _, vals in take], float)
        ok = ~_np.isnan(vv)
        y = _np.interp(t[m], tt[ok], vv[ok])
        if smooth_hz and len(y) > 12:                      # take the stick jitter out
            k = max(1, int(30 / smooth_hz / 2))
            w = _np.ones(2 * k + 1) / (2 * k + 1)
            y = _np.convolve(_np.pad(y, k, mode="edge"), w, mode="valid")
        data[m, col[d]] = y
    stamp = time.strftime("%Y%m%d_%H%M%S")
    bak = ("motion_before_take_" + stamp + ".csv") if backup else ""
    if backup:
        os.replace(path, os.path.join(RIDES_DIR, key, bak))
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in data:
            w.writerow(["%.3f" % r[0]] + ["%.3f" % v for v in r[1:]])
    print("[perform] take saved into %s: axes %s, %.1fs (backup %s)" % (key, axes, tt.max() - tt.min(), bak))
    return bak, axes, float(tt.max() - tt.min())


# ---- VR CAR MATCH: how far the in-VR vehicle moves for the rig's motion -------------------
# The page drives the car with the SAME signal the rig gets (as a fraction of what we send at
# full). VCAL_FILE stores, per axis, how many degrees / mm the car moves at fraction 1 so the
# dashboard looks glued to you. Calibrated in the headset with the joystick (start_vcal).
VCAL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vehicle_calib.json")
VCAL_ORDER = ["pitch", "roll", "heave", "surge", "sway", "yaw"]
VCAL_DEFAULT = {"gain": {"pitch": 12.0, "roll": 12.0, "yaw": 6.0, "heave": 50.0, "surge": 50.0, "sway": 50.0},
                "inv": {k: False for k in VCAL_ORDER}, "lag": 0.15}
# AUTOMATIC: while you sit still in the headset, the page measures how far / which way / how
# late your head actually moved for each axis and posts it to /__vcal_result.
_vcal = {"on": False, "i": 0, "t0": 0.0, "A": 0.7, "f": 0.3, "cal": None, "lags": [], "report": []}


def load_vcal():
    try:
        d = json.load(open(VCAL_FILE))
        out = {"gain": dict(VCAL_DEFAULT["gain"]), "inv": dict(VCAL_DEFAULT["inv"]),
               "lag": float(d.get("lag", VCAL_DEFAULT["lag"]))}
        out["gain"].update(d.get("gain", {})); out["inv"].update(d.get("inv", {}))
        return out
    except Exception:
        return {"gain": dict(VCAL_DEFAULT["gain"]), "inv": dict(VCAL_DEFAULT["inv"]), "lag": VCAL_DEFAULT["lag"]}


def save_vcal(cal):
    with open(VCAL_FILE, "w") as f:
        json.dump(cal, f, indent=2)


def _vcal_loop():
    """rock the rig on ONE axis (slow sine at fraction A of full) while you match the car"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dst = (SRS_HOST, SRS_PORT)
    field = {"pitch": "pitch", "roll": "roll", "yaw": "yaw", "heave": "vertical_acceleration",
             "sway": "lateral_acceleration", "surge": "longitudinal_acceleration"}
    while _vcal["on"]:
        ax = VCAL_ORDER[min(_vcal["i"], len(VCAL_ORDER) - 1)]
        frac = _vcal["A"] * math.sin(2 * math.pi * _vcal["f"] * (time.time() - _vcal["t0"]))
        p = SRSPacket.from_buffer_copy(_srs_packet(0, 0, 0, 0, 0, 0, 0.0, "VR Ride", "VR Ride", speed=SPEED_BASE))
        setattr(p, field[ax], frac * SRS_FULL[ax])
        sock.sendto(bytes(p), dst)
        time.sleep(1 / 60.0)
    _settle_rig()


def start_vcal():
    global _motion_gen
    with _lock:
        _motion_gen += 1                                   # no ride motion while calibrating
    _vcal.update(on=True, i=0, t0=time.time(), cal=load_vcal(), lags=[], report=[])
    threading.Thread(target=_vcal_loop, daemon=True).start()
    print("[vcal] started")


def vcal_next():
    """save this axis, go to the next; returns False when finished"""
    nxt = _vcal["i"] + 1
    if nxt >= len(VCAL_ORDER):                        # finished: stop FIRST (no index past the end)
        _vcal["on"] = False
        if _vcal["lags"]:
            ls = sorted(_vcal["lags"]); _vcal["cal"]["lag"] = float(ls[len(ls) // 2])
        save_vcal(_vcal["cal"])
        print("[vcal] saved", _vcal["cal"])
        return False
    _vcal["t0"] = time.time()
    _vcal["i"] = nxt
    return True


def vcal_result(axis, gain, inv, r, lag):
    """the page measured this axis on your head: store it and move on"""
    if not _vcal["on"] or VCAL_ORDER[_vcal["i"]] != axis:
        return False
    ok = r >= 0.5 and gain > 0.05
    if ok:
        _vcal["cal"]["gain"][axis] = round(float(gain), 2)
        _vcal["cal"]["inv"][axis] = bool(inv)
        _vcal["lags"].append(float(lag))
    _vcal["report"].append((axis, round(float(gain), 1), bool(inv), round(float(r), 2), round(float(lag), 2), ok))
    print("[vcal] %s: travel %.1f %s, r=%.2f, lag %.2fs -> %s" % (axis, gain, "flipped" if inv else "", r, lag,
                                                              "saved" if ok else "unclear, kept previous"))
    vcal_next()
    return True


def stop_vcal(save=False):
    if save and _vcal["cal"]:
        save_vcal(_vcal["cal"])
    _vcal["on"] = False


_streams = {"n": 0}          # ride streams sending right now (Live Test must never send at the same time)


def _stream_motion(my_gen, key):
    _streams["n"] += 1
    try:
        return _stream_motion_body(my_gen, key)
    finally:
        _streams["n"] -= 1


def stop_ride_stream():
    """stop any ride motion stream (used before Live Test takes the rig)"""
    global _motion_gen
    _test["on"] = False
    with _lock:
        _motion_gen += 1
        _state["go"] = False


def _stream_motion_body(my_gen, key):
    try:
        rows = _load_motion(key)
    except Exception as e:
        print(f"[motion] could not load motion for '{key}': {e} (video still plays).")
        return
    if not rows:
        print("[motion] empty motion - skipping.")
        return
    dur = rows[-1]["time_s"]
    title = key
    srs_game = "VR Ride"
    try:
        _c = json.load(open(os.path.join(RIDES_DIR, key, "config.json"),
                            encoding="utf-8"))
        title = _c.get("title", key)
        srs_game = _c.get("srs_game") or "VR Ride"   # per-ride SRS profile (auto-switch)
        haptics = list(_c.get("haptics") or [])
    except Exception:
        haptics = []
    # HAPTICS: config.json "haptics": [{"type": "engine", "at": 109, "dur": 2, "level": 1.0}]
    # engine = SRS Engine effect, driven by RPM (level 1 = max rpm). Times are video time.
    def _rpm_at(t):
        best = None
        for h in haptics:
            if h.get("type", "engine") != "engine":
                continue
            a, d = float(h.get("at", 0)), float(h.get("dur", 1))
            if a <= t <= a + d:
                ramp = min(1.0, (t - a) / 0.08, (a + d - t) / 0.15)      # instant hit, short tail
                lv = float(h.get("level", 1.0)) * max(0.0, ramp)
                r = ENGINE_IDLE_RPM + (8000.0 - ENGINE_IDLE_RPM) * lv
                best = r if best is None else max(best, r)
        return best
    import bisect
    times = [r["time_s"] for r in rows]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    dst = (SRS_HOST, SRS_PORT)
    load_srs_full()
    _INT["g"] = INTENSITY_LEVELS[get_intensity()]
    print(f"[motion] intensity {get_intensity()} (x{_INT['g']})")
    print(f"[motion] '{key}': following video time, {len(rows)} rows ({dur:.1f}s) -> SRS {SRS_HOST}:{SRS_PORT}")
    try:                                         # rides that skip an intro start their clock there
        st0 = float(json.load(open(os.path.join(RIDES_DIR, key, "config.json"), encoding="utf-8")).get("start_at", 0) or 0)
    except Exception:
        st0 = 0.0
    t0 = time.perf_counter() - st0
    vel = 0.0                                        # integrates surge -> speed for SRS Surge
    while my_gen == _motion_gen:
        with _lock:
            vt_t, vt_recv, vt_paused = _vtime["t"], _vtime["recv"], _vtime.get("paused", False)
        if vt_recv > 0.0:
            # follow the browser's video clock and KEEP RUNNING between reports (reports can be
            # late while in the headset); only hold still if the page says the video is paused.
            gap = time.perf_counter() - vt_recv
            vt = vt_t + (0.0 if vt_paused else min(8.0, gap))
            if gap > 1.0 and not getattr(_stream_motion, "_warned", False):
                print(f"[motion] video-time reports {gap:.1f}s late - carrying on with the clock")
                _stream_motion._warned = True
        else:
            vt = time.perf_counter() - t0          # fallback until the first report arrives
        vt += MOTION_LEAD_S                          # small lead for SRS/hardware latency
        if vt >= dur + 0.5:
            break
        if vt_recv > 0.0 and vt_paused and vt_t >= dur - 1.5:
            break                                    # the video reached its end and stopped there
        i = bisect.bisect_right(times, vt) - 1
        i = min(len(rows) - 1, max(0, i))
        r = rows[i]
        if i + 1 < len(rows):                        # blend between samples: no 30 Hz stair-steps
            r2 = rows[i + 1]; span = r2["time_s"] - r["time_s"]
            w = min(1.0, max(0.0, (vt - r["time_s"]) / span)) if span > 0 else 0.0
            r = {k: r[k] + (r2[k] - r[k]) * w for k in r}
        if _perform["on"] and _perform["ride"] == key and _perform["source"]:
            try:
                live = _perform["source"]()
            except Exception:
                live = None
            base = _perform.get("base")
            if base:                                  # your own earlier passes
                bt, brows = base
                bi = min(len(brows) - 1, max(0, bisect.bisect_right(bt, vt) - 1))
                r = dict(brows[bi])
            else:                                     # AI motion muted: only your stick moves it
                r = {k: (r[k] if k == "time_s" else 0.0) for k in r}
            if live:
                r = dict(r)
                r.update(live)
                _perform["active"] = True
                _perform["take"].append((vt - MOTION_LEAD_S, dict(live)))
            _live_pose["pose"] = {k: r[k] for k in ("surge", "sway", "heave", "roll", "pitch", "yaw")}
            _live_pose["t"] = time.perf_counter()
        vel = vel * SPEED_DECAY + r["surge"] * SURGE_SPEED_GAIN * (1 / 60.0)  # surge -> speed
        pkt = _srs_packet(r["surge"], r["sway"], r["heave"],
                          r["roll"], r["pitch"], r["yaw"], r["traction"], title, srs_game,
                          speed=SPEED_BASE + vel, rpm=_rpm_at(vt - MOTION_LEAD_S) if haptics else None)
        sock.sendto(pkt, dst)
        time.sleep(1 / 60.0)
    if _perform["on"] and _perform["ride"] == key and _perform["take"]:
        _perform["done"] = True                       # the app offers Save / Discard
    if my_gen != _motion_gen:
        print("[motion] superseded - stopping this stream.")
    else:
        print(f"[motion] '{key}' finished ({dur:.1f}s).")


def _test_loop():
    # GENTLE all-axis rock, so you can safely confirm the pipeline and dial SRS gains.
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    dst = (SRS_HOST, SRS_PORT)
    print(f"[test] TEST motion -> SRS {SRS_HOST}:{SRS_PORT}")
    t0 = time.perf_counter()
    vel = 0.0
    while _test["on"]:
        t = time.perf_counter() - t0
        surge = 40.0 * math.sin(2*math.pi*0.20*t)
        sway  = 40.0 * math.sin(2*math.pi*0.23*t)
        heave = 45.0 * math.sin(2*math.pi*0.35*t)
        roll  = 3.0  * math.sin(2*math.pi*0.25*t)
        pitch = 3.0  * math.sin(2*math.pi*0.16*t)
        yaw   = 3.0  * math.sin(2*math.pi*0.19*t)
        vel = vel * SPEED_DECAY + surge * SURGE_SPEED_GAIN * (1/50.0)   # surge -> speed
        sock.sendto(_srs_packet(surge, sway, heave, roll, pitch, yaw, 0.0, "TEST",
                                speed=SPEED_BASE + vel), dst)
        time.sleep(1/50.0)
    print("[test] TEST stopped.")


def toggle_test():
    if _test["on"]:
        _test["on"] = False
    else:
        _test["on"] = True
        threading.Thread(target=_test_loop, daemon=True).start()
    return _test["on"]


def _sonos_stop():
    try:
        import sonos_out
        if sonos_out.enabled():
            sonos_out.stop()
    except Exception as e:
        print("[sonos]", e)


def select_ride(key):
    with _lock:
        changed = _state["ride"] != (key or "") or _state["go"]
        _state["ride"] = key or ""
        _state["go"] = False
    if changed:
        _sonos_stop()
    print(f"[ride] selected: {key or '(menu)'}")


def trigger_start():
    with _lock:
        if not _state["ride"]:
            print("[ride] START ignored - no ride selected yet.")
            return
        _state["go"] = True
        ride = _state["ride"]
    print("[ride] START")
    try:
        import sonos_out
        if sonos_out.enabled():                      # ride sound on the Sonos (Wi-Fi), clock-synced
            sonos_out.start(ride, RIDES_DIR, PORT_WEB)
    except Exception as e:
        print("[sonos] could not start:", e)


# ---- VR CALIBRATION (set once, kept): where "straight ahead", eye height and seat position are ----
VR_CALIB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vr_calib.json")


def load_calib():
    try:
        return json.load(open(VR_CALIB_FILE))
    except Exception:
        return None


def _save_calib(c):
    c["v"] = int(c.get("v", 0)) + 1
    json.dump(c, open(VR_CALIB_FILE, "w"), indent=2)
    return c


def calib_set(yaw, x, y, z):
    """the page's view after 'Set forward' -> saved (eye height offset is kept from before)"""
    old = load_calib() or {}
    return _save_calib({"yaw": yaw, "x": x, "y": old.get("y", y), "z": z, "v": old.get("v", 0)})


def calib_nudge(what, d):
    import math
    c = load_calib()
    if not c:
        return None
    if what == "yaw":
        c["yaw"] += math.radians(d)
    elif what == "height":
        c["y"] += d
    elif what == "fwd":                                # along the way you face
        c["x"] += -math.sin(c["yaw"]) * d; c["z"] += -math.cos(c["yaw"]) * d
    return _save_calib(c)


def calib_clear():
    try:
        os.remove(VR_CALIB_FILE)
    except Exception:
        pass


def trigger_recenter():
    with _lock:
        _state["recenter"] += 1
    print("[ride] re-centre")


def _settle_rig():
    # Send neutral telemetry so SRS eases the rig back to centre after a stop.
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    dst = (SRS_HOST, SRS_PORT)
    pkt = _srs_packet(0, 0, 0, 0, 0, 0, 0.0, "STOP")
    for _ in range(40):
        sock.sendto(pkt, dst)
        time.sleep(1 / 60.0)


def emergency_stop():
    # Software E-STOP: kill motion + video now, then level the rig.
    global _motion_gen
    _test["on"] = False
    with _lock:
        _motion_gen += 1            # supersede any running ride stream
        _state["go"] = False
        _state["estop"] += 1        # browser sees this and halts the video
    threading.Thread(target=_settle_rig, daemon=True).start()
    _sonos_stop()
    print("[ESTOP] EMERGENCY STOP - motion halted, levelling rig.")


API = None          # set by IO_Studios_Simulator: fn(handler, name, params) answers /api/<name>


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=HERE, **k)

    def log_message(self, *a):
        pass

    def _send(self, code, body=None, ctype="text/plain"):
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", "*")
        if body is not None:
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body is not None:
            self.wfile.write(body)

    def send_head(self):
        # HTTP Range (206) so <video> can seek; without it video.seekable is empty
        rng = self.headers.get("Range")
        path = self.translate_path(self.path)
        if not rng or not rng.startswith("bytes=") or not os.path.isfile(path):
            return super().send_head()
        try:
            size = os.path.getsize(path)
            s, e = rng[6:].split(",")[0].strip().split("-")
            if s == "":
                start = max(0, size - int(e)); end = size - 1
            else:
                start = int(s); end = int(e) if e else size - 1
            end = min(end, size - 1)
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.end_headers()
                return None
            f = open(path, "rb")
        except Exception:
            return super().send_head()
        f.seek(start)
        self._range_left = end - start + 1
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Length", str(self._range_left))
        self.end_headers()
        return f

    def copyfile(self, source, outputfile):
        left = getattr(self, "_range_left", None)
        if left is None:
            return super().copyfile(source, outputfile)
        self._range_left = None
        try:
            while left > 0:
                buf = source.read(min(262144, left))
                if not buf:
                    break
                outputfile.write(buf)
                left -= len(buf)
        except (ConnectionError, OSError):
            pass

    def end_headers(self):
        # never serve a stale index.html / config (a cached old page is a "black screen" cause)
        p = self.path.split("?", 1)[0]
        if p in ("/", "/index.html") or p.endswith(".html") or p.endswith(".json"):
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        super().end_headers()

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        u = urlparse(self.path)
        if u.path.startswith("/api/") and API is not None:     # the IO Studios app window
            return API(self, u.path[5:], {k: v[0] for k, v in parse_qs(u.query).items()})
        if u.path == "/__rides":
            return self._send(200, json.dumps(list_rides()).encode(), "application/json")
        if u.path == "/__status":
            q = parse_qs(u.query)
            with _lock:
                _vtime["paused"] = q.get("playing", ["0"])[0] != "1" and _vtime["recv"] > 0.0 \
                    and q.get("vt", ["0"])[0] not in ("0", "")
            _page.update(ready=q.get("ready", ["0"])[0] == "1", invr=q.get("invr", ["0"])[0] == "1",
                         started=q.get("started", ["0"])[0] == "1", t=time.perf_counter(),
                         pv=q.get("pv", [""])[0])
            if "capd" in q:
                _page["capd"] = q["capd"][0]
            if q.get("playing", ["0"])[0] == "1":     # video time piggybacked on the poll
                try:
                    vt = float(q.get("vt", ["0"])[0])
                except Exception:
                    vt = 0.0
                with _lock:
                    _vtime["t"] = vt
                    _vtime["recv"] = time.perf_counter()
            with _lock:
                st = dict(_state)
                st["perform"] = bool(_perform["on"])     # page hides the vehicle while recording
                st["calib"] = load_calib()
                try:
                    import sonos_out
                    if sonos_out.enabled():              # page mutes its video + follows the speaker's clock
                        st["sonos"] = {"on": True, "t": sonos_out.clock(), "failed": sonos_out.failed()}
                except Exception:
                    pass
                # VR car follows the rig: same boost as the launcher + the saved car calibration
                st["vcal"] = {"g": _INT["g"], "full": OUR_FULL, "cal": (_vcal["cal"] if _vcal["on"] else load_vcal())}
                if _vcal["on"]:
                    ax = VCAL_ORDER[min(_vcal["i"], len(VCAL_ORDER) - 1)]
                    st["vcalib"] = {"axis": ax, "i": _vcal["i"], "n": len(VCAL_ORDER), "t0": _vcal["t0"] * 1000.0, "auto": True,
                                    "A": _vcal["A"], "f": _vcal["f"], "gain": _vcal["cal"]["gain"][ax],
                                    "inv": _vcal["cal"]["inv"][ax]}
                if _perform["on"] and _live_pose["pose"] and time.perf_counter() - _live_pose["t"] < 0.5:
                    st["live"] = _live_pose["pose"]      # the in-VR car follows your stick
                try:
                    import rig_capture
                    cs = rig_capture.state()
                    if cs["on"]:
                        st["capture"] = {"on": True, "ride": cs["ride"]}
                except Exception:
                    pass
                return self._send(200, json.dumps(st).encode(), "application/json")
        if u.path == "/__rigpose":                     # RIG CAPTURE: samples from the strapped controller
            import rig_capture
            q = parse_qs(u.query)
            if "d" in q:
                rig_capture.add(q["d"][0])
            if q.get("done", ["0"])[0] == "1":
                rig_capture.finish(RIDES_DIR, get_intensity(), _page.get("capd", "")); set_tracker("")
            return self._send(204)
        if u.path == "/__rigpose_ok":                  # may the page replay a saved capture?
            import rig_capture
            ok, why = rig_capture.check(RIDES_DIR, parse_qs(u.query).get("ride", [""])[0], get_intensity())
            return self._send(200, json.dumps({"ok": ok, "why": why}).encode(), "application/json")
        if u.path == "/__select":
            select_ride((parse_qs(u.query).get("ride", [""])[0]))
            return self._send(204)
        if u.path == "/__calib_set":                   # page: view after 'Set forward'
            q = parse_qs(u.query)
            try:
                calib_set(*(float(q[k][0]) for k in ("yaw", "x", "y", "z")))
            except Exception as e:
                print("[calib] bad", e)
            return self._send(204)
        if u.path == "/__ride_end":                    # video finished: back to the waiting screen
            with _lock:
                _state["go"] = False
            _sonos_stop()
            print("[ride] finished - waiting for START")
            return self._send(204)
        if u.path == "/__go":
            trigger_start(); return self._send(204)
        if u.path == "/__recenter":
            trigger_recenter(); return self._send(204)
        if u.path == "/__estop":
            emergency_stop(); return self._send(204)
        if u.path == "/__vrlog":
            q = parse_qs(u.query)
            if "clear" in q:
                _vrlog.clear(); return self._send(204)
            if "m" in q:
                _vrlog.append(q["m"][0]); del _vrlog[:-40]
                print("[vrlog]", q["m"][0])
                return self._send(204)
            return self._send(200, json.dumps(_vrlog).encode(), "application/json")
        if u.path == "/__vtime":
            try:
                t = float(parse_qs(u.query).get("t", ["0"])[0])
            except Exception:
                t = 0.0
            with _lock:
                _vtime["t"] = t
                _vtime["recv"] = time.perf_counter()
                _vtime["paused"] = False               # only sent while the video is playing
            return self._send(204)
        if u.path == "/__vcal_result":
            q = parse_qs(u.query)
            try:
                vcal_result(q["axis"][0], float(q["gain"][0]), q.get("inv", ["0"])[0] == "1",
                            float(q["r"][0]), float(q.get("lag", ["0.15"])[0]))
            except Exception as e:
                print("[vcal] bad result", e)
            return self._send(204)
        if u.path == "/__ride_start":
            global _motion_gen
            with _lock:
                key = _state["ride"]
                _vtime["t"] = 0.0            # fresh sync clock for this ride
                _vtime["recv"] = 0.0
                _vtime["paused"] = False
            _stream_motion._warned = False
            if key:
                _motion_gen += 1
                threading.Thread(target=_stream_motion, args=(_motion_gen, key), daemon=True).start()
            return self._send(204)
        return super().do_GET()


def free_port(port=PORT_WEB):
    """Kill whatever process is squatting on `port` so our server can bind.
    Targets ONLY the process holding that exact port (usually a leftover IO Studios).
    Returns the list of PIDs killed."""
    killed = []
    try:
        out = subprocess.check_output(["netstat", "-ano", "-p", "tcp"],
                                      text=True, stderr=subprocess.DEVNULL,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return killed
    mypid = os.getpid()
    for line in out.splitlines():
        p = line.split()
        if len(p) >= 5 and p[0].upper() == "TCP" and p[1].endswith(f":{port}") \
                and p[3].upper() == "LISTENING":
            try:
                pid = int(p[4])
            except ValueError:
                continue
            if pid and pid != mypid and pid not in killed:
                try:
                    subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    killed.append(pid)
                except Exception:
                    pass
    return killed


def start_server():
    class _Server(socketserver.ThreadingTCPServer):
        # Windows: SO_REUSEADDR lets a SECOND IO Studios bind the same port, and then every
        # request (stick, START, Live) goes to one copy or the other at random. Exclusive bind
        # instead, so there is only ever ONE engine (a newer copy clears the old one below).
        allow_reuse_address = (os.name != "nt")
        def server_bind(self):
            if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()
    def _bind():
        return _Server(("", PORT_WEB), Handler)
    try:
        httpd = _bind()
    except OSError:
        # something is on our port - clear it and retry (auto-fix the "black screen" cause)
        freed = free_port(PORT_WEB)
        if freed:
            print(f"[server] cleared port {PORT_WEB} (stopped PID {freed})")
        time.sleep(0.7)
        try:
            httpd = _bind()
        except OSError as e:
            print(f"Could not start web server on port {PORT_WEB}: {e}")
            return None
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def run_gui():
    import tkinter as tk
    root = tk.Tk()
    root.title("Ride Launcher")
    root.configure(bg="#0e1017")
    root.geometry("380x510")
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass

    tk.Label(root, text="🎢 RIDE LAUNCHER", bg="#0e1017", fg="#8fc0ff",
             font=("Segoe UI", 16, "bold")).pack(pady=(16, 2))
    tk.Label(root, text="1) Load a ride   2) VR button + headset\n3) START", bg="#0e1017",
             fg="#c8d0dc", font=("Segoe UI", 9)).pack(pady=(0, 8))

    picker = tk.Frame(root, bg="#0e1017"); picker.pack(pady=2)
    status = tk.Label(root, text="No ride loaded", bg="#0e1017", fg="#9fb0c8",
                      font=("Segoe UI", 9))

    def on_select(key, title):
        select_ride(key)
        status.config(text=f"Loaded: {title}", fg="#8fd18f")

    for rd in list_rides():
        tk.Button(picker, text="  " + rd["title"], command=lambda k=rd["key"], t=rd["title"]: on_select(k, t),
                  bg="#16233a", fg="white", activebackground="#1d2f4d",
                  font=("Segoe UI", 11, "bold"), relief="flat", width=26, height=1,
                  anchor="w").pack(pady=3)

    tk.Frame(root, bg="#24314a", height=2, width=300).pack(pady=8)

    def on_start():
        trigger_start()
        with _lock:
            r = _state["ride"]
        status.config(text=("RIDE STARTED" if r else "Load a ride first"),
                      fg=("#ffcf5a" if r else "#ff8a8a"))

    tk.Button(root, text="▶  START RIDE", command=on_start,
              bg="#1f9d3a", fg="white", activebackground="#27b846",
              font=("Segoe UI", 15, "bold"), relief="flat", width=20, height=2).pack(pady=6)
    tk.Button(root, text="↺  RE-CENTRE  (or press Space)", command=trigger_recenter,
              bg="#2b3550", fg="white", activebackground="#37456b",
              font=("Segoe UI", 10, "bold"), relief="flat", width=28).pack(pady=4)

    def on_estop():
        emergency_stop()
        status.config(text="EMERGENCY STOP", fg="#ff6b6b")
    tk.Button(root, text="■  EMERGENCY STOP  (or press Esc)", command=on_estop,
              bg="#7a1414", fg="white", activebackground="#a01a1a",
              font=("Segoe UI", 11, "bold"), relief="flat", width=28).pack(pady=4)
    root.bind("<Escape>", lambda e: on_estop())

    test_btn = tk.Button(root, bg="#4a3a10", fg="#ffd77a", activebackground="#5c4814",
                         font=("Segoe UI", 10, "bold"), relief="flat", width=28)

    def on_test():
        on = toggle_test()
        test_btn.config(text=("■  STOP TEST MOTION" if on else "⚙  TEST MOTION (SRS setup)"))
    test_btn.config(text="⚙  TEST MOTION (SRS setup)", command=on_test)
    test_btn.pack(pady=4)

    tk.Button(root, text="← Back to menu", command=lambda: select_ride(""),
              bg="#1a1e29", fg="#9fb0c8", activebackground="#232838",
              font=("Segoe UI", 9), relief="flat", width=28).pack(pady=4)

    status.pack(pady=(8, 0))
    tk.Label(root, text=f"serving http://localhost:{PORT_WEB}/", bg="#0e1017",
             fg="#5a6472", font=("Segoe UI", 8)).pack(side="bottom", pady=6)
    root.mainloop()


def run_console():
    print("\n(Tkinter unavailable - console control.)")
    rides = list_rides()
    for i, rd in enumerate(rides):
        print(f"  {i+1} = load {rd['title']}")
    print("  s = START, r = re-centre, t = test on/off, m = menu, q = quit")
    for line in sys.stdin:
        c = line.strip().lower()
        if c.isdigit() and 1 <= int(c) <= len(rides):
            select_ride(rides[int(c)-1]["key"])
        elif c == "s": trigger_start()
        elif c == "r": trigger_recenter()
        elif c == "t": toggle_test()
        elif c == "m": select_ride("")
        elif c == "q": break


def main():
    os.chdir(HERE)
    httpd = start_server()
    if httpd is None:
        input("\nPress Enter to close..."); sys.exit(1)
    url = f"http://localhost:{PORT_WEB}/"
    print("=" * 54)
    print("  RIDE LAUNCHER - VR + 6DOF motion (H6)")
    print("=" * 54)
    print(f"  Page: {url}")
    print("  Pick a ride, click the VR button + headset, press START.\n")
    threading.Thread(target=lambda: (time.sleep(1.0), webbrowser.open(url)), daemon=True).start()
    try:
        run_gui()
    except Exception as e:
        print(f"(GUI failed: {e})")
        run_console()


if __name__ == "__main__":
    main()
