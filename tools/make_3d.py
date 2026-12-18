"""make_3d.py - convert a 2D ride video into a side-by-side (SBS) stereo 3D video
using local AI monocular depth (Depth-Anything V2) + depth-image warping (DIBR).
Zero cloud: runs on the local GPU.

  py tools/make_3d.py IN.mp4 OUT_sbs.mp4                 # full convert
  py tools/make_3d.py IN.mp4 OUT_sbs.mp4 --test 5        # write 5 preview frames only
  py tools/make_3d.py IN.mp4 OUT_sbs.mp4 --maxdisp 28    # total stereo separation in px

Output = 2*width x height (full SBS: left | right). Audio is muxed back afterwards
by the caller (or with --mux). A-Frame plays it with the config "stereo":"sbs".
"""
import sys, os, argparse, subprocess, numpy as np, cv2, torch
from transformers import AutoImageProcessor, AutoModelForDepthEstimation

ap = argparse.ArgumentParser()
ap.add_argument("inp"); ap.add_argument("out")
ap.add_argument("--maxdisp", type=float, default=28.0)   # total px separation @ source width
ap.add_argument("--test", type=int, default=0)           # N>0 = only preview N frames
ap.add_argument("--batch", type=int, default=6)
ap.add_argument("--ema", type=float, default=0.35)       # disparity temporal smoothing (anti-flicker)
ap.add_argument("--model", default="depth-anything/Depth-Anything-V2-Small-hf")
args = ap.parse_args()

dev = "cuda" if torch.cuda.is_available() else "cpu"
print(f"device: {dev}  model: {args.model}")
proc = AutoImageProcessor.from_pretrained(args.model)
model = AutoModelForDepthEstimation.from_pretrained(args.model).to(dev).eval()
if dev == "cuda": model = model.half()

cap = cv2.VideoCapture(args.inp)
fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)); H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
NF = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
print(f"in: {W}x{H} @ {fps:.2f}fps  {NF} frames")

# fixed remap grids (x/y) we offset per-frame by the disparity
gx, gy = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))

def depth_batch(frames_rgb):
    """returns list of float32 HxW disparity-ish maps normalized 0..1 (1=nearest)."""
    with torch.no_grad():
        inp = proc(images=frames_rgb, return_tensors="pt").to(dev)
        if dev == "cuda":
            inp = {k: (v.half() if v.dtype == torch.float32 else v) for k, v in inp.items()}
        pred = model(**inp).predicted_depth        # (B,h,w), higher = nearer (disparity)
        pred = torch.nn.functional.interpolate(pred.unsqueeze(1).float(), size=(H, W),
                                               mode="bicubic", align_corners=False).squeeze(1)
    out = []
    for d in pred.cpu().numpy():
        lo, hi = np.percentile(d, 2), np.percentile(d, 98)
        out.append(np.clip((d - lo) / (hi - lo + 1e-6), 0, 1))
    return out

def make_sbs(bgr, disp01, prev_disp):
    """DIBR: shift near pixels outward per eye via backward remap (holes replicated)."""
    disp = disp01 * args.maxdisp
    if prev_disp is not None:
        disp = args.ema * prev_disp + (1 - args.ema) * disp     # anti-flicker
    half = disp * 0.5
    # Left-eye camera sits LEFT of centre -> near objects shift RIGHT in its view, so we
    # backward-sample at (x - half). Right eye mirrors. This gives crossed parallax
    # (near objects pop toward you). If depth ever looks inverted, swap these two signs.
    left  = cv2.remap(bgr, gx - half, gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    right = cv2.remap(bgr, gx + half, gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return np.hstack([left, right]), disp

# ---- test mode: dump a few previews and exit ----
if args.test:
    os.makedirs("f3d_test", exist_ok=True)
    prev = None; step = max(1, NF // (args.test + 1))
    for k in range(args.test):
        cap.set(cv2.CAP_PROP_POS_FRAMES, step * (k + 1))
        ok, bgr = cap.read()
        if not ok: break
        d = depth_batch([cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)])[0]
        sbs, prev = make_sbs(bgr, d, None)
        cv2.imwrite(f"f3d_test/depth_{k}.png", (d * 255).astype(np.uint8))
        cv2.imwrite(f"f3d_test/sbs_{k}.jpg", cv2.resize(sbs, (1920, 540)))
    print(f"wrote {args.test} previews to f3d_test/ (depth_*.png, sbs_*.jpg)")
    sys.exit(0)

# ---- full run: encode via ffmpeg pipe (rawvideo -> h264), then mux audio ----
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import settings
FF = settings.FFMPEG
if not os.path.exists(FF): FF = "ffmpeg"
tmp = args.out + ".noaudio.mp4"
enc = subprocess.Popen(
    [FF, "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{2*W}x{H}", "-r", f"{fps}",
     "-i", "-", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
     "-pix_fmt", "yuv420p", "-movflags", "+faststart", tmp],
    stdin=subprocess.PIPE)

prev = None; i = 0; batch = []
def flush(batch_frames):
    global prev
    rgbs = [cv2.cvtColor(f, cv2.COLOR_BGR2RGB) for f in batch_frames]
    for f, d in zip(batch_frames, depth_batch(rgbs)):
        sbs, prev = make_sbs(f, d, prev)
        enc.stdin.write(sbs.tobytes())

while True:
    ok, bgr = cap.read()
    if not ok: break
    batch.append(bgr); i += 1
    if len(batch) >= args.batch:
        flush(batch); batch = []
    if i % 300 == 0: print(f"  ...{i}/{NF}  ({i/fps:.0f}s)")
if batch: flush(batch)
cap.release(); enc.stdin.close(); enc.wait()
print("video done, muxing audio...")
subprocess.run([FF, "-y", "-i", tmp, "-i", args.inp, "-map", "0:v", "-map", "1:a?",
                "-c", "copy", "-movflags", "+faststart", args.out], check=False)
os.remove(tmp)
print("wrote", args.out)
