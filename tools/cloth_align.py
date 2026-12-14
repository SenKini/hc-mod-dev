# -*- coding: utf-8 -*-
"""Similarity alignment of a source garment to the HC body.

Only a uniform scale + translation is allowed (rotation is fixed by the Z-up -> Y-up
mapping), so the garment's own shape is preserved exactly; anything the body still
protrudes into is left to the local offset repair step.

usage:
  python tools/cloth_align.py --src work/art/top_src.json --body work/geom/body.npz \
      --out work/fit/top_align.json [--s 1.0 --ty 0.241] [--float-tol 0.02]

Cost:  penetration  max(0, -sd)^2 * w_pen        (garment under the skin)
       floating     max(0, sd - tol)^2 * w_float  (garment away from the skin)
       scale prior  (s - 1)^2 * w_prior
The body is the reference surface; the garment is the query.
"""
import argparse
import json
import os
import sys

import numpy as np
from scipy.optimize import minimize

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
from mw.core import mesh as hm


def to_game(V, s, t):
    return np.stack([V[:, 0], V[:, 2], -V[:, 1]], axis=1) * s + np.asarray(t)


def to_game_aniso(V, sx, sy, sz, t):
    M = np.stack([V[:, 0], V[:, 2], -V[:, 1]], axis=1)
    return M * np.array([sx, sy, sz]) + np.asarray(t)


def cost_factory(sq, V, w_pen, w_float, tol, w_prior, s_lo, s_hi, log, aniso=None):
    """aniso = (sx, sy, sz) as a 3-vector, or None for a single uniform scale.

    A different body is not a scaled copy of the source body: its girth and its height do
    not grow by the same factor.  Allowing three independent scales keeps the map affine,
    so the garment's shape is still preserved exactly (an affine map cannot tear or crease
    anything) while the girth can follow the body and the height stays where it belongs.
    """
    state = {"n": 0}

    def decompose(x):
        if aniso is None:
            s = float(np.exp(x[0]))
            return np.array([s, s, s]), x[1:4]
        return np.exp(x[0:3]), x[3:6]

    def cost(x):
        sc, t = decompose(x)
        pen = 0.0
        for k in range(3):
            if sc[k] < s_lo or sc[k] > s_hi:
                pen += 1e3 * (min(abs(sc[k] - s_lo), abs(sc[k] - s_hi)) ** 2)
        P = to_game_aniso(V, sc[0], sc[1], sc[2], t)
        sd = sq.signed(P)[0]
        p = np.clip(-sd, 0, None)
        f = np.clip(sd - tol, 0, None)
        if aniso is None:
            prior = w_prior * (sc[0] - 1.0) ** 2
        else:
            prior = w_prior * float(np.sum((np.log(sc / np.exp(np.mean(np.log(sc)))) ) ** 2))
        c = w_pen * np.mean(p ** 2) + w_float * np.mean(f ** 2) + prior
        state["n"] += 1
        if log and state["n"] % 25 == 0:
            print("  eval %3d  s=(%.3f,%.3f,%.3f) t=(%.4f,%.4f,%.4f)  cost=%.3e  pen_max=%.1fmm  pen_frac=%.3f"
                  % (state["n"], *sc, *t, c + pen, -sd.min() * 1000, (sd < -0.001).mean()))
        return c + pen
    return cost


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--body", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--s", type=float, default=1.0)
    ap.add_argument("--tx", type=float, default=0.0)
    ap.add_argument("--ty", type=float, default=0.241)
    ap.add_argument("--tz", type=float, default=0.0)
    ap.add_argument("--float-tol", type=float, default=0.02)
    ap.add_argument("--w-pen", type=float, default=1.0)
    ap.add_argument("--w-float", type=float, default=0.02)
    ap.add_argument("--w-prior", type=float, default=0.5)
    ap.add_argument("--s-lo", type=float, default=0.97)
    ap.add_argument("--s-hi", type=float, default=1.03)
    ap.add_argument("--no-scale", action="store_true", help="lock s to the value given by --s")
    ap.add_argument("--aniso", action="store_true",
                    help="fit three independent scales (girth x, height y, girth z) instead of one; "
                         "an affine fit still preserves the shape exactly")
    ap.add_argument("--grid", action="store_true", help="print a coarse grid table first")
    a = ap.parse_args()

    g = hm.load_src(a.src)
    b = hm.load_npz(a.body)
    V = g["V"]
    sq = hm.SurfaceQuery(b["V"], b["T"])
    # material subsets: everything except the free-hanging back skirt
    loose = {i for i, n in enumerate(g["mats"]) if n in ("裙后",)}
    keep_v = np.unique(g["T"][~np.isin(g["tri_mat"], list(loose))]) if loose else np.arange(len(V))
    Vs = V[keep_v]

    if a.grid:
        print("%-6s %-7s %-7s %-7s %10s %9s %9s" % ("s", "ty", "tz", "tx", "cost", "pen%", "penmax_mm"))
        for s in (0.98, 0.99, 1.0, 1.01, 1.02):
            for dy in (-0.01, 0.0, 0.01):
                for dz in (-0.02, 0.0, 0.02):
                    P = to_game(Vs, s, np.array([a.tx, a.ty + dy, a.tz + dz]))
                    sd = sq.signed(P)[0]
                    p = np.clip(-sd, 0, None)
                    print("%-6.3f %-7.4f %-7.4f %-7.4f %10.3e %9.3f %9.1f"
                          % (s, a.ty + dy, a.tz + dz, a.tx,
                             a.w_pen * np.mean(p ** 2), (sd < -0.001).mean() * 100,
                             -sd.min() * 1000))

    x0 = np.array([np.log(a.s), a.tx, a.ty, a.tz])
    cost = cost_factory(sq, Vs, a.w_pen, a.w_float, a.float_tol, a.w_prior, a.s_lo, a.s_hi, True)
    if a.aniso:
        x0 = np.r_[np.log([a.s, a.s, a.s]), a.tx, a.ty, a.tz]
        cost = cost_factory(sq, Vs, a.w_pen, a.w_float, a.float_tol, a.w_prior, a.s_lo, a.s_hi,
                            True, aniso=True)
        res = minimize(cost, x0, method="Nelder-Mead",
                       options={"xatol": 1e-5, "fatol": 1e-9, "maxiter": 4000})
        x = res.x
        sc, t = np.exp(x[0:3]), x[3:6]
        P = to_game_aniso(V, sc[0], sc[1], sc[2], t)
        sd = sq.signed(P)[0]
        print("ALIGN> sx=%.6f sy=%.6f sz=%.6f t=(%.6f, %.6f, %.6f) cost=%.4e" % (*sc, *t, res.fun))
        print("ALIGN> penetration verts %d (%.2f%%)  max %.1f mm  mean %.2f mm"
              % ((sd < -0.001).sum(), (sd < -0.001).mean() * 100, -sd.min() * 1000,
                 -sd[sd < 0].mean() * 1000 if (sd < 0).any() else 0))
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        json.dump({"sx": float(sc[0]), "sy": float(sc[1]), "sz": float(sc[2]),
                   "tx": float(t[0]), "ty": float(t[1]), "tz": float(t[2]),
                   "cost": float(res.fun),
                   "order": "p_game = (sx*x, sy*z, -sz*y) + t",
                   "score": {"pen_verts": int((sd < -0.001).sum()),
                             "pen_max": float(-sd.min()),
                             "sd_median": float(np.median(sd))}},
                  open(a.out, "w", encoding="utf-8"), indent=1)
        print("ALIGN> wrote", a.out)
        return
    if a.no_scale:
        def wrapped(x):
            xb = np.r_[np.log(a.s), x]
            return cost(xb)
        res = minimize(wrapped, x0[1:], method="Nelder-Mead",
                       options={"xatol": 1e-5, "fatol": 1e-9, "maxiter": 800})
        x = np.r_[x0[0], res.x]
    else:
        res = minimize(cost, x0, method="Nelder-Mead",
                       options={"xatol": 1e-5, "fatol": 1e-9, "maxiter": 1200})
        x = res.x
    s, t = float(np.exp(x[0])), x[1:4]
    P = to_game(V, s, t)
    sd = sq.signed(P)[0]
    print("ALIGN> s=%.6f t=(%.6f, %.6f, %.6f) cost=%.4e" % (s, *t, res.fun))
    print("ALIGN> penetration verts %d (%.2f%%)  max %.1f mm  mean %.2f mm"
          % ((sd < -0.001).sum(), (sd < -0.001).mean() * 100, -sd.min() * 1000, -sd[sd < 0].mean() * 1000 if (sd < 0).any() else 0))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump({"s": s, "tx": float(t[0]), "ty": float(t[1]), "tz": float(t[2]),
               "cost": float(res.fun), "order": "p_game = s*(x, z, -y) + t",
               "score": {"pen_verts": int((sd < -0.001).sum()),
                         "pen_max": float(-sd.min()),
                         "sd_median": float(np.median(sd))}},
              open(a.out, "w", encoding="utf-8"), indent=1)
    print("ALIGN> wrote", a.out)


if __name__ == "__main__":
    main()
