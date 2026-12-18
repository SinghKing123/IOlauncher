# Contributing

Thanks for wanting to help. Bug reports, fixes, new features and documentation are all welcome.

## Reporting a problem

Open an issue and include:

- what you did and what happened instead of what you expected
- the console output from `IOlauncher-debug.bat`
- the output of `py settings.py`
- your Windows version, headset, motion platform and Sim Racing Studio version

Please do not attach ride videos.

## Working on the code

```bat
git clone https://github.com/<you>/IOlauncher.git
cd IOlauncher
py -m pip install -r requirements.txt -r requirements-tools.txt
py iolauncher.py
```

- The app is plain Python with no build step. The three pages (`app.html`, `index.html`,
  `projector.html`) are single files with inline script, served by `launcher.py`.
- To run a second copy while your normal one is open, use another port:
  `set IOLAUNCHER_PORT=8099` before starting.
- You can develop without a rig or a headset. Motion packets go to a port nobody is listening
  on, and *Preview on screen* shows the ride on the monitor.
- Keep machine-specific paths out of the code. Put anything configurable in `settings.py`.
- Keep ride content out of commits. `rides/` is git-ignored on purpose.

## Pull requests

- Keep each pull request to one change, and say how you tested it.
- If you change what a setting or config key does, update the matching page in `docs/`.
- Motion changes can hurt people. Say which rig you tested on, and never raise default
  strengths without a reason.

By contributing you agree that your work is released under the project's MIT Licence.
