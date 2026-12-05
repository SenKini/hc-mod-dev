# -*- coding: utf-8 -*-
"""Fit the source-model -> HC-body similarity (s, t) from the bare-leg silhouette.

The garment lines in this workspace calibrated `s` from joint anchors, which needs a
skeleton on both sides.  For a stripped source (a leg-wear-only .blend) the only shared
evidence left is bare skin, so this fits the one shape both models certainly have: the leg's
cross-section width/depth profile from the ankle to the thigh.

The source profile is measured in source units, the HC profile in metres, and the fit
searches (s, t) that make the two curves overlap.  Residual and the landmark heights are
printed so a bad fit cannot pass unnoticed.

usage:
  python tools/leg_fit.py --src work/socks/body_src.json --side L --axis z \
      --game work/verify/body.npz --out work/socks/legfit.json
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hcmesh as hm  # noqa: E402


def dense_points(V, T, per_m2=60000.0, cap=400000):
    """Area-proportional surface samples (random barycentric per triangle)."""
    cr = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    area = 0.5 * np.linalg.norm(cr, axis=1)
    n = np.maximum(1, np.minimum(np.round(area * per_m2), 400).astype(int))
    idx = np.repeat(np.arange(len(T)), n)
    rng = np.random.default_rng(7)
    a, b = rng.random((len(idx), 2)).T
    over = a + b > 1
    a[over], b[over] = 1 - a[over], 1 - b[over]
    tri = T[idx]
    P = V[tri[:, 0]] * (1 - a - b)[:, None] + V[tri[:, 1]] * a[:, None] + V[tri[:, 2]] * b[:, None]
    if len(P) > cap:
        P = P[np.linspace(0, len(P) - 1, cap).astype(int)]
    return P


def profile(P, ax, band, hmin, hmax, lat, dep):
    """Width (lateral extent) and depth (front-back extent) per band of the height axis."""
    h = P[:, ax]
    rows = []
    for h0 in np.arange(hmin, hmax - band, band):
        m = (h >= h0) & (h < h0 + band)
        if m.sum() < 30:
            continue
        b = P[m]
        rows.append((0.5 * (h0 + h0 + band), b[:, lat].max() - b[:, lat].min(),
                     b[:, dep].max() - b[:, dep].min(), int(m.sum()),
                     b[:, lat].mean(), b[:, dep].mean()))
    return np.array(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--side", default="L", help="source leg: L = +x, R = -x")
    ap.add_argument("--axis", default="z", help="the source's height axis")
    ap.add_argument("--lateral", default="x")
    ap.add_argument("--depth", default="y")
    ap.add_argument("--game", required=True)
    ap.add_argument("--game-side", default="plus", choices=("plus", "minus", "both"))
    ap.add_argument("--band", type=float, default=0.004)
    ap.add_argument("--src-lo", type=float, default=0.15)
    ap.add_argument("--src-hi", type=float, default=0.75)
    ap.add_argument("--game-lo", type=float, default=0.03)
    ap.add_argument("--game-hi", type=float, default=0.86)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    d = json.load(open(a.src, encoding="utf-8"))
    V = np.array(d["verts"], float)
    T = np.array(d["tris"], int)
    MT = np.array(d["tri_mat"], int)
    mats = d["materials"]
    # bare skin only: the leg silhouette of a body, not of a garment
    keep_mat = [i for i, m in enumerate(mats) if m in ("皮肤", "skin", "Skin")]
    if not keep_mat:
        sys.exit("no skin material in %s (have %s)" % (a.src, mats))
    sel = np.isin(MT, keep_mat)
    V, T = V, T[sel]
    sgn = 1.0 if a.side == "L" else -1.0
    lat = "xyz".index(a.lateral)
    if a.lateral == "x":
        T = T[(V[T][:, :, lat] * sgn > 0.015).all(axis=1)]
    used = np.unique(T)
    remap = -np.ones(len(V), np.int64)
    remap[used] = np.arange(len(used))
    V, T = V[used], remap[T]
    Ps = dense_points(V, T)
    if a.lateral == "x":
        Ps = Ps[Ps[:, lat] * sgn > 0.015]
    print("SRC %s skin %d verts / %d tris -> %d samples, height %.3f..%.3f"
          % (os.path.basename(a.src), len(V), len(T), len(Ps), Ps[:, 2].min(), Ps[:, 2].max()))

    b = hm.load_npz(a.game)
    GV, GT = b["V"], b["T"]
    if a.game_side == "plus":
        GT = GT[(GV[GT][:, :, 0] > 0.015).all(axis=1)]
    elif a.game_side == "minus":
        GT = GT[(GV[GT][:, :, 0] < -0.015).all(axis=1)]
    used = np.unique(GT)
    remap = -np.ones(len(GV), np.int64)
    remap[used] = np.arange(len(used))
    GV, GT = GV[used], remap[GT]
    Pg = dense_points(GV, GT)
    if a.game_side == "plus":
        Pg = Pg[Pg[:, 0] > 0.015]
    elif a.game_side == "minus":
        Pg = Pg[Pg[:, 0] < -0.015]
    print("GAME %s leg %d verts / %d tris -> %d samples, y %.3f..%.3f"
          % (os.path.basename(a.game), len(GV), len(GT), len(Pg), Pg[:, 1].min(), Pg[:, 1].max()))

    # profiles: source in source units, game in metres; both use their own height axis
    sp = profile(Ps, "xyz".index(a.axis), a.band, a.src_lo, a.src_hi, lat, "xyz".index(a.depth))
    gp = profile(Pg, 1, a.band, a.game_lo, a.game_hi, 0, 2)
    # the source leg is only sampled where bare skin exists; keep the band both cover
    print("SRC profile %d bands, GAME profile %d bands" % (len(sp), len(gp)))
    hs, ws, dw = sp[:, 0], sp[:, 1], sp[:, 2]
    hg, wg, dg = gp[:, 0], gp[:, 1], gp[:, 2]

    # only fit where the source has real leg (above the sock/ankle, below the pelvis)
    ok = (hs > np.percentile(hs, 8)) & (hs < np.percentile(hs, 92))
    spf = sp[ok]
    hs, ws, dw = hs[ok], ws[ok], dw[ok]

    def score(s, t):
        hh = s * hs + t
        if hh.min() < hg.min() or hh.max() > hg.max():
            return 1e9
        wi = np.interp(hh, hg, wg)
        di = np.interp(hh, hg, dg)
        return float(np.sqrt(np.mean((s * ws - wi) ** 2 + (s * dw - di) ** 2)))

    best = None
    for s in np.arange(1.15, 1.501, 0.0025):
        for t in np.arange(-0.30, 0.101, 0.0025):
            sc = score(s, t)
            if best is None or sc < best[0]:
                best = (sc, s, t)
    sc, s, t = best
    print("FIT> s=%.4f  t=%.4f  rms=%.2f mm" % (s, t, sc * 1000))
    # local refinement
    for _ in range(3):
        for dsx in (-0.002, -0.001, 0.0, 0.001, 0.002):
            for dt in (-0.002, -0.001, 0.0, 0.001, 0.002):
                sc2 = score(s + dsx, t + dt)
                if sc2 < sc:
                    sc, s, t = sc2, s + dsx, t + dt
    print("FIT> refined s=%.4f  t=%.4f  rms=%.2f mm" % (s, t, sc * 1000))
    for h0 in np.arange(np.floor(hs.min() * 10) / 10, hs.max(), 0.05):
        m = np.abs(hs - h0) < 0.025
        if not m.any():
            continue
        hh = s * hs[m] + t
        print("  src z %.3f -> y %.3f  w src %6.1f mm -> game %6.1f mm   d %6.1f -> %6.1f"
              % (hs[m].mean(), hh.mean(), s * ws[m].mean() * 1000, np.interp(hh.mean(), hg, wg) * 1000,
                 s * dw[m].mean() * 1000, np.interp(hh.mean(), hg, dg) * 1000))
    # lateral / depth offsets: match the leg's centre line, not just its extents
    tx = tz = None
    if len(sp) and len(gp):
        allc = []
        for h0 in np.arange(hs.min() + 0.02, hs.max() - 0.02, 0.03):
            m = np.abs(hs - h0) < 0.015
            if m.sum() < 2:
                continue
            cx, cy, cz = spf[m, 4].mean(), hs[m].mean(), spf[m, 5].mean()
            gy = s * cy + t
            gx = np.interp(gy, hg, gp[:, 4])
            gz = np.interp(gy, hg, gp[:, 5])
            allc.append((gx + s * cx, gz + s * cz))
        if allc:
            tx = float(np.median([c[0] for c in allc]))
            tz = float(np.median([c[1] for c in allc]))
            sx = float(np.std([c[0] for c in allc]))
            sz = float(np.std([c[1] for c in allc]))
            print("CENTRE> tx=%.4f (sd %.4f)  tz=%.4f (sd %.4f)  from %d bands"
                  % (tx, sx, tz, sz, len(allc)))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"s": s, "t": [tx, t, tz] if tx is not None else t,
                       "A": [[-1, 0, 0], [0, 0, 1], [0, -1, 0]], "rms_mm": sc * 1000, "axis": "mx,z,my",
                       "src": a.src, "game": a.game,
                       "src_profile": sp.tolist(), "game_profile": gp.tolist()}, f, indent=1)
        print("LEGFIT> ->", a.out)


if __name__ == "__main__":
    main()
