"""IOlauncher settings.

Everything here has a sensible default, so the app runs with no configuration.
To change something, copy  settings.example.json  to  settings.json  (next to this
file) and edit it, or set the matching environment variable.

    setting        settings.json key   environment variable    default
    -------------  ------------------  ----------------------  -----------------------
    web port       "web_port"          IOLAUNCHER_PORT         8080
    SRS host       "srs_host"          IOLAUNCHER_SRS_HOST     127.0.0.1
    SRS port       "srs_port"          IOLAUNCHER_SRS_PORT     33001
    ffmpeg path    "ffmpeg"            FFMPEG                  auto-detected
    adb path       "adb"               ADB                     auto-detected (Quest only)
"""
import json
import os
import shutil
import sys

if getattr(sys, "frozen", False):                      # running as a bundled .exe
    HERE = os.path.dirname(sys.executable)
else:
    HERE = os.path.dirname(os.path.abspath(__file__))

SETTINGS_FILE = os.path.join(HERE, "settings.json")


def _load():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:                              # a broken file should not stop the app
        print(f"[settings] ignoring {SETTINGS_FILE}: {e}")
        return {}


_cfg = _load()


def _get(key, env, default):
    v = os.environ.get(env)
    if v not in (None, ""):
        return v
    v = _cfg.get(key)
    return default if v in (None, "") else v


def _find_ffmpeg():
    """ffmpeg is used for ride audio (Sonos / recorder) and the 3D converter."""
    explicit = _get("ffmpeg", "FFMPEG", "")
    if explicit:
        return explicit
    for cand in (os.path.join(HERE, "ffmpeg.exe"), os.path.join(HERE, "ffmpeg")):
        if os.path.isfile(cand):
            return cand
    return shutil.which("ffmpeg") or "ffmpeg"


def _adb_candidates():
    """adb is only needed for a Quest over Link (keeps the headset awake while riding)."""
    out = []
    explicit = _get("adb", "ADB", "")
    if explicit:
        out.append(explicit)
    for root in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk")):
        if root:
            out.append(os.path.join(root, "platform-tools", "adb.exe" if os.name == "nt" else "adb"))
    out.append("adb")                                    # whatever is on PATH
    return out


WEB_PORT = int(_get("web_port", "IOLAUNCHER_PORT", 8080))
SRS_HOST = str(_get("srs_host", "IOLAUNCHER_SRS_HOST", "127.0.0.1"))
SRS_PORT = int(_get("srs_port", "IOLAUNCHER_SRS_PORT", 33001))
FFMPEG = _find_ffmpeg()
ADB_CANDIDATES = _adb_candidates()


def ffmpeg_available():
    return bool(shutil.which(FFMPEG) or os.path.isfile(FFMPEG))


if __name__ == "__main__":
    print("settings file :", SETTINGS_FILE, "(found)" if os.path.isfile(SETTINGS_FILE) else "(not present - using defaults)")
    print("web port      :", WEB_PORT)
    print("SRS           :", f"{SRS_HOST}:{SRS_PORT}")
    print("ffmpeg        :", FFMPEG, "(ok)" if ffmpeg_available() else "(NOT FOUND - see docs/SETUP.md)")
    print("adb           :", next((a for a in ADB_CANDIDATES if a == "adb" or os.path.exists(a)), "adb"))
