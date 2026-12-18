# Setup

This is the one-time setup for a new PC. Do the first section to get the app running, then
add the rig and the headset when you have them.

## 1. Install the app

1. Install **Python 3.10 or newer** from [python.org](https://www.python.org/downloads/).
   Tick **Add Python to PATH** in the installer.
2. Unzip (or `git clone`) IOlauncher anywhere, for example `C:\IOlauncher`.
3. Double-click **`Setup.bat`**. It installs the Python libraries and then prints the settings
   in effect, including whether it found `ffmpeg`.
4. Double-click **`IOlauncher.bat`**.

If the window does not open, run **`IOlauncher-debug.bat`** instead. It keeps a console open so
you can read the error.

### ffmpeg (needed for Sonos sound and the recorder's audio)

IOlauncher looks for `ffmpeg` in this order: the path in `settings.json`, an `ffmpeg.exe` placed
in the IOlauncher folder, then your `PATH`. The easy install is:

```bat
winget install Gyan.FFmpeg
```

Open a new terminal afterwards and run `py settings.py` to confirm it says `(ok)`.

## 2. The motion platform (Sim Racing Studio)

IOlauncher does not talk to the motors directly. It sends telemetry to **Sim Racing Studio
(SRS)**, the same way a racing game does, and SRS moves the rig using the motion profile and
safety limits you set there.

1. Install SRS and get your rig moving with it in any supported game first. That proves the
   hardware side works.
2. Leave SRS running. IOlauncher sends UDP telemetry to `127.0.0.1:33001`, the SRS API port.
   If you changed that port in SRS, set the same one in `settings.json` (`srs_port`).
3. IOlauncher identifies itself to SRS as the game **`VR Ride`**. Create or select the SRS
   profile for it and enable the effects you want: pitch, roll, yaw, sway, surge, heave, and
   traction loss if your rig has it.
4. In IOlauncher open **LIVE TEST** and move one slider at a time. Each axis should move the
   rig the right way. If an axis is reversed or too strong, fix it in the SRS profile.
5. Run a short ride at low SRS gains, then raise them.

What IOlauncher sends at full motion:

| Axis | SRS field | Full-scale value sent |
|---|---|---|
| pitch, roll | `pitch`, `roll` (degrees) | 5.0 |
| yaw | `yaw` (degrees) | 4.0 |
| sway | `lateral_acceleration` | 6.0 |
| surge | `longitudinal_acceleration` | 6.0 |
| heave | `vertical_acceleration` | 4.0 |
| traction loss | `lateral_velocity` | 1.0 |

In SRS, **Max Telemetry** is the value that means full travel for an effect, so a lower Max
Telemetry gives more movement. These numbers were tuned on a DOF Reality H6. On another rig,
expect to adjust Max Telemetry and gains per axis.

A ride can use its own SRS profile by setting `"srs_game": "Some Name"` in its `config.json`.
Only do this after that profile exists in SRS, because SRS ignores games it does not know.

## 3. The VR headset

The ride page uses WebXR, which browsers only allow from `localhost`. That is why IOlauncher
runs a small local web server: always open rides through the app, never by double-clicking
`index.html`.

**Oculus Rift / Rift S**

1. Run the Oculus PC app.
2. Settings → General → **OpenXR Runtime** → *Set Oculus as active*.
3. Use Chrome or Edge.

**Quest over Link or Air Link**

1. Connect Link so the Quest shows the PC dashboard.
2. In IOlauncher choose **Quest** as the headset.
3. Optional: install Android platform tools so `adb` is available. IOlauncher uses it to keep
   the Quest awake during a ride. Without it, the picture can pause if the headset's face
   sensor thinks you took it off.

**Other OpenXR headsets** (SteamVR and Windows Mixed Reality) should work if the browser can
start a WebXR session with them. They are untested.

### Starting a ride in VR

1. Select a ride in the app.
2. On the ride page click the VR goggles button, then put the headset on. You see the idle
   screen: the ride is armed.
3. Press **START** in the app. Picture and motion begin together.
4. Press **Space** or **RE-CENTRE** to reset which way is forward.

## 4. Projector or TV instead of a headset

Double-click **`Projector.bat`**. It opens a fullscreen player on the current display and still
drives the rig. Side-by-side 3D rides are shown for 3D projectors.

## 5. Sound on a Sonos speaker (optional)

1. `py -m pip install soco`
2. Copy `sonos.example.json` to `sonos.json` and set `"room"` to your speaker's room name.
3. Turn Sonos on in the app. IOlauncher reads the speaker's playback clock and keeps the
   picture and the rig in step with it.

If the sound still arrives late, raise `"offset"` in `sonos.json` (seconds). A positive offset
makes the picture and motion run later.

## Settings reference

Copy `settings.example.json` to `settings.json` to change any of these. Environment variables
override the file.

| Key | Environment variable | Default | What it does |
|---|---|---|---|
| `web_port` | `IOLAUNCHER_PORT` | `8080` | Port of the local web server |
| `srs_host` | `IOLAUNCHER_SRS_HOST` | `127.0.0.1` | PC running Sim Racing Studio |
| `srs_port` | `IOLAUNCHER_SRS_PORT` | `33001` | SRS API port |
| `ffmpeg` | `FFMPEG` | auto | Full path to `ffmpeg.exe` |
| `adb` | `ADB` | auto | Full path to `adb.exe` (Quest only) |

Calibration and preferences the app saves for you (`vr_calib.json`, `vehicle_calib.json`,
`headset.txt` and similar) are created next to the app the first time they are needed. They
are per machine and are not tracked by git.
