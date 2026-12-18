"""themepark_motion.py - turn a raw 6-DOF csv into LARGE, SMOOTH, SWOOPING theme-park motion.
Heavy zero-phase low-pass (no snapping, esp. yaw) + gentle washout (no drift) +
expand each axis to use the H6 envelope. Input/output columns:
  time_s,surge_mm,sway_mm,heave_mm,roll_deg,pitch_deg,yaw_deg[,traction]
"""
import sys, csv, numpy as np
from scipy.signal import butter, filtfilt
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt

src, out = sys.argv[1], sys.argv[2]

rows = list(csv.DictReader(open(src, newline="")))
t = np.array([float(r["time_s"]) for r in rows])
fps = 1.0 / np.median(np.diff(t))
def col(name, alt):
    return np.array([float(r.get(name, r.get(alt, 0.0))) for r in rows])
ax = {
    "surge": col("surge_mm","surge"), "sway": col("sway_mm","sway"),
    "heave": col("heave_mm","heave"), "roll": col("roll_deg","roll"),
    "pitch": col("pitch_deg","pitch"), "yaw": col("yaw_deg","yaw"),
    "traction": col("traction","traction"),
}

# per-axis: (low-pass Hz = smoothness, high-pass Hz = washout, target, hard limit)
# yaw gets the lowest low-pass so it SWOOPS and never snaps. tilts hold longer (low hp).
CFG = {
    "surge": (0.80, 0.05, 100.0, 120.0),
    "sway":  (0.90, 0.04,  95.0, 120.0),
    "heave": (0.65, 0.05, 100.0, 120.0),
    "roll":  (1.0, 0.025, 14.0,  18.0),
    "pitch": (0.9, 0.025, 15.0,  18.0),
    "yaw":   (0.65,0.030, 12.0,  16.0),
    "traction":(0.8,0.06, 0.82,   1.0),
}
ny = fps / 2.0
def bp(x, hp, lp):
    b, a = butter(2, [hp/ny, min(lp, ny*0.9)/ny], btype="band")
    return filtfilt(b, a, x)
def movavg(x, s):
    w = max(1, int(s*fps)); return np.convolve(x, np.ones(w)/w, mode="same")

n = len(t)
# ease in/out so the ride starts & ends centred (1.2s cosine ramp)
ramp = np.ones(n); L = int(1.2*fps)
if L > 1:
    e = 0.5 - 0.5*np.cos(np.linspace(0, np.pi, L))
    ramp[:L] = e; ramp[-L:] = e[::-1]

res = {}
print(f"fps={fps:.1f}  n={n}  dur={t[-1]:.1f}s")
for k,(lp,hp,tgt,hard) in CFG.items():
    x = bp(ax[k], hp, lp)                 # smooth swoops, washed out (no drift)
    peak = np.percentile(np.abs(x), 99) or 1e-6
    x = x * (tgt/peak)                    # scale so the big beats reach the target
    y = hard * np.tanh(x/hard)            # soft-limit into the envelope (no hard clip)
    y = movavg(y, 0.10) * ramp            # final de-kink + ease in/out
    res[k] = y
    print(f"  {k:8s} peak {np.max(np.abs(y)):6.1f} / rms {np.sqrt(np.mean(y**2)):5.1f}  (hard {hard})")

cols = ["surge","sway","heave","roll","pitch","yaw","traction"]
hdr  = {"surge":"surge_mm","sway":"sway_mm","heave":"heave_mm",
        "roll":"roll_deg","pitch":"pitch_deg","yaw":"yaw_deg","traction":"traction"}
with open(out,"w",newline="") as f:
    w = csv.writer(f); w.writerow(["time_s"]+[hdr[c] for c in cols])
    for i in range(n):
        w.writerow([f"{t[i]:.3f}"]+[f"{res[c][i]:.3f}" for c in cols])
print("wrote", out)

# preview
units={"surge":"mm","sway":"mm","heave":"mm","roll":"deg","pitch":"deg","yaw":"deg","traction":""}
lim={"surge":120,"sway":120,"heave":120,"roll":18,"pitch":18,"yaw":16,"traction":1}
fig,axs=plt.subplots(len(cols),1,figsize=(12,12),sharex=True)
for a,c in zip(axs,cols):
    a.plot(t,res[c],lw=0.8,color="#1a66ff")
    a.axhline(lim[c],color="r",ls=":",lw=0.6); a.axhline(-lim[c],color="r",ls=":",lw=0.6)
    a.set_ylabel(f"{c}\n({units[c]})"); a.grid(alpha=.3)
axs[-1].set_xlabel("time (s)"); fig.suptitle("Theme-park 6-DOF motion (red = rig limit)")
fig.tight_layout(); fig.savefig(out.rsplit(".",1)[0]+"-preview.png",dpi=90)
print("wrote preview")
