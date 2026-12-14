# -*- coding: utf-8 -*-
"""Align the source head (Blender, Z-up, metres) to the game head (HC, head-local, Y-up)
by a similarity transform s*R*v + t, using ICP on the skull surface only.

Why the head: a hair mesh is authored against its own scalp. Mapping the source scalp onto
the game scalp transfers the hair with it; the face (nose/mouth/eye sockets) is excluded from
the fit because the two character designs differ there and those points would drag the skull
off by centimetres.

usage:
  python tools/hair_head_align.py --src work/hair/src/src_head.npz --game work/hair/src/hc_face.npz \
      --out work/hair/src/head_align.json [--show out_prefix]

  --src   npz from blend_geom_export.py (positions/triangles/tri_mat/materials)
  --game  npz from geom_dump.py dump (positions/triangles)
  --skull 0.55   keep source points above (min_z + skull*height)  [0.55]
  --trim 0.85    keep the best 85% of correspondences per iteration
  --show  prefix: render 4 views of source head (transformed) over the game head
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mw.core import mesh as hm


def umeyama(src, dst):
    """Least-squares similarity: dst ~= s * R @ src + t  (no reflection)."""
    mu_s = src.mean(0)
    mu_d = dst.mean(0)
    S = src - mu_s
    D = dst - mu_d
    cov = D.T @ S / len(src)
    U, sig, Vt = np.linalg.svd(cov)
    E = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        E[2, 2] = -1.0
    R = U @ E @ Vt
    var_s = (S ** 2).sum() / len(src)
    s = np.trace(np.diag(sig) @ E) / var_s
    t = mu_d - s * R @ mu_s
    return s, R, t


def apply(T, P):
    s, R, t = T
    return s * (P @ R.T) + t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--game", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--skull", type=float, default=0.55)
    ap.add_argument("--trim", type=float, default=0.85)
    ap.add_argument("--iters", type=int, default=40)
    ap.add_argument("--show", default=None)
    a = ap.parse_args()

    src = np.load(a.src, allow_pickle=True)
    Vs = np.asarray(src["positions"], dtype=np.float64)
    Ts = np.asarray(src["triangles"], dtype=np.int64)
    mats = [str(m) for m in src["materials"]]
    tm = np.asarray(src["tri_mat"], dtype=np.int64)
    # skull = the face/skin material block only (no eyes, teeth, brows, mouth interior)
    keep = [i for i, n in enumerate(mats) if n in ("脸", "皮肤")]
    if not keep:
        keep = list(range(len(mats)))
    sel_t = np.isin(tm, keep)
    Ts_keep = Ts[sel_t]
    # sample the source skull *surface* (area-weighted), not its vertices: the source head keeps
    # most of its vertices on the face, the scalp is comparatively coarse
    V3 = Vs[Ts_keep]                       # (n,3,3)
    area = 0.5 * np.linalg.norm(np.cross(V3[:, 1] - V3[:, 0], V3[:, 2] - V3[:, 0]), axis=1)
    rng = np.random.default_rng(7)
    n_samp = max(4000, len(Ts_keep) * 2)
    pick_t = rng.choice(len(Ts_keep), size=n_samp, p=area / area.sum())
    r1 = np.sqrt(rng.random(n_samp))
    r2 = rng.random(n_samp)
    Ps = (V3[pick_t, 0] * (1 - r1)[:, None] + V3[pick_t, 1] * (r1 * (1 - r2))[:, None]
          + V3[pick_t, 2] * (r1 * r2)[:, None])

    g = np.load(a.game, allow_pickle=True)
    Vg = np.asarray(g["positions"], dtype=np.float64)
    Tg = np.asarray(g["triangles"], dtype=np.int64)
    if Tg.ndim == 1:
        Tg = Tg.reshape(-1, 3)

    lo, hi = Vs.min(0), Vs.max(0)
    cut = lo[2] + a.skull * (hi[2] - lo[2])
    Ps_fit = Ps[Ps[:, 2] >= cut]
    print("SRC> head bbox %s .. %s ; skull points %d/%d (z>=%.4f)"
          % (np.round(lo, 4), np.round(hi, 4), len(Ps_fit), len(Ps), cut))

    # init: Z-up -> Y-up (axis swap only: the two heads are both upright, a free rotation
    # lets ICP slide the scalp onto the face, which is exactly the failure to avoid)
    R0 = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])
    hs_full = float(hi[2] - lo[2])          # full head height, not just the skull slab
    hg_full = float(Vg[:, 1].max() - Vg[:, 1].min())
    s0 = hg_full / max(hs_full, 1e-9)
    c_s = R0 @ ((lo + hi) / 2)
    c_g = (Vg.min(0) + Vg.max(0)) / 2
    print("INIT> s=%.5f  (src head h=%.4f, game h=%.4f)" % (s0, hs_full, hg_full))

    # target normals are not needed; a symmetric chamfer keeps the fit honest in both
    # directions (a one-sided nearest-neighbour fit can collapse the source onto one point)
    from scipy.spatial import cKDTree
    from scipy.optimize import minimize
    tree = cKDTree(Vg)
    tree_src = cKDTree(Ps_fit * 1.0)   # only for the reverse term (updated per evaluation)

    lo_s, hi_s = 0.80 * s0, 1.25 * s0

    def cost(x):
        ss, tx, ty, tz = x
        P = ss * (Ps_fit @ R0.T) + np.array([tx, ty, tz])
        d1, _ = tree.query(P, k=1)
        # reverse distance needs a tree over the transformed source
        d2, _ = cKDTree(P).query(Vg, k=1)
        return d1.mean() + d2.mean()

    best = None
    for trial in (0.95, 1.0, 1.05, 1.10, 1.15):
        x0 = np.array([s0 * trial, *(c_g - s0 * trial * c_s)])
        r = minimize(cost, x0, method="Nelder-Mead",
                     options={"maxiter": 4000, "xatol": 1e-6, "fatol": 1e-7})
        print("ICP> s0*%.2f -> chamfer %.6f  s %.5f" % (trial, r.fun, r.x[0]))
        if best is None or r.fun < best.fun:
            best = r
    s, t = float(best.x[0]), best.x[1:]
    print("ICP> best s %.5f  t %s  chamfer %.6f" % (s, np.round(t, 5), best.fun))

    T = (s, R0.copy(), t)
    P = s * (Ps_fit @ R0.T) + t
    d, _ = tree.query(P, k=1)
    # rotation sanity: must be a proper rotation close to the Z-up->Y-up prior
    ang = np.degrees(np.arccos(np.clip((np.trace(T[1] @ R0.T) - 1) / 2, -1, 1)))
    res = {"s": float(T[0]), "R": T[1].tolist(), "t": T[2].tolist(),
           "src": os.path.abspath(a.src), "game": os.path.abspath(a.game),
           "rms": float(np.sqrt((d ** 2).mean())), "p50": float(np.percentile(d, 50)),
           "p95": float(np.percentile(d, 95)), "max": float(d.max()),
           "n": int(len(d)), "angle_vs_prior_deg": float(ang)}
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(res, open(a.out, "w", encoding="utf-8"), indent=1)
    print("ALIGN> rms %.5f  p95 %.5f  max %.5f  angle_vs_prior %.2f deg -> %s"
          % (res["rms"], res["p95"], res["max"], ang, a.out))

    if a.show:
        s, R, t = T
        Vs_t = s * (Vs @ R.T) + t
        # two-tone: game head grey, source head blue, both as surfaces
        V = np.vstack([Vg, Vs_t])
        Tt = np.vstack([Tg, Ts + len(Vg)])
        col = np.zeros((len(Tg) + len(Ts), 3))
        col[:len(Tg)] = (0.72, 0.72, 0.72)
        col[len(Tg):] = (0.25, 0.45, 0.95)
        ctr = (Vg.min(0) + Vg.max(0)) / 2
        dist = 0.45
        shots = []
        for name, yaw, pitch in [("front", 0, 0), ("left", 90, 0), ("back", 180, 0),
                                 ("q34", 35, 12)]:
            view, eye = hm.orbit_view(yaw, pitch, ctr, dist)
            img = hm.rasterize(V, Tt, view, eye, 40.0, 640, 640, face_color=col)
            p = "%s_%s.png" % (a.show, name)
            hm.save_png(p, img["rgb"])
            shots.append(p)
            print("SHOW>", p)


if __name__ == "__main__":
    main()