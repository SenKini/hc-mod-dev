# -*- coding: utf-8 -*-
"""Leg silhouette profile: measure the leg's width/extent per height band and report the
anatomical landmarks (thigh, knee, calf, ankle, sole).

Why: the scale `s` between the source model and the HC body must be *measured*, not fitted by
an optimiser that can absorb body differences.  A bare-skin leg (no garment clearance) gives
one honest number per direction: the distance between two mesh-derived landmarks.

usage:
  python tools/leg_profile.py --mesh work/socks/body_src.json --side L --out work/socks/prof_src.json
  python tools/leg_profile.py --mesh work/verify/body.npz --side L --out work/socks/prof_game.json

  --side L   source space: +x is the character's left; HC space: the character's left is -x
  --axis y   the band axis (default y: HC is Y-up; source JSON is Z-up so pass --axis z)
  --band 0.01 band height
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hcmesh as hm  # noqa: E402


def load_any(path):
    if path.endswith(".npz"):
        d = np.load(path, allow_pickle=True)
        return d["positions"].astype(float), d["triangles"].astype(int).reshape(-1, 3)
    d = json.load(open(path, encoding="utf-8"))
    return np.array(d["verts"], float), np.array(d["tris"], int)


def profile(V, T, axis, side, band, lo, hi, lateral, depth):
    ax = "xyz".index(axis)
    # lateral = the axis that carries the left/right sign in this space
    lat = "xyz".index(lateral)
    dep = "xyz".index(depth)
    # keep one leg: cluster by sign of the lateral coordinate around the mean of the leg region
    m = (V[:, ax] > lo) & (V[:, ax] < hi)
    v = V[m]
    if len(v) < 20:
        raise SystemExit("no verts in the band range")
    # one side: use the sign with more mass among the low band (feet are the most lateral point)
    sgn = 1.0 if side == "L" else -1.0
    if "L" in side or "R" in side:
        v = v[v[:, lat] * sgn > 0]
    rows = []
    y0 = v[:, ax].min()
    y1 = v[:, ax].max()
    edges = np.arange(y0, y1 + band, band)
    for i in range(len(edges) - 1):
        mm = (v[:, ax] >= edges[i]) & (v[:, ax] < edges[i + 1])
        if mm.sum() < 4:
            continue
        b = v[mm]
        rows.append({"h": float(0.5 * (edges[i] + edges[i + 1])), "n": int(mm.sum()),
                     "w": float(b[:, lat].max() - b[:, lat].min()),
                     "d": float(b[:, dep].max() - b[:, dep].min()),
                     "c": float(b[:, lat].mean()), "cz": float(b[:, dep].mean())})
    return rows


def landmarks(rows):
    """knee = width local min in the upper half; calf = width max below it; ankle = min below calf."""
    if len(rows) < 8:
        return {}
    h = np.array([r["h"] for r in rows])
    w = np.array([r["w"] for r in rows])
    out = {}
    top = h.max()
    # smooth
    k = np.ones(5) / 5.0
    ws = np.convolve(w, k, mode="same")
    # calf: max width in the lower 40%
    low = h < top - 0.55 * (top - h.min())
    if low.sum() > 3:
        i = np.argmax(np.where(low, ws, -1))
        out["calf"] = {"h": float(h[i]), "w": float(ws[i])}
        # knee: min width between calf and top
        up = h > h[i] + 0.05
        if up.sum() > 3:
            j = np.argmin(np.where(up, ws, 1e9))
            out["knee"] = {"h": float(h[j]), "w": float(ws[j])}
        # ankle: min below the calf
        dn = h < h[i] - 0.05
        if dn.sum() > 3:
            m = np.argmin(np.where(dn, ws, 1e9))
            out["ankle"] = {"h": float(h[m]), "w": float(ws[m])}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--side", default="L")
    ap.add_argument("--axis", default="y")
    ap.add_argument("--lateral", default="x")
    ap.add_argument("--depth", default="z")
    ap.add_argument("--band", type=float, default=0.01)
    ap.add_argument("--lo", type=float, default=0.0)
    ap.add_argument("--hi", type=float, default=1.0)
    ap.add_argument("--out", default=None)
    ap.add_argument("--csv", default=None)
    a = ap.parse_args()

    V, T = load_any(a.mesh)
    rows = profile(V, T, a.axis, a.side, a.band, a.lo, a.hi, a.lateral, a.depth)
    lm = landmarks(rows)
    print("MESH %s side=%s bands=%d" % (a.mesh, a.side, len(rows)))
    for r in rows[::2]:
        print("  h=%.3f w=%.3f d=%.3f n=%d" % (r["h"], r["w"], r["d"], r["n"]))
    for k, v in lm.items():
        print("LANDMARK %-6s h=%.4f w=%.4f" % (k, v["h"], v["w"]))
    if a.csv:
        with open(a.csv, "w", encoding="utf-8") as f:
            f.write("h,w,d,n\n")
            for r in rows:
                f.write("%.4f,%.4f,%.4f,%d\n" % (r["h"], r["w"], r["d"], r["n"]))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"mesh": a.mesh, "side": a.side, "rows": rows, "landmarks": lm}, f, indent=1)
        print("PROFILE> ->", a.out)


if __name__ == "__main__":
    main()
