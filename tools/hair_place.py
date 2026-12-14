# -*- coding: utf-8 -*-
"""Place a source hair part (Blender space) into HC head-local space and emit a fit json.

The transform is a similarity with a *fixed* axis swap (Blender Z-up, front -Y ->
HC Y-up, front +Z).  Scale comes from the two skulls' bounding boxes; translation puts the
source skull box onto the game skull box.  Those two numbers are the only free parameters
and they are printed, so a wrong placement is visible in the log, not only on screen.

Then every vertex that ends up inside the game skull (or closer than --clear mm to it) is
pushed out along the skull normal, and the clearance is re-measured -- a hair mod that
sinks into the scalp shows up as skin poking through the hair.

usage:
  python tools/hair_place.py --hair work/hair/src/f.json --src-head work/hair/src/src_head.npz \
      --game work/hair/src/hc_face.npz --bone cf_J_hairF_top --root-offset 0,-0.0281,-0.0055 \
      --out work/hair/fit/f.json [--scale 1.396] [--shift 0,0,0] [--clear 1.0] [--npz out.npz]
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mw.core import mesh as hm

# Blender (x, y, z) -> HC head-local (x, z, -y)
R0 = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])


def load_npz(p):
    d = np.load(p, allow_pickle=True)
    V = np.asarray(d["positions"], dtype=np.float64)
    T = np.asarray(d["triangles"], dtype=np.int64)
    if T.ndim == 1:
        T = T.reshape(-1, 3)
    return V, T


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hair", required=True, help="cloth_src_export json")
    ap.add_argument("--src-head", required=True)
    ap.add_argument("--game", required=True)
    ap.add_argument("--bone", required=True)
    ap.add_argument("--root-offset", default="0,0,0",
                    help="prefab root local position; mesh space = head space - this")
    ap.add_argument("--scale", default="auto")
    ap.add_argument("--shift", default="0,0,0", help="extra head-space shift in metres")
    ap.add_argument("--clear", type=float, default=1.0, help="min clearance to the skull, mm")
    ap.add_argument("--iters", type=int, default=4)
    ap.add_argument("--out", required=True)
    ap.add_argument("--npz", default=None)
    a = ap.parse_args()

    src = json.load(open(a.hair, encoding="utf-8"))
    P = np.asarray(src["verts"], dtype=np.float64)
    UV = np.asarray(src["uv"], dtype=np.float64)
    T = np.asarray(src["tris"], dtype=np.int64)

    Vs, _ = load_npz(a.src_head)
    Vg, Tg = load_npz(a.game)

    hs = float(Vs[:, 2].max() - Vs[:, 2].min())
    hg = float(Vg[:, 1].max() - Vg[:, 1].min())
    s = hg / hs if a.scale == "auto" else float(a.scale)
    lo_s, hi_s = Vs.min(0), Vs.max(0)
    lo_g, hi_g = Vg.min(0), Vg.max(0)
    t = (lo_g + hi_g) / 2 - s * R0 @ ((lo_s + hi_s) / 2)
    shift = np.array([float(x) for x in a.shift.split(",")])
    H = s * (P @ R0.T) + t + shift

    q = hm.SurfaceQuery(Vg, Tg)
    d, cp, nrm, ti = q.signed(H)
    mesh_off = np.array([float(x) for x in a.root_offset.split(",")])

    def report(tag):
        print("%s> signed distance to game skull (mm): p0 %.2f p1 %.2f p50 %.2f p95 %.2f max %.2f | "
              "inside %d, <%.1fmm %d"
              % (tag, d.min() * 1000, np.percentile(d, 1) * 1000, np.percentile(d, 50) * 1000,
                 np.percentile(d, 95) * 1000, d.max() * 1000, int((d < 0).sum()),
                 a.clear, int((d < a.clear / 1000).sum())))

    print("PLACE> scale %.5f (src head h %.4f, game h %.4f)  t %s  shift %s"
          % (s, hs, hg, np.round(t, 5), shift))
    report("RAW")

    # push out of the skull: iterative, because moving a vertex changes its nearest surface point
    clear = a.clear / 1000.0
    moved = 0
    for it in range(a.iters):
        bad = d < clear
        if not bad.any():
            break
        delta = (clear - d[bad])[:, None] * nrm[bad]
        H[bad] += delta
        moved += int(bad.sum())
        d, cp, nrm, ti = q.signed(H)
        report("PUSH%d" % (it + 1))
    print("PLACE> pushed %d vertices (incl. repeats), max move %.2f mm"
          % (moved, 0.0))

    fit = {
        "positions": (H - mesh_off).tolist(),
        "uv0": UV.tolist(),
        "triangles": T.tolist(),
        "weights4": [[[1.0, a.bone], [0.0, a.bone], [0.0, a.bone], [0.0, a.bone]]] * len(H),
        "bones": [a.bone],
    }
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(fit, open(a.out, "w", encoding="utf-8"))
    meta = {"scale": s, "t": t.tolist(), "shift": shift.tolist(), "mesh_offset": mesh_off.tolist(),
            "clear_mm": a.clear, "verts": int(len(H)),
            "dist_mm": {"min": float(d.min() * 1000), "p1": float(np.percentile(d, 1) * 1000),
                        "p50": float(np.percentile(d, 50) * 1000),
                        "p95": float(np.percentile(d, 95) * 1000),
                        "max": float(d.max() * 1000)},
            "inside": int((d < 0).sum())}
    json.dump(meta, open(a.out.replace(".json", "_meta.json"), "w", encoding="utf-8"), indent=1)
    print("PLACE> wrote", a.out)

    if a.npz:
        np.savez_compressed(a.npz, positions=H, triangles=T, uv0=UV)
        print("PLACE> wrote", a.npz)


if __name__ == "__main__":
    main()