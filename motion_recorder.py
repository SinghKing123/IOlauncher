"""
motion_recorder.py  -  HAND-AUTHOR the ride motion with a joystick.

You watch the ride video (with sound) and "perform" the motion with your
controller. It records your stick movements as the 6-DOF motion file the H6
already uses:  time_s, surge_mm, sway_mm, heave_mm, roll_deg, pitch_deg, yaw_deg

Then run  tools/smooth_motion.py  to clean it up.

RUN
  py motion_recorder.py <ride>          (any ride folder under rides\)

CONTROLS (also shown on screen)
  TAB ............ switch between SET AXES  and  PERFORM
  --- SET AXES ---
  1..6 ........... pick a DOF (surge sway heave roll pitch yaw)
  move a stick ... binds the axis you moved to the picked DOF
  I .............. invert the picked DOF
  [  ] ........... less / more sensitivity for the picked DOF
  C .............. clear the picked DOF's binding
  --- PERFORM ---
  SPACE .......... start / stop RECORDING (always records from the start)
  P .............. play preview (no recording)
  L .............. load the ride's existing motion.csv into the buffer
  N .............. new / clear the whole motion buffer
  ENTER .......... save motion.csv into the ride folder
  ESC ............ quit

Only the axes you BOUND get recorded on a pass. Anything not bound keeps whatever
was already in the buffer, so you can LAYER: bind roll+pitch+yaw, record; then
clear those, bind surge+sway+heave, record again - the first pass is preserved.
"""
import os, sys, json, csv, subprocess, tempfile
import numpy as np
import cv2
import pygame

if getattr(sys, "frozen", False):                      # running as a bundled .exe
    HERE = os.path.dirname(sys.executable)
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
RIDES = os.path.join(HERE, "rides")

DOFS = ["surge", "sway", "heave", "roll", "pitch", "yaw"]
LIMITS = {"surge": 120.0, "sway": 120.0, "heave": 120.0,
          "roll": 20.0, "pitch": 18.0, "yaw": 20.0}
UNITS = {"surge": "mm", "sway": "mm", "heave": "mm",
         "roll": "deg", "pitch": "deg", "yaw": "deg"}
DEADZONE = 0.06

WIN_W, WIN_H = 1180, 900
VID_W, VID_H = 1120, 630          # video draw area
HUD_Y = VID_H + 24

import settings
FFMPEG = settings.FFMPEG


def load_map(path):
    m = {d: {"axis": None, "scale": 1.0, "invert": False} for d in DOFS}
    if os.path.exists(path):
        try:
            saved = json.load(open(path))
            for d in DOFS:
                if d in saved:
                    m[d].update(saved[d])
        except Exception:
            pass
    return m


def save_map(path, m):
    json.dump(m, open(path, "w"), indent=2)


def extract_audio(video_path, out_wav):
    try:
        subprocess.run([FFMPEG, "-y", "-i", video_path, "-vn",
                        "-ac", "2", "-ar", "44100", out_wav],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True)
        return os.path.exists(out_wav)
    except Exception:
        return False


class Recorder:
    def __init__(self, ride_key):
        self.ride = ride_key
        self.folder = os.path.join(RIDES, ride_key)
        self.video_path = os.path.join(self.folder, "video.mp4")
        self.csv_path = os.path.join(self.folder, "motion.csv")
        self.map_path = os.path.join(self.folder, "recorder_map.json")
        if not os.path.exists(self.video_path):
            sys.exit(f"No video at {self.video_path}")

        self.cap = cv2.VideoCapture(self.video_path)
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.nframes = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
        self.duration = self.nframes / self.fps

        self.map = load_map(self.map_path)
        self.buf = {d: np.zeros(self.nframes, dtype=np.float32) for d in DOFS}
        if os.path.exists(self.csv_path):
            self.load_csv()

        # pygame
        pygame.init()
        try:
            pygame.mixer.init()
        except Exception:
            pass
        self.screen = pygame.display.set_mode((WIN_W, WIN_H))
        pygame.display.set_caption(f"Motion Recorder - {ride_key}")
        self.font = pygame.font.SysFont("consolas", 18)
        self.big = pygame.font.SysFont("consolas", 26, bold=True)
        self.small = pygame.font.SysFont("consolas", 15)
        self.clock = pygame.time.Clock()

        pygame.joystick.init()
        self.js = None
        if pygame.joystick.get_count() > 0:
            self.js = pygame.joystick.Joystick(0)
            self.js.init()

        # audio
        self.have_audio = False
        self.wav = os.path.join(tempfile.gettempdir(), f"mr_{ride_key}.wav")
        if extract_audio(self.video_path, self.wav):
            try:
                pygame.mixer.music.load(self.wav)
                self.have_audio = True
            except Exception:
                self.have_audio = False

        # state
        self.mode = "perform"        # "setup" or "perform"
        self.picked = 0              # index into DOFS (setup)
        self.playing = False
        self.recording = False
        self.t0 = 0.0                # perf clock start (no-audio fallback)
        self.last_idx = -1
        self.cur_frame = None
        self.listening = False       # True right after picking a DOF, until it binds
        self.axis_ref = None         # baseline snapshot for bind-by-motion
        self.axis_peak = []          # max abs delta per axis while listening
        self.status = "Plug in your controller, press TAB to set axes."

    # ---------- csv ----------
    def load_csv(self):
        try:
            with open(self.csv_path) as f:
                rd = csv.reader(f)
                header = next(rd)
                idx = {}
                for c, name in enumerate(header):
                    for d in DOFS:
                        if name.startswith(d):
                            idx[d] = c
                rows = list(rd)
            n = min(len(rows), self.nframes)
            for d, c in idx.items():
                for i in range(n):
                    try:
                        self.buf[d][i] = float(rows[i][c])
                    except Exception:
                        pass
            self.status = f"Loaded existing motion.csv ({n} frames)."
        except Exception as e:
            self.status = f"Could not load csv: {e}"

    def save_csv(self):
        t = np.arange(self.nframes) / self.fps
        with open(self.csv_path, "w", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(["time_s"] + [f"{d}_{UNITS[d]}" for d in DOFS])
            for i in range(self.nframes):
                wr.writerow([f"{t[i]:.3f}"] +
                            [f"{self.buf[d][i]:.3f}" for d in DOFS])
        self.status = f"SAVED motion.csv  ({self.nframes} frames)"

    # ---------- joystick ----------
    def read_axes(self):
        if not self.js:
            return []
        return [self.js.get_axis(i) for i in range(self.js.get_numaxes())]

    def dof_value(self, d, axes):
        cfg = self.map[d]
        a = cfg["axis"]
        if a is None or a >= len(axes):
            return None
        v = axes[a]
        if abs(v) < DEADZONE:
            v = 0.0
        if cfg["invert"]:
            v = -v
        return float(np.clip(v * cfg["scale"], -1.0, 1.0)) * LIMITS[d]

    # ---------- video ----------
    def grab(self, idx):
        idx = max(0, min(self.nframes - 1, idx))
        cur = int(self.cap.get(cv2.CAP_PROP_POS_FRAMES))
        if idx != cur:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = self.cap.read()
        if ok:
            self.cur_frame = frame
        return self.cur_frame

    def start_playback(self, recording):
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        self.last_idx = -1
        self.recording = recording
        self.playing = True
        if self.have_audio:
            pygame.mixer.music.play()
        self.t0 = pygame.time.get_ticks() / 1000.0
        self.status = "RECORDING - perform the ride!" if recording else "Preview playing."

    def stop_playback(self):
        self.playing = False
        self.recording = False
        if self.have_audio:
            pygame.mixer.music.stop()
        self.status = "Stopped. ENTER to save, SPACE to record again."

    def clock_time(self):
        if self.have_audio:
            p = pygame.mixer.music.get_pos()
            if p >= 0:
                return p / 1000.0
        return pygame.time.get_ticks() / 1000.0 - self.t0

    # ---------- main loop ----------
    def run(self):
        running = True
        while running:
            for e in pygame.event.get():
                if e.type == pygame.QUIT:
                    running = False
                elif e.type == pygame.KEYDOWN:
                    running = self.on_key(e.key)
            axes = self.read_axes()

            if self.mode == "setup" and self.js:
                self.setup_bind(axes)

            if self.playing:
                t = self.clock_time()
                idx = int(t * self.fps)
                if idx >= self.nframes or (self.have_audio is False and t < 0):
                    self.stop_playback()
                else:
                    if self.recording:
                        for d in DOFS:
                            if self.map[d]["axis"] is None:
                                continue
                            val = self.dof_value(d, axes)
                            if val is None:
                                continue
                            lo = max(0, self.last_idx + 1)
                            self.buf[d][lo:idx + 1] = val
                    self.last_idx = idx
                    self.grab(idx)

            self.draw(axes)
            self.clock.tick(60)

        pygame.quit()
        self.cap.release()

    def setup_bind(self, axes):
        # Only while "listening" (just after picking a DOF). Watch how far each
        # axis moves from where it started; bind the ONE clear winner, then stop
        # so we don't keep re-grabbing a twitchy trigger axis.
        if not self.listening or not axes:
            return
        if self.axis_ref is None or len(self.axis_ref) != len(axes):
            self.axis_ref = list(axes)
            self.axis_peak = [0.0] * len(axes)
            return
        for i, v in enumerate(axes):
            self.axis_peak[i] = max(self.axis_peak[i], abs(v - self.axis_ref[i]))
        order = sorted(range(len(axes)), key=lambda i: self.axis_peak[i], reverse=True)
        top = order[0]
        second = self.axis_peak[order[1]] if len(order) > 1 else 0.0
        # need a big, clearly-dominant move so triggers/noise don't win
        if self.axis_peak[top] > 0.6 and (self.axis_peak[top] - second) > 0.3:
            self.map[self.picked_dof()]["axis"] = top
            save_map(self.map_path, self.map)
            self.listening = False
            self.status = f"BOUND {self.picked_dof()} <- axis {top}.  Pick another (1-6)."

    def picked_dof(self):
        return DOFS[self.picked]

    def on_key(self, k):
        if k == pygame.K_ESCAPE:
            return False
        if k == pygame.K_TAB:
            self.mode = "setup" if self.mode == "perform" else "perform"
            self.axis_ref = None
            self.listening = False
            self.status = ("SET AXES: press 1-6, then move ONLY that axis."
                           if self.mode == "setup" else "PERFORM mode.")
            return True

        if self.mode == "setup":
            shift = pygame.key.get_mods() & pygame.KMOD_SHIFT
            if pygame.K_1 <= k <= pygame.K_6:
                d = DOFS[k - pygame.K_1]
                if shift:
                    # Shift+number = UNBIND that DOF (so it is NOT recorded /
                    # zeroed next pass; its earlier data is kept).
                    self.map[d]["axis"] = None
                    self.listening = False
                    save_map(self.map_path, self.map)
                    self.status = f"UNBOUND {d} - it will be LEFT ALONE next pass."
                else:
                    self.picked = k - pygame.K_1
                    self.axis_ref = None
                    self.listening = True
                    self.status = f"Move ONLY the axis you want for {d}..."
            elif k == pygame.K_u:
                d = self.picked_dof()
                self.map[d]["axis"] = None
                self.listening = False
                save_map(self.map_path, self.map)
                self.status = f"UNBOUND {d} - it will be LEFT ALONE next pass."
            elif k == pygame.K_x:
                for d in DOFS:
                    self.map[d]["axis"] = None
                self.listening = False
                save_map(self.map_path, self.map)
                self.status = "Cleared ALL bindings. Press 1-6 to start."
            elif k == pygame.K_i:
                d = self.picked_dof()
                self.map[d]["invert"] = not self.map[d]["invert"]
                save_map(self.map_path, self.map)
                self.status = f"{d} invert = {self.map[d]['invert']}"
            elif k == pygame.K_LEFTBRACKET:
                d = self.picked_dof()
                self.map[d]["scale"] = max(0.1, round(self.map[d]["scale"] - 0.1, 2))
                save_map(self.map_path, self.map)
                self.status = f"{d} sensitivity {self.map[d]['scale']:.1f}"
            elif k == pygame.K_RIGHTBRACKET:
                d = self.picked_dof()
                self.map[d]["scale"] = min(2.0, round(self.map[d]["scale"] + 0.1, 2))
                save_map(self.map_path, self.map)
                self.status = f"{d} sensitivity {self.map[d]['scale']:.1f}"
            elif k == pygame.K_c:
                d = self.picked_dof()
                self.map[d]["axis"] = None
                save_map(self.map_path, self.map)
                self.status = f"{d} cleared"
            return True

        # perform mode
        if k == pygame.K_SPACE:
            if self.playing:
                self.stop_playback()
            else:
                self.start_playback(recording=True)
        elif k == pygame.K_p:
            if self.playing:
                self.stop_playback()
            else:
                self.start_playback(recording=False)
        elif k == pygame.K_l:
            self.load_csv()
        elif k == pygame.K_n:
            for d in DOFS:
                self.buf[d][:] = 0.0
            self.status = "Cleared motion buffer (unsaved)."
        elif k == pygame.K_RETURN:
            self.save_csv()
        return True

    # ---------- drawing ----------
    def draw(self, axes):
        self.screen.fill((16, 18, 22))
        # video
        if self.cur_frame is None:
            self.grab(0)
        if self.cur_frame is not None:
            rgb = self.cur_frame[:, :, ::-1]
            surf = pygame.surfarray.make_surface(rgb.swapaxes(0, 1))
            surf = pygame.transform.smoothscale(surf, (VID_W, VID_H))
            self.screen.blit(surf, (30, 12))
        # progress bar
        if self.nframes:
            frac = (self.last_idx + 1) / self.nframes if self.playing else 0
            pygame.draw.rect(self.screen, (40, 44, 50), (30, VID_H + 14, VID_W, 6))
            pygame.draw.rect(self.screen, (90, 200, 120),
                             (30, VID_H + 14, int(VID_W * frac), 6))

        # HUD
        y = HUD_Y
        rec = self.recording
        title = self.big.render(
            ("SET AXES" if self.mode == "setup" else "PERFORM"),
            True, (255, 210, 90) if self.mode == "setup" else (120, 200, 255))
        self.screen.blit(title, (30, y))
        js_txt = (self.js.get_name()[:34] if self.js else "NO CONTROLLER FOUND")
        self.screen.blit(self.font.render(js_txt, True,
                         (150, 255, 150) if self.js else (255, 100, 100)),
                         (220, y + 4))
        if rec:
            self.screen.blit(self.big.render("REC", True, (255, 60, 60)),
                             (WIN_W - 90, y))

        # DOF bars
        by = y + 42
        for i, d in enumerate(DOFS):
            cfg = self.map[d]
            live = self.dof_value(d, axes)
            shown = live if (live is not None and self.mode == "setup") else \
                (self.buf[d][max(0, self.last_idx)] if self.playing else
                 (live if live is not None else 0.0))
            frac = shown / LIMITS[d] if LIMITS[d] else 0
            frac = max(-1, min(1, frac))
            row = by + i * 34
            sel = (self.mode == "setup" and i == self.picked)
            col = (255, 230, 120) if sel else (200, 210, 220)
            label = f"{i+1} {d:5s}"
            self.screen.blit(self.font.render(label, True, col), (30, row))
            # bar
            bx, bw = 150, 360
            cx = bx + bw // 2
            pygame.draw.rect(self.screen, (35, 38, 44), (bx, row + 2, bw, 16))
            pygame.draw.line(self.screen, (70, 74, 80), (cx, row), (cx, row + 20))
            fillw = int((bw // 2) * frac)
            barcol = (90, 200, 120) if cfg["axis"] is not None else (90, 94, 100)
            if fillw >= 0:
                pygame.draw.rect(self.screen, barcol, (cx, row + 2, fillw, 16))
            else:
                pygame.draw.rect(self.screen, barcol, (cx + fillw, row + 2, -fillw, 16))
            # binding text
            if cfg["axis"] is None:
                bind = "unbound"
            else:
                bind = f"axis {cfg['axis']}  x{cfg['scale']:.1f}" + \
                       ("  INV" if cfg["invert"] else "")
            self.screen.blit(self.small.render(bind, True, (150, 160, 170)),
                             (bx + bw + 14, row + 2))

        # live raw axes (setup mode) - so you can SEE which axis is which
        if self.mode == "setup":
            ax0 = 720
            self.screen.blit(self.small.render("LIVE CONTROLLER AXES", True,
                             (180, 190, 200)), (ax0, by - 22))
            for i, v in enumerate(axes[:10]):
                row = by + i * 20
                win = self.listening and self.axis_peak and \
                    i == max(range(len(self.axis_peak)), key=lambda j: self.axis_peak[j])
                col = (255, 230, 120) if win else (170, 180, 190)
                self.screen.blit(self.small.render(f"ax{i}", True, col), (ax0, row))
                bx, bw = ax0 + 44, 200
                cx = bx + bw // 2
                pygame.draw.rect(self.screen, (35, 38, 44), (bx, row + 1, bw, 12))
                pygame.draw.line(self.screen, (70, 74, 80), (cx, row), (cx, row + 14))
                fw = int((bw // 2) * max(-1, min(1, v)))
                c2 = (255, 210, 90) if win else (120, 160, 200)
                if fw >= 0:
                    pygame.draw.rect(self.screen, c2, (cx, row + 1, fw, 12))
                else:
                    pygame.draw.rect(self.screen, c2, (cx + fw, row + 1, -fw, 12))
                self.screen.blit(self.small.render(f"{v:+.2f}", True, (140, 150, 160)),
                                 (bx + bw + 8, row))

        # help + status
        hy = by + len(DOFS) * 34 + 8
        if self.mode == "setup":
            help1 = "1-6 pick+bind   Shift+1-6 or U = UNBIND (keep its data)   I invert   [ ] sens   X clear all   TAB done"
        else:
            help1 = "SPACE record   P preview   L load   N new   ENTER save   TAB set axes   ESC quit"
        self.screen.blit(self.small.render(help1, True, (140, 150, 160)), (30, hy))
        self.screen.blit(self.font.render(self.status, True, (255, 235, 180)),
                         (30, hy + 26))
        pygame.display.flip()


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: py motion_recorder.py <ride-folder-name>")
    ride = sys.argv[1]
    Recorder(ride).run()


if __name__ == "__main__":
    main()
