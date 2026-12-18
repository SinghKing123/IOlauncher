# Rides

A ride is a folder in `rides/` that contains a `config.json`. IOlauncher lists every such
folder in its menu automatically. Nothing else needs registering.

```
rides/
  my-coaster/
    config.json    required
    video.mp4      the ride video
    motion.csv     the motion track (optional)
    icon.png       small menu thumbnail (optional)
    cover.png      2:3 poster shown in the ride library (optional)
```

Your `rides/` folder is ignored by git, so your videos never end up in a commit.

## Three ways to add one

**1. In the app.** RIDES → *Import a video*. Pick the file and type a title. IOlauncher copies
the video in, grabs a thumbnail and writes a default `config.json`.

**2. Command line.**

```bat
py tools\add_ride.py "C:\Videos\my coaster.mp4" --title "My Coaster" --auto-motion
```

| Option | Meaning |
|---|---|
| `--title "Name"` | Name shown in the menu. Defaults to the file name. |
| `--name folder` | Folder name to use. Defaults to a slug of the title. |
| `--auto-motion` | Also build `motion.csv` from the video. Needs `requirements-tools.txt`. |
| `--intensity 1.05` | Strength of the generated motion: about 1.0 calm, 1.8 wild. |
| `--move` | Move the video into the ride folder instead of copying it. |

**3. By hand.** Create the folder, drop in the video, and copy `rides/example-config.json` to
`config.json` inside it.

## Video advice

- **H.264 `.mp4`** plays most reliably in Chrome and Edge. Convert other formats with
  `ffmpeg -i in.mov -c:v libx264 -crf 18 -c:a aac out.mp4`.
- Front-facing POV footage with a steady horizon gives the best generated motion.
- 1080p or 1440p is plenty for the curved screen. Very large files load slowly.

## config.json

The basics:

```json
{
  "title": "My Coaster",
  "video": "video.mp4",
  "motion": "motion.csv",
  "icon": "icon.png",
  "mirror": true,
  "crop_bottom": 0.0,
  "motion_comp": 0.30,
  "screen": { "radius": 18, "phiStart": 160, "phiLength": 220, "thetaStart": 28, "thetaLength": 124 }
}
```

| Key | Meaning |
|---|---|
| `title` | Name shown in the menu. |
| `video` | Video file name inside the ride folder. |
| `motion` | Motion file name. Leave the default even if the file does not exist yet. |
| `icon` | Thumbnail file name, or `""` for none. |
| `mirror` | The video is drawn on the inside of a curved surface, which flips it. `true` flips it back. If the picture is backwards, switch this. |
| `crop_bottom` | Fraction of the bottom of the frame to hide, `0.0` to `1.0`. Useful for watermarks or a visible ride vehicle. |
| `motion_comp` | How much the picture counter-rotates against the rig's tilt, so the world stays steady while the seat moves. `0` is off, `1.0` is full. Around `0.3` suits flat videos, `1.0` suits 360° videos. |
| `start_at` | Seconds to skip at the start of the video. |
| `srs_game` | Use a dedicated Sim Racing Studio profile for this ride. See [SETUP.md](SETUP.md). |

### The curved screen

`screen` describes the piece of a sphere the video is drawn on. Angles are in degrees.

| Key | Meaning |
|---|---|
| `radius` | Distance to the screen in metres. Bigger feels further away. |
| `phiStart` | Where the screen starts horizontally. Change it to move the picture left or right. |
| `phiLength` | Horizontal width of the screen. |
| `thetaStart` | Where the screen starts vertically, measured down from straight up. |
| `thetaLength` | Vertical height of the screen. |

Keep `phiLength ÷ thetaLength` close to the video's aspect ratio (about 1.78 for 16:9) so the
picture is not stretched. For small aiming errors just press **Space** in VR to re-centre.

### 360° video

For an equirectangular 360° video, replace the `screen` block:

```json
{
  "title": "Space Walk",
  "video": "video.mp4",
  "motion": "motion.csv",
  "mirror": false,
  "mode360": true,
  "sphere_rot": "0 90 0",
  "motion_comp": 1.0
}
```

`sphere_rot` is `"x y z"` in degrees. Change the middle number to turn the video so that
"forward" faces the rider.

### Side-by-side 3D

For a video with the left eye on the left half and the right eye on the right half, add:

```json
"stereo": "sbs"
```

`tools/make_3d.py` can convert a 2D video to side-by-side 3D with a local depth model. It
needs a GPU and the extra packages listed in `requirements-tools.txt`.

### Haptics

Timed engine rumble, played through Sim Racing Studio's Engine effect. Times are video time
in seconds, `level` is 0 to 1.

```json
"haptics": [
  { "type": "engine", "at": 109, "dur": 2, "level": 1.0 }
]
```

### Advanced

The ride page supports more options for placing a 3D vehicle model, a dashboard image, a
flat "pre-show" window and an idle logo: `vehicle_model`, `dash_video`, `flat`, `idle_image`
and related keys. They are read in the `applyConfig` function in `index.html`. They were built
for specific rides and are less polished than the options above.

## Covers

If a ride folder has `cover.png` (2:3, for example 640×960) the library shows it as the ride's
poster. Without one, the library falls back to `icon.png`.
