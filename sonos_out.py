"""Ride sound on a Sonos speaker (e.g. "Living Room") over Wi-Fi, kept in sync with the ride.

Wi-Fi audio is late by a variable amount, so instead of guessing a fixed head start we READ the
speaker's own playback clock: we poll its position (whole seconds) fast, and every time the
second ticks over we learn exactly when the audio was at that second. From that we know the
audio time right now to a few hundredths of a second, all ride long. The VR page then makes the
(muted) video follow that clock, and the rig follows the video - so picture, motion and sound line up.
Settings live in sonos.json: {"room": "Living Room", "on": true, "offset": 0.0}
  offset > 0 = picture + motion run a bit LATER (use it if the sound still arrives late)."""
import json, os, socket, subprocess, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
CFG_FILE = os.path.join(HERE, "sonos.json")
import settings
FFMPEG = settings.FFMPEG
_lock = threading.Lock()
_st = {"gen": 0, "t0": None, "playing": False, "ride": "", "err": ""}


def load_cfg():
    try:
        c = json.load(open(CFG_FILE))
    except Exception:
        c = {}
    c.setdefault("room", "Living Room"); c.setdefault("on", False); c.setdefault("offset", 0.0)
    return c


def save_cfg(c):
    json.dump(c, open(CFG_FILE, "w"), indent=2)


def enabled():
    return bool(load_cfg().get("on"))


def set_enabled(on):
    c = load_cfg(); c["on"] = bool(on); save_cfg(c)
    if not on:
        stop()


def _speaker():
    import soco
    c = load_cfg()
    ip = c.get("ip")
    if ip:
        try:
            s = soco.SoCo(ip)
            if s.player_name == c["room"]:
                return s
        except Exception:
            pass
    s = soco.discovery.by_name(c["room"])
    if s is None:
        for z in (soco.discover(timeout=3) or []):
            if z.player_name.lower() == c["room"].lower():
                s = z; break
    if s is None:
        raise RuntimeError("speaker '%s' not found on the network" % c["room"])
    c["ip"] = s.ip_address; save_cfg(c)
    return s


def _lan_ip(peer):
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        u.connect((peer, 1400)); return u.getsockname()[0]
    finally:
        u.close()


def ensure_audio(ride_dir):
    """the ride's soundtrack as an mp3 next to its video (made once). Rides with "start_at" get a
    soundtrack that begins there -> returns (path, start seconds)"""
    cfg = json.load(open(os.path.join(ride_dir, "config.json"), encoding="utf-8"))
    st0 = float(cfg.get("start_at", 0) or 0)
    out = os.path.join(ride_dir, "sonos_audio.mp3" if not st0 else "sonos_audio_from%g.mp3" % st0)
    vid = os.path.join(ride_dir, cfg.get("video", "video.mp4"))
    if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(vid):
        subprocess.run([FFMPEG, "-v", "error", "-y", "-ss", "%.3f" % st0, "-i", vid, "-vn", "-ac", "2",
                        "-ar", "44100", "-b:a", "256k", out], check=True)
    return out, st0


def _parse_pos(p):
    try:
        h, m, s = p.split(":"); return int(h) * 3600 + int(m) * 60 + int(s)
    except Exception:
        return None


def start(ride_key, rides_dir, web_port):
    """start the ride's sound on the speaker and track its clock (runs in the background)"""
    with _lock:
        _st["gen"] += 1; gen = _st["gen"]
        _st.update(t0=None, playing=False, ride=ride_key, err="")
    threading.Thread(target=_run, args=(gen, ride_key, rides_dir, web_port), daemon=True).start()


def _run(gen, ride_key, rides_dir, web_port):
    try:
        ride_dir = os.path.join(rides_dir, ride_key)
        apath, st0 = ensure_audio(ride_dir)
        with _lock:
            _st["start"] = st0
        sp = _speaker()
        url = "http://%s:%d/rides/%s/%s?g=%d" % (_lan_ip(sp.ip_address), web_port, ride_key,
                                                 os.path.basename(apath), gen)
        try:
            sp.unjoin()
        except Exception:
            pass
        sp.play_uri(url, title="IO Studios ride")
        print("[sonos] playing on '%s' (%s)" % (sp.player_name, url))
        last = None; samples = []; poll = 0.04
        while True:
            with _lock:
                if _st["gen"] != gen:
                    return
            t_req = time.perf_counter()
            try:
                info = sp.get_current_track_info(); state = sp.get_current_transport_info()["current_transport_state"]
            except Exception:
                time.sleep(0.2); continue
            t_rsp = time.perf_counter()
            pos = _parse_pos(info.get("position", ""))
            if state == "PLAYING" and pos is not None:
                if last is not None and pos == last + 1:
                    # the second just ticked over somewhere between the previous poll and this one
                    t_mid = (t_req + t_rsp) / 2.0 - poll / 2.0
                    samples.append(t_mid - pos); samples = samples[-12:]
                    est = sorted(samples)[len(samples) // 2]
                    with _lock:
                        _st["t0"] = est; _st["playing"] = True
                last = pos
            elif state in ("STOPPED", "PAUSED_PLAYBACK") and last is not None and last > 5:
                with _lock:
                    _st["playing"] = False
                print("[sonos] finished / stopped")
                return
            time.sleep(poll)
    except Exception as e:
        with _lock:
            _st["err"] = str(e); _st["playing"] = False
        print("[sonos] ERROR:", e)


def clock():
    """current audio time on the speaker (s) + the user's offset, or None if not locked yet"""
    with _lock:
        if not _st["playing"] or _st["t0"] is None:
            return None
        t = time.perf_counter() - _st["t0"] + _st.get("start", 0.0)
    return t - float(load_cfg().get("offset", 0.0))


def status():
    with _lock:
        return {"on": enabled(), "playing": _st["playing"], "locked": _st["t0"] is not None, "err": _st["err"]}


def failed():
    """the speaker could not be used for this ride (the ride then plays its sound in the headset)"""
    with _lock:
        return bool(_st["err"])


def stop():
    with _lock:
        _st["gen"] += 1; _st.update(t0=None, playing=False)
    def _s():
        try:
            _speaker().stop()
        except Exception:
            pass
    threading.Thread(target=_s, daemon=True).start()
