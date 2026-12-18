# Motion

A ride's motion is one CSV file, `motion.csv`, in the ride folder. IOlauncher reads the row
that matches the video's current playback time and sends it to Sim Racing Studio, so motion
stays locked to the picture even if the video stutters or is paused.

## File format

```csv
time_s,surge_mm,sway_mm,heave_mm,roll_deg,pitch_deg,yaw_deg,traction
0.000,0.0,0.0,0.0,0.0,0.0,0.0,0.0
0.033,1.2,-0.4,3.1,0.2,-0.5,0.0,0.0
```

| Column | Unit | Working range | Meaning |
|---|---|---|---|
| `time_s` | seconds | | Video time of this row. Rows must be in order. |
| `surge_mm` | mm | ±120 | Forward / back |
| `sway_mm` | mm | ±120 | Side to side |
| `heave_mm` | mm | ±120 | Up / down |
| `roll_deg` | degrees | ±20 | Tilt left / right |
| `pitch_deg` | degrees | ±18 | Nose up / down |
| `yaw_deg` | degrees | ±20 | Turn left / right |
| `traction` | -1 to 1 | ±1 | Rear slide (traction loss). Optional column. |

Any steady frame rate works. The video's own frame rate (about 30 rows per second) is a good
choice. The ranges are what the tools clamp to; your rig's real travel is set in Sim Racing
Studio.

## 1. Generate motion from the video

```bat
py -m pip install -r requirements-tools.txt
py tools\video_to_motion.py rides\my-coaster\video.mp4 --out rides\my-coaster\motion.csv
```

The generator tracks how the picture moves frame to frame and turns that into six axes, then
layers events on top: sharp shakes for bumps and hits, a surge shove for launches, pitch and
heave for drops, and lean with yaw through corners. It also writes `motion-preview.png` with
all the curves and the limits.

| Option | Default | Effect |
|---|---|---|
| `--intensity` | `1.05` | Master strength. Try `0.8` for calm, `1.4` for strong. |
| `--bump-gain` | `0.4` | Sharp jolts from hits and hard landings |
| `--boost-gain` | `1.2` | Surge from launches and boosts |
| `--drift-gain` | `1.25` | Lean, yaw and traction loss in corners |
| `--jump-gain` | `1.2` | Pitch and heave over drops |
| `--rumble-gain` | `0.8` | Landing shake |
| `--max-seconds` | whole video | Only process the first N seconds (quick tests) |
| `--proc-width` | `480` | Analysis width in pixels. Lower is faster. |

If an axis moves the wrong way for your footage, flip the sign of its weight in the `MAP`
table at the top of `tools/video_to_motion.py`.

Generated motion is a starting point. It reads camera movement, so it cannot tell a cut from
a jolt, and it knows nothing about what the ride vehicle is doing off screen.

## 2. Perform it: Ride & Record

Open the **RIDE & RECORD** tab, choose a ride, and plug in a joystick or gamepad.

1. Bind stick axes to the motion axes you want to record on this pass, for example roll and pitch.
2. Press record and "fly" the ride while you watch it.
3. Bind different axes and record again. Axes you did not bind keep what they had, so you
   build the track up in passes.
4. Try it on the rig, then send the draft to the ride when you are happy. The previous
   `motion.csv` is backed up first, and **Undo** restores it.

You can watch on the projector or in the headset while recording.

## 3. Clean it up

```bat
py tools\smooth_motion.py my-coaster
py tools\smooth_motion.py my-coaster --smooth 0.20
```

Removes hand jitter, eases the return to centre and clamps to the limits. It keeps the
original as `motion.pre-smooth.csv` and writes a preview image.

```bat
py tools\themepark_motion.py in.csv out.csv
```

Reshapes a raw track into large, slow, swooping moves: heavy smoothing, a washout so nothing
drifts, and each axis expanded to use its range.

## Rig Capture

A tilting seat makes a fixed VR picture look like it is swinging. IOlauncher counter-rotates
the picture by the rig's tilt (`motion_comp` in the ride config). By default it uses the
commanded motion, which is an estimate, because the real rig is smoothed, limited and slightly
late.

**RIG CAPTURE** measures the real thing. Strap a VR controller firmly to the seat frame, run
the ride once, and IOlauncher records the controller's rotation against video time into
`rig_pose.csv`. Later rides replay that recording, with no controller needed.

A capture is tied to the motion file it was made with. Change `motion.csv` and the capture is
ignored until you record a new one.

## Live Test

**LIVE TEST** has one slider per axis and drives the rig in real time. Use it after any change
in Sim Racing Studio to confirm direction and strength before running a ride.
