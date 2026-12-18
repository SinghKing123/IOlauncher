# Your rides go here

Each ride is a folder with a `config.json`, a video and (optionally) a `motion.csv`:

```
rides/
  my-coaster/
    config.json
    video.mp4
    motion.csv
```

The quickest way to add one is **Import a video** in the app, or:

```bat
py tools\add_ride.py "C:\Videos\my coaster.mp4" --title "My Coaster" --auto-motion
```

`example-config.json` in this folder is a starting point for a hand-made ride.
See [docs/RIDES.md](../docs/RIDES.md) for every option.

Everything in this folder except this file and the example is ignored by git, so your videos
stay on your machine.
