# IOlauncher

**Turn any POV video into a motion-simulator ride.** IOlauncher plays a ride video in a VR
headset (or on a projector), and drives a 6-DOF motion platform in sync with it.

Drop in a video, let the motion generator build a first motion track, then refine it by
"flying" the ride yourself with a joystick. One click starts picture, motion and sound together.

- Windows 10/11 · Python 3.10+
- Motion output through [Sim Racing Studio](https://www.simracingstudio.com/) (SRS)
- VR through WebXR in Chrome or Edge (Oculus Rift, Quest over Link, other OpenXR headsets)
- Developed and tuned on a DOF Reality H6; other SRS-supported rigs should work with their own gains

> IOlauncher ships **no ride videos**. You add your own. Only use footage you have the right to use.

## Features

| | |
|---|---|
| **Ride library** | Every folder in `rides/` with a `config.json` appears in the menu. Import a video from inside the app or from the command line. |
| **VR player** | Curved cinema screen, full 360° video, or side-by-side 3D. Re-centre at any time with Space. |
| **Projector mode** | Fullscreen player for a TV or projector, motion still in sync. |
| **Motion from video** | `tools/video_to_motion.py` reads the video and writes a 6-axis motion track with bumps, launches, drops and lean. |
| **Ride & Record** | Perform the motion with a joystick while watching the ride, one axis pass at a time, then smooth it. |
| **Rig Capture** | Strap a VR controller to the seat once to record how the rig really moves, so the picture stays steady relative to you. |
| **Live Test** | Sliders that move the rig in real time, for checking gains and directions. |
| **Sound** | Plays through the headset or PC, or on a Sonos speaker kept in sync with the picture. |
| **Emergency stop** | STOP (or Esc) is always on screen and settles the rig immediately. |

## Quick start

1. **Install Python 3.10 or newer** from [python.org](https://www.python.org/downloads/). Tick *Add Python to PATH*.
2. **Download IOlauncher** (green *Code* button → *Download ZIP*, then unzip), or `git clone` it.
3. Double-click **`Setup.bat`**. It installs the libraries and prints what it found on your PC.
4. Double-click **`IOlauncher.bat`**. The control window opens.
5. Click **Import a video**, pick a file, give it a name. It appears in the ride list.
6. Select the ride and press **START**.

No rig or headset yet? It still runs: use *Preview on screen* to watch the ride on your monitor.
The motion packets are simply sent to nobody.

For the rig and headset, follow **[docs/SETUP.md](docs/SETUP.md)** once.

## Adding your own rides

**In the app:** RIDES → *Import a video*.

**From the command line** (also generates the motion):

```bat
py tools\add_ride.py "C:\Videos\my coaster.mp4" --title "My Coaster" --auto-motion
```

**By hand:** make a folder in `rides/` and put three files in it.

```
rides/
  my-coaster/
    video.mp4      the ride video (H.264 .mp4 plays most reliably)
    motion.csv     the motion track (optional: without it the ride plays with no motion)
    config.json    title and picture settings (copy rides/example-config.json)
```

Full details, including 360° and 3D rides and every config option: **[docs/RIDES.md](docs/RIDES.md)**.

## Making the motion

There are three ways to get a `motion.csv`, and they combine well:

1. **Generate it** from the video: `py tools\video_to_motion.py rides\my-coaster\video.mp4 --out rides\my-coaster\motion.csv`
2. **Perform it** in the app's *Ride & Record* tab with a joystick or gamepad.
3. **Write or edit it** yourself. It is a plain CSV at any steady frame rate:

```csv
time_s,surge_mm,sway_mm,heave_mm,roll_deg,pitch_deg,yaw_deg
0.000,0.0,0.0,0.0,0.0,0.0,0.0
0.033,1.2,-0.4,3.1,0.2,-0.5,0.0
```

Format, limits, and the tuning tools are covered in **[docs/MOTION.md](docs/MOTION.md)**.

## Project layout

```
IOlauncher.bat          start the app
Setup.bat               one-time install of the Python libraries
Projector.bat           fullscreen projector / TV player
iolauncher.py           the app: rides, recording, rig capture, live test
launcher.py             local web server + motion engine (SRS telemetry)
motion_recorder.py      joystick mapping and recording
rig_capture.py          records the rig's real motion from a VR controller
sonos_out.py            optional synced Sonos audio
settings.py             ports and tool paths (see settings.example.json)
app.html                control window
index.html              VR ride page (A-Frame / WebXR)
projector.html          projector player
tools/                  add_ride, video_to_motion, smooth_motion, themepark_motion, make_3d
rides/                  your rides (not tracked by git)
docs/                   setup, rides, motion, troubleshooting
```

## Settings

IOlauncher needs no configuration to start. To change the web port, the SRS address, or the
path to `ffmpeg` or `adb`, copy `settings.example.json` to `settings.json` and edit it.
Run `py settings.py` to see what is in effect.

## Safety

A motion platform can hurt people and break things.

- Keep the area around the rig clear, and keep the rig's own emergency stop within reach.
- Set travel limits and gains in Sim Racing Studio **before** the first ride, and start low.
- Use **Live Test** to confirm each axis moves the right way before running a full ride.
- Generated motion is deliberately strong. Lower `--intensity` if in doubt.

This software is provided as is, without warranty. You are responsible for how you use it.

## Troubleshooting

Black screen in the headset, rig not moving, sound out of sync and other common problems:
**[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)**.

## Contributing

Issues and pull requests are welcome. See **[CONTRIBUTING.md](CONTRIBUTING.md)**.

## Licence and credits

IOlauncher is released under the [MIT Licence](LICENSE).

It bundles [A-Frame](https://aframe.io) (MIT) and uses the libraries listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Sim Racing Studio is a separate product and is
not included. IOlauncher is not affiliated with or endorsed by Sim Racing Studio, DOF Reality,
Meta or Sonos.
