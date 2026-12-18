# Third-party software

IOlauncher bundles or depends on the following projects. Each keeps its own licence.

| Project | Used for | Licence |
|---|---|---|
| [A-Frame](https://aframe.io) (`aframe.min.js`, bundled) | WebXR / VR rendering in the ride page | MIT |
| [three.js](https://threejs.org) (inside A-Frame) | 3D engine | MIT |
| [NumPy](https://numpy.org) | motion maths | BSD-3-Clause |
| [OpenCV](https://opencv.org) (`opencv-python`) | reading video frames | Apache-2.0 |
| [pygame](https://www.pygame.org) | joystick input, recorder window | LGPL-2.1 |
| [Pillow](https://python-pillow.org) | images | HPND |
| [SciPy](https://scipy.org), [Matplotlib](https://matplotlib.org) (optional, `tools/`) | motion filtering and preview plots | BSD-3-Clause / PSF-style |
| [SoCo](https://github.com/SoCo/SoCo) (optional) | Sonos speaker control | MIT |
| [FFmpeg](https://ffmpeg.org) (not bundled; you install it) | audio extraction, 3D conversion | LGPL/GPL |

IOlauncher talks to **Sim Racing Studio** through its public telemetry API. Sim Racing Studio
is a separate commercial product and is not included. IOlauncher is not affiliated with or
endorsed by Sim Racing Studio, DOF Reality, Meta/Oculus or Sonos.
