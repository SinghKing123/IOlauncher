"""
IOlauncher
==========
The control app for the DOF Reality H6 motion platform. The window is a web page
(app.html, opened as a Chrome/Edge app window); this file is the engine behind it:

  RIDES         - pick a VR ride and drive it (START / RE-CENTRE / TEST / sound).
  RIDE & RECORD - fly a ride's motion yourself with the joystick, one pass at a time.
  RIG CAPTURE   - ride once with a controller strapped to the rig to record its REAL motion.
  LIVE TEST     - sliders that drive the simulator in real time.

STOP (or Esc) is always visible and kills all motion.
Everything the page does goes through /api/<name> on the launcher's web server.

RUN:  py iolauncher.py      (or double-click IOlauncher.bat)
"""
import os
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")   # pygame joystick, no window

import time
import math
import json
import re
import shutil
import socket
import threading
import tempfile
import subprocess
import sys
import csv

import numpy as np
import cv2
import pygame

import launcher                     # web server + SRS backend (shared)
import motion_recorder as mr        # DOFS / LIMITS / map helpers
import rig_capture
import sonos_out

HERE = launcher.HERE
RIDES_DIR = launcher.RIDES_DIR
DOFS = mr.DOFS
DEADZONE = mr.DEADZONE
AX_ORDER = ["roll", "pitch", "heave", "surge", "sway", "yaw"]
AX_HINT = {"surge": "forward / back", "sway": "side to side", "heave": "up / down",
           "roll": "tilt left / right", "pitch": "nose up / down", "yaw": "turn left / right"}
PAGE_VER = "rc4"                    # must match PAGE_VER in index.html (old VR windows can't capture)


# ---- headset mode (Rift / Quest over Link) ----------------------------------
# Quest over Link: the Oculus runtime pauses WebXR whenever the Quest's face sensor reads "off",
# so in Quest mode we tell the Quest (adb) to treat the sensor as always on while riding.
HEADSET_FILE = os.path.join(HERE, "headset.txt")
import settings
ADB_CANDS = settings.ADB_CANDIDATES


def get_headset():
    try:
        with open(HEADSET_FILE) as f:
            return "quest" if f.read().strip() == "quest" else "rift"
    except Exception:
        return "rift"


def set_headset(hs):
    try:
        with open(HEADSET_FILE, "w") as f:
            f.write(hs)
    except Exception:
        pass


def quest_prox(hold):
    act = "com.oculus.vrpowermanager.prox_close" if hold else "com.oculus.vrpowermanager.automation_disable"
    def run():
        for adb in ADB_CANDS:
            if adb != "adb" and not os.path.exists(adb):
                continue
            try:
                subprocess.run([adb, "shell", "am", "broadcast", "-a", act], timeout=8,
                               capture_output=True, creationflags=0x08000000)
                return
            except Exception:
                continue
    threading.Thread(target=run, daemon=True).start()


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s or "ride"


def create_ride(video_src, title):
    """Import a video file as a new ride folder. Returns the new ride key."""
    key = base = slugify(title)
    i = 2
    while os.path.exists(os.path.join(RIDES_DIR, key)):
        key = f"{base}-{i}"; i += 1
    folder = os.path.join(RIDES_DIR, key)
    os.makedirs(folder, exist_ok=True)
    ext = (os.path.splitext(video_src)[1] or ".mp4").lower()
    vid_name = "video" + ext
    shutil.copy2(video_src, os.path.join(folder, vid_name))
    icon_name = ""
    try:                                            # thumbnail from a mid frame
        cap = cv2.VideoCapture(os.path.join(folder, vid_name))
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, min(n - 1, n // 2)))
        ok, frame = cap.read(); cap.release()
        if ok:
            cv2.imwrite(os.path.join(folder, "icon.png"), cv2.resize(frame, (320, 180)))
            icon_name = "icon.png"
    except Exception:
        pass
    cfg = {"title": title, "video": vid_name, "motion": "motion.csv", "icon": icon_name,
           "mirror": True, "crop_bottom": 0.0, "cockpit": False, "motion_comp": 0.30,
           "screen": {"radius": 18, "phiStart": 160, "phiLength": 220,
                      "thetaStart": 28, "thetaLength": 124}}
    json.dump(cfg, open(os.path.join(folder, "config.json"), "w"), indent=2)
    return key


def pick_video_file():
    """Windows file picker in a helper process (the app has no Tk window of its own)."""
    code = ("import tkinter as tk; from tkinter import filedialog; r = tk.Tk(); r.withdraw(); "
            "r.attributes('-topmost', True); "
            "print(filedialog.askopenfilename(title='Choose a video to import as a new ride', "
            "filetypes=[('Video files', '*.mp4 *.mov *.mkv *.avi *.webm *.m4v'), ('All files', '*.*')]))")
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=600)
        return out.stdout.strip()
    except Exception:
        return ""


def ride_titles():
    return {r["key"]: r["title"] for r in launcher.list_rides()}


def _read_txt(name):
    try:
        return open(os.path.join(os.path.dirname(os.path.abspath(__file__)), name)).read().strip()
    except Exception:
        return ""


def _write_txt(name, v):
    try:
        open(os.path.join(os.path.dirname(os.path.abspath(__file__)), name), "w").write(v)
    except Exception:
        pass


def page_fresh():
    return time.perf_counter() - launcher._page["t"] < 1.5


def page_msg():
    pg = launcher._page; fresh = page_fresh()
    if fresh and pg["ready"] and pg["invr"]:
        return "Ready in VR. Press START."
    if fresh and pg["ready"]:
        return "Loaded. Enter VR in the headset, then press START."
    return "Loading the ride in VR..."


# ---- shared pygame joystick (headless) --------------------------------------
pygame.init()
pygame.joystick.init()


def get_joystick():
    if pygame.joystick.get_count() == 0:
        return None
    js = pygame.joystick.Joystick(0)
    js.init()
    return js


# =============================================================================
# LIVE TEST  - sliders -> SRS in real time
# =============================================================================
# 100 % on a slider = that channel's full travel in SRS (SRS_FULL). Roll/pitch/yaw move
# directly; surge/sway partly tilt and heave washes out if HELD (SRS motion cueing).
LIVE_AXES = DOFS + ["traction"]


def live_packet(pct):
    p = launcher.SRSPacket()
    p.api_mode = b"api"
    p.version = launcher.SRS_API_VERSION
    p.game = b"VR Ride"
    p.vehicle_name = b"LIVE TEST"
    p.location = b"VR"
    p.speed = launcher.SPEED_BASE         # same as rides, so SRS sees no speed jump
    p.rpm = launcher.ENGINE_IDLE_RPM
    p.max_rpm = 8000.0
    p.gear = 3
    F = launcher.SRS_FULL
    p.roll  = (pct["roll"] / 100.0) * F["roll"]
    p.pitch = (pct["pitch"] / 100.0) * F["pitch"]
    p.yaw   = (pct["yaw"] / 100.0) * F["yaw"]
    p.lateral_velocity          = (pct.get("traction", 0) / 100.0) * F["traction"]
    p.lateral_acceleration      = (pct["sway"] / 100.0) * F["sway"]
    p.vertical_acceleration     = (pct["heave"] / 100.0) * F["heave"]
    p.longitudinal_acceleration = (pct["surge"] / 100.0) * F["surge"]
    return bytes(p)


class LiveTest:
    SWEEP_HZ = 0.30                       # full-range oscillation for the Sweep test

    def __init__(self):
        self.on = False
        self.vals = {d: 0.0 for d in LIVE_AXES}
        self.sweep = None
        self.stick = False                # controller drives the sliders (uses Ride & Record stick setup)

    def start(self):
        if self.on:
            return
        launcher.stop_ride_stream()       # ONE sender only: a ride + Live Test at once = the rig shakes
        for d in LIVE_AXES:               # always start level, never jump to an old slider value
            self.vals[d] = 0.0
        self.sweep = None
        self.on = True
        launcher.load_srs_full()
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        if not self.on:
            return
        self.on = False
        self.sweep = None
        self.stick = False
        threading.Thread(target=launcher._settle_rig, daemon=True).start()

    def _loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        dst = (launcher.SRS_HOST, launcher.SRS_PORT)
        t0 = time.perf_counter()
        time.sleep(0.1)                   # let the ride stream see it was stopped
        while self.on:
            if launcher._streams["n"] > 0 or launcher._test["on"]:
                self.on = False           # a ride/test started: it owns the rig now
                self.stick = False
                break
            pct = dict(self.vals)
            if self.sweep is not None:
                pct[self.sweep] = 100.0 * math.sin(2 * math.pi * self.SWEEP_HZ * (time.perf_counter() - t0))
            sock.sendto(live_packet(pct), dst)
            time.sleep(1 / 50.0)

    def state(self):
        return {"on": self.on, "vals": self.vals, "sweep": self.sweep, "stick": self.stick}


# =============================================================================
# RIDES
# =============================================================================
class Rides:
    def __init__(self, app):
        self.app = app
        self.selected = None
        self.title = ""
        self.msg = ("Click a ride to load it.", "")

    def select(self, key, start=False):
        if launcher._perform["on"]:
            launcher.set_perform(False)
            self.app.record.external_stop("Recording turned off (a normal ride was started).")
        self.selected = key
        launcher.select_ride(key)
        self.title = ride_titles().get(key, key)
        self.app.open_vr_page(force=True)
        if start:
            self.start()

    def start(self):
        if not self.selected:
            self.msg = ("Pick a ride first.", "bad"); return
        self.app.open_vr_page()
        launcher.trigger_start()

    def status(self):
        if not self.selected:
            return self.msg
        pg = launcher._page
        if pg["started"] and page_fresh():
            return ("Playing", "good")
        return (page_msg(), "good" if page_fresh() and pg["ready"] and pg["invr"] else "wait")


# =============================================================================
# RIDE & RECORD
# =============================================================================
class Record:
    def __init__(self, app):
        self.app = app
        self.ride = None
        self.map = {}
        self.sel = set()
        self.listen = None
        self.ref = None
        self.peak = None
        self.state = None            # None | armed | live | saved
        self.feel_prev = False
        self.display = "projector" if _read_txt("rec_display.txt") == "projector" else "vr"   # where you watch while recording
        self.msg = ("Pick the axes for this pass.", "")
        self._undo_new = False
        keys = list(ride_titles())
        if keys:
            self.set_ride("startours" if "startours" in keys else keys[0])

    def say(self, text, kind=""):
        self.msg = (text, kind)

    def toggle_display(self):
        self.display = "vr" if self.display == "projector" else "projector"
        _write_txt("rec_display.txt", self.display)

    def _open(self, force=False):
        if self.display == "projector":
            if force or not self.app.projector_open():
                self.app.open_projector(rec=True)
        else:
            self.app.open_vr_page(force=force)

    def set_ride(self, key):
        if launcher._perform["on"]:
            launcher.set_perform(False); self.state = None
        self.ride = key
        self.map = mr.load_map(os.path.join(RIDES_DIR, key, "recorder_map.json"))
        self.sel = set()
        self.say("Pick the axes for this pass (click the tiles).")

    def _save_map(self):
        mr.save_map(os.path.join(RIDES_DIR, self.ride, "recorder_map.json"), self.map)

    def toggle_axis(self, d):
        if self.state not in ("armed", "live"):
            self.sel ^= {d}

    def flip(self, d):
        self.map[d]["invert"] = not self.map[d].get("invert"); self._save_map()

    def strength(self, d, delta):
        self.map[d]["scale"] = float(np.clip(round(self.map[d].get("scale", 1.0) + delta, 2), 0.2, 2.0))
        self._save_map()

    def start_listen(self, d):
        if not self.app.js:
            self.say("No controller found. Plug it in.", "bad"); return
        self.listen, self.ref, self.peak = d, None, None
        self.say(f"Move ONLY the stick you want for {d.upper()}...", "wait")

    def _value(self, d, axes):
        c = self.map[d]; a = c.get("axis")
        if a is None or a >= len(axes):
            return None
        v = axes[a] - c.get("center", 0.0)                            # stick's real resting point = 0
        if abs(v) < max(DEADZONE, 0.08):
            v = 0.0
        if c.get("invert"):
            v = -v
        v = 0.45 * v + 0.55 * v ** 3                                  # fine near centre
        return max(-1.0, min(1.0, v * c.get("scale", 1.0)))

    def _make_source(self, axes_sel):
        state = {}
        def source():
            axes = self.app.axes or []
            out = {}
            for d in axes_sel:
                v = self._value(d, axes)
                if v is None:
                    continue
                tgt = v * launcher.OUR_FULL[d]
                prev = state.get(d, tgt)
                state[d] = prev + (tgt - prev) * 0.3                 # smooth, no jitter
                out[d] = state[d]
            return out
        return source

    def record(self):
        """Record this pass / Stop"""
        if self.state in ("armed", "live"):
            if launcher._perform["take"]:
                self.auto_save(stopped=True)
            else:
                launcher.set_perform(False); self.state = None
                self.say("Stopped before any recording. Nothing to save.")
            return
        if not self.ride:
            self.say("Pick a ride first.", "bad"); return
        if not self.sel:
            self.say("Click at least one axis tile for this pass.", "bad"); return
        unset = [d.upper() for d in self.sel if self.map[d].get("axis") is None]
        if unset:
            self.say("Set a stick for: " + ", ".join(unset), "bad"); return
        if not self.app.js:
            self.say("No controller found. Plug it in.", "bad"); return
        axes_now = self.app.axes or []
        for d in self.sel:                                            # hands off -> this is zero
            a = self.map[d].get("axis")
            if a is not None and a < len(axes_now) and abs(axes_now[a] - self.map[d].get("center", 0.0)) < 0.35:
                self.map[d]["center"] = float(axes_now[a])
        self._save_map()
        launcher.set_perform(True, self.ride, self._make_source(sorted(self.sel)), play_draft=self.feel_prev)
        launcher.select_ride(self.ride)
        self.app.rides.selected = self.ride
        self.app.rides.title = ride_titles().get(self.ride, self.ride)
        self._open(force=True)
        self.state = "armed"

    def start(self):
        if self.state not in ("armed", "live"):
            self.say("Press Record this pass first, then START.", "bad"); return
        self._open()
        launcher.trigger_start()

    def _draft_path(self):
        return os.path.join(RIDES_DIR, self.ride, launcher.DRAFT_NAME)

    def _take_info(self):
        tk_ = launcher._perform["take"]
        secs = (tk_[-1][0] - tk_[0][0]) if len(tk_) > 1 else 0.0
        return secs, sorted({d for _, v in tk_ for d in v})

    def auto_save(self, stopped=False):
        p = launcher._perform
        if not p["take"]:
            launcher.set_perform(False); self.state = None; return
        dp = self._draft_path(); undo = dp + ".undo"
        try:
            if os.path.exists(dp):
                shutil.copy2(dp, undo)
            elif os.path.exists(undo):
                os.remove(undo)
            self._undo_new = not os.path.exists(dp)
            launcher.save_take(p["ride"], list(p["take"]), target=launcher.DRAFT_NAME, backup=False)
        except Exception as e:
            self.say(f"Save failed: {e}", "bad"); return
        secs, axes = self._take_info()
        launcher.set_perform(False); self.state = "saved"
        self.say("Saved%s: %ds of %s added to your motion." % (" (stopped early)" if stopped else "", secs,
                                                               ", ".join(a.upper() for a in axes)), "good")

    def undo_pass(self):
        dp = self._draft_path(); undo = dp + ".undo"
        if self._undo_new and os.path.exists(dp):
            os.remove(dp)
        elif os.path.exists(undo):
            shutil.copy2(undo, dp); os.remove(undo)
        else:
            self.say("Nothing to undo."); return
        self._undo_new = False
        self.state = None
        self.say("Undone. That pass is gone.")

    def redo_pass(self):
        self.undo_pass()
        self.record()

    def external_stop(self, msg):
        self.state = None; self.say(msg)

    def draft(self):
        p = self._draft_path() if self.ride else ""
        info = {d: None for d in AX_ORDER}
        if p and os.path.exists(p):
            try:
                with open(p) as f:
                    rd = csv.reader(f); hdr = next(rd); rows = [r for r in rd if r]
                col = {h.split("_")[0]: i for i, h in enumerate(hdr)}
                for d in AX_ORDER:
                    nz = [float(r[0]) for r in rows if abs(float(r[col[d]])) > 0.01]
                    if nz:
                        a, b = nz[0], nz[-1]
                        info[d] = "%d:%02d to %d:%02d" % (a // 60, a % 60, b // 60, b % 60)
            except Exception:
                pass
        return info

    def clear_axis(self, d):
        p = self._draft_path()
        if not os.path.exists(p):
            return
        with open(p) as f:
            rd = csv.reader(f); hdr = next(rd); rows = [r for r in rd if r]
        col = {h.split("_")[0]: i for i, h in enumerate(hdr)}
        for r in rows:
            r[col[d]] = "0.000"
        with open(p, "w", newline="") as f:
            w = csv.writer(f); w.writerow(hdr); w.writerows(rows)
        self.say(f"{d.upper()} cleared from your motion.")

    def start_over(self):
        p = self._draft_path()
        if os.path.exists(p):
            os.remove(p)
        self.say("Started over. Your motion is empty.")

    def send(self):
        if not self.ride:
            return
        if not os.path.exists(self._draft_path()):
            self.say("Nothing saved yet. Record at least one pass first.", "bad"); return
        bak = launcher.send_draft_to_ride(self.ride)
        self.say("Sent. The ride now uses your motion (old one kept as %s)." % bak, "good")

    def undo_send(self):
        if not self.ride:
            return
        bak = launcher.undo_send(self.ride)
        self.say("Undone. The ride's previous motion is back." if bak else "Nothing to undo.")

    def try_ride(self):
        if launcher._perform["on"]:
            launcher.set_perform(False); self.state = None
        self.app.rides.select(self.ride)

    def tick(self, axes):
        if self.listen and axes:                                      # stick binding
            if self.ref is None or len(self.ref) != len(axes):
                self.ref, self.peak = list(axes), [0.0] * len(axes)
            else:
                for i, v in enumerate(axes):
                    self.peak[i] = max(self.peak[i], abs(v - self.ref[i]))
                order = sorted(range(len(axes)), key=lambda i: self.peak[i], reverse=True)
                second = self.peak[order[1]] if len(order) > 1 else 0.0
                if self.peak[order[0]] > 0.6 and self.peak[order[0]] - second > 0.3:
                    d = self.listen
                    self.map[d]["axis"] = order[0]
                    self.map[d]["center"] = float(self.ref[order[0]])
                    self._save_map()
                    self.listen = None; self.sel.add(d)
                    self.say(f"{d.upper()} is on stick axis {order[0]}. Push it: the bar should move "
                             "the way you want (Flip if not).", "good")
        p = launcher._perform
        if self.state in ("armed", "live") and not p["on"]:
            self.state = None
        if p["on"]:
            if p["done"] and self.state in ("armed", "live"):
                self.auto_save()
            elif p["active"] and not p["done"]:
                self.state = "live"

    def status(self):
        p = launcher._perform
        axes = ", ".join(d.upper() for d in AX_ORDER if d in self.sel)
        if self.state == "armed":
            if self.display == "projector":
                return ("Armed (%s): on the projector, press Enter or a controller button to start." % axes, "wait")
            return ("Armed (%s): %s" % (axes, page_msg()), "wait")
        if self.state == "live":
            secs, _ = self._take_info()
            return ("Recording %s  %.0fs. Only your stick moves the rig." % (axes, secs), "live")
        return self.msg

    def view(self):
        axes = self.app.axes or []
        tiles = []
        for d in AX_ORDER:
            c = self.map.get(d, {})
            tiles.append({"d": d, "hint": AX_HINT[d], "on": d in self.sel, "axis": c.get("axis"),
                          "invert": bool(c.get("invert")), "scale": c.get("scale", 1.0),
                          "v": (self._value(d, axes) if axes and c else None) or 0.0,
                          "listening": self.listen == d})
        st = self.status()
        return {"ride": self.ride, "tiles": tiles, "state": self.state, "feel": self.feel_prev, "display": self.display,
                "status": st[0], "kind": st[1], "draft": self.draft()}


# =============================================================================
# RIG CAPTURE
# =============================================================================
class RigCap:
    def __init__(self, app):
        self.app = app
        self.ride = "startours" if "startours" in ride_titles() else ""
        self.hand = "left"
        self.armed = False
        self.msg = ("Strap the controller to the rig, then press Start capture run.", "")

    def say(self, text, kind=""):
        self.msg = (text, kind)

    def arm(self):
        if not self.ride:
            self.say("Pick a ride first.", "bad"); return
        if launcher._perform["on"]:
            launcher.set_perform(False)
        launcher.set_tracker(self.hand)
        rig_capture.start(self.ride, self.hand)
        launcher.select_ride(self.ride)
        self.app.rides.selected = self.ride
        self.app.rides.title = ride_titles().get(self.ride, self.ride)
        self.app.open_vr_page(force=True)
        self.armed = True

    def start(self):
        if not self.armed:
            self.say("Press Start capture run first.", "bad"); return
        self.app.open_vr_page()
        launcher.trigger_start()

    def stop_save(self):
        msg = rig_capture.finish(RIDES_DIR, launcher.get_intensity()) or "Nothing was recording."
        launcher.set_tracker(""); self.armed = False
        self.say(msg, "good" if msg.startswith("SAVED") else "")

    def delete(self):
        if self.ride:
            rig_capture.delete(RIDES_DIR, self.ride)
            self.say("Capture deleted. This ride uses the prediction again.")

    def status(self):
        cs = rig_capture.state()
        if self.armed and cs["on"]:
            pg = launcher._page; fresh = page_fresh()
            if cs["n"]:
                return ("Capturing  %.0fs  (%d samples)%s" % (cs["secs"], cs["n"], "" if cs["fresh"] else
                        ". Controller not seen right now, keep it in view."), "live")
            if fresh and pg.get("pv") != PAGE_VER:
                return ("That VR window is an old copy of the ride page. Close every ride window, "
                        "then press Start capture run again.", "bad")
            d_ = pg.get("capd", "")
            if fresh and pg["invr"] and d_ and ("want=" + self.hand) in d_ \
                    and self.hand not in d_.split("seen=")[-1].split()[0]:
                return ("The headset does not see the %s controller. Wake it (press a button), check "
                        "battery / pairing." % self.hand.upper(), "bad")
            return ("Armed: " + page_msg(), "wait")
        return self.msg

    def tick(self):
        cs = rig_capture.state()
        if self.armed and not cs["on"]:
            self.armed = False
            self.say(cs["saved"] or "Capture finished.", "good" if (cs["saved"] or "").startswith("SAVED") else "")

    def view(self):
        caps = []
        for k, title in ride_titles().items():
            ok, why = rig_capture.check(RIDES_DIR, k, launcher.get_intensity())
            if os.path.exists(os.path.join(RIDES_DIR, k, "rig_pose.csv")):
                caps.append({"title": title, "ok": ok, "why": why})
        st = self.status()
        return {"ride": self.ride, "hand": self.hand, "armed": self.armed, "status": st[0], "kind": st[1],
                "captures": caps}


# =============================================================================
# APP (engine + /api)
# =============================================================================
class App:
    def __init__(self):
        self.lock = threading.RLock()
        self.js = None
        self.axes = []
        self._vr_proc = None
        self._mirror_open = False
        self.last_poll = 0.0
        self.live = LiveTest()
        self.rides = Rides(self)
        self.record = Record(self)
        self.rigcap = RigCap(self)
        threading.Thread(target=self._loop, daemon=True).start()

    # ---------- engine loop (joystick + tab ticks) ----------
    def _loop(self):
        while True:
            try:
                if self.js:
                    pygame.event.pump()
                    axes = [self.js.get_axis(i) for i in range(self.js.get_numaxes())]
                else:
                    pygame.event.pump()
                    self.js = get_joystick()
                    axes = []
                self.axes = axes
                with self.lock:
                    self._live_stick(axes)
                    self.record.tick(axes)
                    self.rigcap.tick()
            except Exception as e:
                print("[app loop]", e)
                self.js = None
            time.sleep(0.03)

    def _live_stick(self, axes):
        """Live Test with the controller: each stick moves its axis exactly like in Ride & Record."""
        L = self.live
        if not (L.on and L.stick) or not self.record.ride:
            return
        for d in DOFS:
            if d not in self.record.map:
                continue
            v = self.record._value(d, axes)
            if v is None:
                continue
            L.vals[d] += (v * 100.0 - L.vals[d]) * 0.3            # same smoothing as recording

    # ---------- windows ----------
    @staticmethod
    def _browser():
        cands = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
        return next((p for p in cands if os.path.exists(p)), None)

    @staticmethod
    def _app_window(exe, url, profile, extra=()):
        tag = "chrome" if "chrome.exe" in exe.lower() else "edge"
        prof = os.path.join(tempfile.gettempdir(), profile + "-" + tag)
        return subprocess.Popen([exe, "--autoplay-policy=no-user-gesture-required",
                                 "--no-first-run", "--no-default-browser-check", "--disable-sync",
                                 "--disable-features=msImplicitSignin,ImplicitSignin,"
                                 "msEdgeSyncOOBE,msEdgeWelcomeExperience,EdgeSync",
                                 "--disable-background-timer-throttling",
                                 "--disable-renderer-backgrounding",
                                 "--disable-backgrounding-occluded-windows",
                                 "--user-data-dir=" + prof, *extra, "--app=" + url])

    def open_vr_page(self, force=False):
        """The ride/VR page (the WebXR renderer = the actual VR) in its own app window."""
        if get_headset() == "quest":
            quest_prox(True)
        if self._vr_proc is not None and self._vr_proc.poll() is None and not force:
            return
        url = f"http://localhost:{launcher.PORT_WEB}/"
        exe = self._browser()
        self._vr_proc = None
        if exe:
            try:
                self._vr_proc = self._app_window(exe, url, "io-ride")
            except Exception:
                self._vr_proc = None
        if self._vr_proc is None:
            import webbrowser
            webbrowser.open(url, new=0, autoraise=True)

    def projector_open(self):
        p = getattr(self, "_proj_proc", None)
        return p is not None and p.poll() is None

    def open_projector(self, rec=False):
        """Fullscreen projector player (projector.html): 2D rides + side-by-side 3D rides, motion synced."""
        self.close_projector()
        url = f"http://localhost:{launcher.PORT_WEB}/projector.html" + ("?rec=1" if rec else "")
        exe = self._browser()
        if exe:
            self._proj_proc = self._app_window(exe, url, "io-projector", ("--kiosk", "--start-fullscreen"))
            return self._proj_proc
        import webbrowser
        webbrowser.open(url)
        return None

    def close_projector(self):
        p = getattr(self, "_proj_proc", None)
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
        self._proj_proc = None

    def open_ui(self):
        url = f"http://localhost:{launcher.PORT_WEB}/app.html"
        exe = self._browser()
        if exe:
            return self._app_window(exe, url, "io-studio-ui", ("--window-size=1280,820", "--window-position=60,20"))
        import webbrowser
        webbrowser.open(url)
        return None

    def open_mirror(self):
        if self._mirror_open:
            return
        exe = r"C:\Program Files\Oculus\Support\oculus-diagnostics\OculusMirror.exe"
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, "--RectMirror"]); self._mirror_open = True
            except Exception:
                pass

    def estop(self):
        if launcher._vcal["on"]:
            launcher.stop_vcal(save=False)
        launcher.emergency_stop()
        self.live.stop()

    def add_ride(self):
        path = pick_video_file()
        return path

    # ---------- /api ----------
    def state(self):
        sc = sonos_out.load_cfg()
        rides = [{"key": r["key"], "title": r["title"],
                  "cover": "rides/%s/%s" % (r["key"], "cover.png" if os.path.exists(
                      os.path.join(RIDES_DIR, r["key"], "cover.png")) else (r["icon"] or "icon.png"))}
                 for r in launcher.list_rides()]
        rs = self.rides.status()
        return {"js": self.js.get_name() if self.js else None, "rides": rides,
                "selected": self.rides.selected, "selTitle": self.rides.title, "rideStatus": rs[0], "rideKind": rs[1],
                "sound": sc["room"] if sc.get("on") else "Headset", "calib": launcher.load_calib(), "headset": get_headset(),
                "test": bool(launcher._test["on"]),
                "record": self.record.view(), "rigcap": self.rigcap.view(), "live": self.live.state()}

    def api(self, h, name, q):
        self.last_poll = time.perf_counter()
        R, C, L = self.record, self.rigcap, self.live
        out = None
        try:
            with self.lock:
                if name == "state":
                    pass
                elif name == "estop":
                    self.estop()
                elif name == "select":
                    self.rides.select(q.get("key", ""), q.get("start") == "1")
                elif name == "start":
                    self.rides.start()
                elif name == "projector":
                    self.open_projector()
                elif name == "rec.display":
                    R.toggle_display()
                elif name == "projector.close":
                    self.close_projector()
                elif name == "recenter":
                    launcher.trigger_recenter()
                elif name == "calib.nudge":
                    launcher.calib_nudge(q["what"], float(q["d"]))
                elif name == "calib.clear":
                    launcher.calib_clear()
                elif name == "mirror":
                    self.open_mirror()
                elif name == "test":
                    out = {"test": launcher.toggle_test()}
                elif name == "sound":
                    sonos_out.set_enabled(not sonos_out.enabled())
                elif name == "headset":
                    hs = "rift" if get_headset() == "quest" else "quest"
                    set_headset(hs)
                    if hs == "rift":
                        quest_prox(False)
                elif name == "pickvideo":
                    self.lock.release()            # the file picker can take a while
                    try:
                        out = {"path": self.add_ride()}
                    finally:
                        self.lock.acquire()
                elif name == "addride":
                    key = create_ride(q["path"], q.get("title") or "New ride")
                    out = {"key": key}
                # ride & record
                elif name == "rec.ride":
                    R.set_ride(q["key"])
                elif name == "rec.toggle":
                    R.toggle_axis(q["d"])
                elif name == "rec.flip":
                    R.flip(q["d"])
                elif name == "rec.strength":
                    R.strength(q["d"], float(q["delta"]))
                elif name == "rec.listen":
                    R.start_listen(q["d"])
                elif name == "rec.record":
                    R.record()
                elif name == "rec.start":
                    R.start()
                elif name == "rec.feel":
                    R.feel_prev = q.get("on") == "1"
                elif name == "rec.undo_pass":
                    R.undo_pass()
                elif name == "rec.redo":
                    R.redo_pass()
                elif name == "rec.clear":
                    R.clear_axis(q["d"])
                elif name == "rec.start_over":
                    R.start_over()
                elif name == "rec.send":
                    R.send()
                elif name == "rec.undo_send":
                    R.undo_send()
                elif name == "rec.try":
                    R.try_ride()
                # rig capture
                elif name == "cap.ride":
                    C.ride = q["key"]
                elif name == "cap.hand":
                    C.hand = "left" if q.get("h") == "left" else "right"
                elif name == "cap.arm":
                    C.arm()
                elif name == "cap.start":
                    C.start()
                elif name == "cap.stop":
                    C.stop_save()
                elif name == "cap.delete":
                    C.delete()
                # live test
                elif name == "live.toggle":
                    L.stop() if L.on else L.start()
                elif name == "live.set":
                    L.vals[q["d"]] = max(-100.0, min(100.0, float(q["v"])))
                elif name == "live.stick":
                    if L.stick:
                        L.stick = False
                        for d in LIVE_AXES:
                            L.vals[d] = 0.0
                    else:
                        if not self.js:
                            raise RuntimeError("No controller found. Plug it in.")
                        if not L.on:
                            L.start()
                        L.sweep = None
                        L.stick = True
                elif name == "live.sweep":
                    if not L.on:
                        L.start()
                    L.sweep = None if L.sweep == q["d"] else q["d"]
                elif name == "live.center":
                    for d in LIVE_AXES:
                        L.vals[d] = 0.0
                    L.sweep = None
                else:
                    return h._send(404, b"unknown")
                st = self.state()
                if out:
                    st["result"] = out
        except Exception as e:
            import traceback; traceback.print_exc()
            st = {"error": str(e)}
        return h._send(200, json.dumps(st).encode(), "application/json")


def main():
    httpd = launcher.start_server()
    if httpd is None:
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk(); r.withdraw()
            messagebox.showwarning("IOlauncher is already open",
                                   "Couldn't start on port 8080: another IOlauncher is still running.\n\n"
                                   "Close it (check the taskbar), or restart the PC, then open IOlauncher again.")
        finally:
            os._exit(1)
    launcher.set_tracker("")        # live tracker only during a Rig Capture run; rides use the saved capture
    app = App()
    launcher.API = app.api
    ui = app.open_projector() if "--projector" in sys.argv else app.open_ui()
    t_open = time.perf_counter()
    # run until the app window is closed (window gone AND the page stopped asking for updates)
    while True:
        time.sleep(1.0)
        quiet = time.perf_counter() - max(app.last_poll, t_open + 20.0)
        if quiet > 8.0 and (ui is None or ui.poll() is not None):
            break
    try:
        app.estop()
    except Exception:
        pass
    try:
        httpd.shutdown()
    except Exception:
        pass
    os._exit(0)


if __name__ == "__main__":
    main()
