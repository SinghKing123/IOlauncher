# Troubleshooting

Start with `IOlauncher-debug.bat`. It runs the same app with a console window, and most
problems print a message there.

## The app will not start

| Symptom | Fix |
|---|---|
| "Python was not found" | Install Python 3.10+ and tick *Add Python to PATH*, then run `Setup.bat`. |
| `ModuleNotFoundError: No module named ...` | Run `Setup.bat`, or `py -m pip install -r requirements.txt`. |
| "IOlauncher is already open" | Another copy holds the web port. Close it from the taskbar. To use a different port, set `web_port` in `settings.json`. |
| A window flashes and closes | Run `IOlauncher-debug.bat` and read the error. |

## Picture

| Symptom | Fix |
|---|---|
| Black screen in the headset | Make sure the ride was opened by the app (address starts `http://localhost`). Check the headset's OpenXR runtime is active. Reload the ride page. |
| "Enter VR" button missing | The browser found no headset. Start the headset software first, then reload. Use Chrome or Edge. |
| Video does not play | Convert it to H.264 `.mp4`: `ffmpeg -i in.mov -c:v libx264 -crf 18 -c:a aac out.mp4`. |
| Picture is mirrored | Flip `"mirror"` in the ride's `config.json`. |
| Picture off-centre | Press Space, or adjust `phiStart` in `config.json`. |
| Picture stretched | Keep `phiLength ÷ thetaLength` near the video's aspect ratio. |
| Picture pauses on a Quest | Choose *Quest* as the headset and install `adb`, or cover the face sensor. |
| Picture swings when the seat tilts | Raise `motion_comp`, or record a Rig Capture. |

## Motion

| Symptom | Fix |
|---|---|
| Rig does not move at all | Sim Racing Studio must be running and must move the rig in a normal game first. Check the SRS port matches `srs_port`. Try LIVE TEST. |
| Rig moves in LIVE TEST but not in a ride | The ride has no `motion.csv`, or its `srs_game` names a profile that does not exist in SRS. |
| An axis moves the wrong way | Invert that effect in the SRS profile. |
| Motion too weak or too strong | Lower SRS *Max Telemetry* for more movement, raise it for less. Or regenerate with a different `--intensity`. |
| Motion is ahead of or behind the picture | Motion follows the video's playback time, so a constant offset usually comes from SRS smoothing. Reduce smoothing in SRS. |
| Rig cuts out on big moves | Values far beyond SRS Max Telemetry can look like a crash to SRS. Raise Max Telemetry slightly or lower intensity. |

## Sound

| Symptom | Fix |
|---|---|
| No sound in the headset | Click once on the ride page. Browsers block sound until the page gets a click. |
| Sonos speaker not found | Check the `"room"` name in `sonos.json` matches the Sonos app exactly, and that the PC and speaker are on the same network. |
| Sonos sound is late | Raise `"offset"` in `sonos.json` in small steps (0.05). |
| "ffmpeg not found" | See *ffmpeg* in [SETUP.md](SETUP.md). |

## Still stuck

Open an issue with: what you did, what happened, the console output from
`IOlauncher-debug.bat`, your headset and rig, and the output of `py settings.py`.
