# -*- coding: utf-8 -*-
"""Build one sock as an offset shell of the HC body's own leg+foot surface.

Why a shell and not the source mesh
-----------------------------------
A sock is the one garment the body defines completely: it wraps a convex limb and a closed
foot, so its shape *is* the limb plus a constant standoff.  The MMD source sock cannot be
used as geometry for three independent reasons:

  * it was modelled around a heel-raised foot (sole tilted ~32 deg), the game body stands
    flat -- rotating it would drag the ankle ring off the leg;
  * it was cut away where the high-heel shoe covered it (toe tip and front sole are missing
    -- 58 open edges on the right foot piece alone), so the foot has to be *created*;
  * its tube is a loose cone whose radius does not follow the HC leg (measured: 19 mm of
    air at the thigh, 3 mm of penetration at the calf), so no single similarity places it.

What is kept from the source is everything that carries *design*: the silhouette of the top
edge (the scalloped lace rim), the UV atlas, and the fabric texture.  The top edge is
transferred as a curve y(theta) taken from the donor's own rim loop, so the shell ends
exactly where the artwork ends, spikes included.

Weights are inherited from the body vertices, so the sock deforms with the leg for free.

usage:
  python tools/sock_build.py --body work/verify/body.npz \
      --src work/socks/src_right.json --reg work/socks/reg_right_s131.json --side plus \
      --out work/socks/mod_R.npz
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image as PILImage
from scipy.spatial import cKDTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import glove_sock as gs  # noqa: E402
from mw.core import mesh as hm  # noqa: E402
import sock_foot as sf  # noqa: E402
import sock_toe as toe  # noqa: E402

MAT_SOCK = "袜子"


def load_donor(src_path, reg_path):
    """Source sock -> game space, sock material only.  Returns V, T, UV, rim (theta,y)."""
    d = json.load(open(src_path, encoding="utf-8"))
    V = np.array(d["verts"], float)
    T = np.array(d["tris"], int)
    UV = np.array(d["uv"], float)
    MT = np.array(d["tri_mat"], int)
    mi = d["materials"].index(MAT_SOCK)
    T2 = T[MT == mi]
    used = np.unique(T2)
    remap = -np.ones(len(V), np.int64)
    remap[used] = np.arange(len(used))
    V, T2, UV = V[used], remap[T2], UV[used]

    r = json.load(open(reg_path, encoding="utf-8"))
    s, t, A = r["s"], np.array(r["t"], float), np.array(r["A"], float)
    P = s * (V @ A.T) + t
    return P, T2, UV, s, t, A


def boundary_edges(T):
    E = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    u, c = np.unique(E, axis=0, return_counts=True)
    return u[c == 1]


def top_rim(V, T, band=0.05):
    """The donor's lace rim: boundary vertices within `band` of the highest point.

    A flood fill is not used: the donor shell is also open along its vertical seams, so the
    boundary graph is one connected component from the sole to the rim.
    """
    B = boundary_edges(T)
    bv = np.unique(B)
    ymax = V[bv, 1].max()
    rim = bv[V[bv, 1] > ymax - band]
    cx, cz = V[rim, 0].mean(), V[rim, 2].mean()
    th = np.arctan2(V[rim, 2] - cz, V[rim, 0] - cx)
    return rim, th, V[rim, 1], np.array([cx, cz])


def make_curve(th, y):
    """Periodic piecewise-linear y(theta)."""
    o = np.argsort(th)
    th, y = th[o], y[o]
    # merge duplicate angles (mean)
    uq, inv = np.unique(np.round(th, 6), return_inverse=True)
    yy = np.zeros(len(uq))
    cnt = np.zeros(len(uq))
    np.add.at(yy, inv, y)
    np.add.at(cnt, inv, 1)
    yy /= np.maximum(cnt, 1)
    th2 = np.concatenate([uq, uq[:1] + 2 * np.pi])
    y2 = np.concatenate([yy, yy[:1]])

    def f(theta):
        tt = np.mod(theta - th2[0], 2 * np.pi) + th2[0]
        return np.interp(tt, th2, y2)
    return f


def toe_metrics(P, foot):
    """Two readings of the toe section: silhouette serration and toe-cap flatness.

    A sock's toe is one rounded cap; the body's is five tubes.  Serration measures the
    silhouette of the front end seen from above (five tubes -> five lobes and four deep
    notches), flatness measures how close that cap is to a plane (a cap is nearly planar
    over its 2 cm, five tubes are not).  Both are printed before and after the relaxation
    so the change is a number, not an impression.
    """
    q = P[foot]
    if len(q) < 30:
        return float("nan"), float("nan")
    zc = np.percentile(q[:, 2], 90)
    tip = q[q[:, 2] >= zc]
    if len(tip) < 12:
        return float("nan"), float("nan")
    nb = 32
    lo, hi = tip[:, 0].min(), tip[:, 0].max()
    xb = np.clip(((tip[:, 0] - lo) / max(hi - lo, 1e-6) * (nb - 1)).astype(int), 0, nb - 1)
    prof = np.full(nb, -np.inf)
    np.maximum.at(prof, xb, tip[:, 2])
    ok = np.isfinite(prof)
    if ok.sum() < 4:
        serr = 0.0
    else:
        prof = np.interp(np.arange(nb), np.nonzero(ok)[0], prof[ok])
        serr = float(np.abs(np.diff(prof, 2)).mean() * 1000.0)
    c = tip - tip.mean(axis=0)
    w = np.linalg.svd(c, full_matrices=False)[2]
    flat = float(np.sqrt(np.mean((c @ w[2]) ** 2)) * 1000.0)
    return serr, flat


def uv_islands(V, T, UV, tol=1e-5):
    """Group triangles into UV charts (triangles welded through shared *seam* vertices)."""
    n = len(V)
    parent = np.arange(n)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    # weld seam copies: same position, same UV
    key = np.round(np.concatenate([V, UV], axis=1) / tol).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    lab = np.zeros(n, np.int64)
    lab[first] = np.arange(len(first))
    # map every vertex onto the representative of its (pos,uv) class
    order = np.argsort(np.concatenate([np.arange(len(first)), np.zeros(0, int)]))
    # simpler: use the inverse class id, then union vertices sharing a class
    cls = np.zeros(n, np.int64)
    d = {}
    for i in range(n):
        k = tuple(key[i])
        if k not in d:
            d[k] = len(d)
        cls[i] = d[k]
    reps = {}
    for i in range(n):
        reps.setdefault(cls[i], i)
    rep = np.array([reps[c] for c in cls])
    tj = rep[T]
    for a, b, c in tj:
        for x, y in ((a, b), (b, c), (a, c)):
            rx, ry = find(int(x)), find(int(y))
            if rx != ry:
                parent[ry] = rx
    tid = np.array([find(int(tj[i][0])) for i in range(len(T))])
    return tid


def welded_normals(V, T):
    """Area-weighted vertex normals smoothed across the UV seam.

    The shell duplicates the vertices that lie on the U seam, so per-vertex area weighting
    gives the two copies different normals and the seam renders as a hard shading crease.
    Averaging over position-welded vertices removes it (the game's own meshes are smooth
    there too).
    """
    N = np.zeros_like(V)
    tri = V[T]
    fn = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    for k in range(3):
        np.add.at(N, T[:, k], fn)
    key = np.round(V / 1e-5).astype(np.int64)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    acc = np.zeros((inv.max() + 1, 3))
    np.add.at(acc, inv, N)
    Nw = acc[inv]
    ln = np.linalg.norm(Nw, axis=1, keepdims=True)
    return Nw / np.maximum(ln, 1e-12)


def seam_theta(V):
    """Angle of the body's own UV seam on this limb.

    The U wrap has to fall on a place where the mesh is already split, otherwise the
    triangles that straddle it interpolate across the whole atlas strip and the fabric comes
    out as random triangles (measured: this is what the argyle sock did).
    """
    key = np.round(V / 1e-5).astype(np.int64)
    _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    split = np.nonzero(cnt[inv] > 1)[0]
    if len(split) < 3:
        return None, 0
    th = np.arctan2(V[split, 2], V[split, 0])
    bins = np.round(th / (np.pi / 12)).astype(int)  # 15 deg bins
    uq, c = np.unique(bins, return_counts=True)
    best = uq[np.argmax(c)]
    return float(best * np.pi / 12), int(c.max())


NB = 48


def fit_cylindrical_uv(DV, DUV, DT, cen):
    """Fit the donor's atlas as a cylinder unwrap: u = m*theta + c, v = a*y + b.

    A nearest-point UV transfer tears at the donor's own UV seams (it jumped between the
    stocking's leg chart and its foot chart and painted a bright zigzag round the ankle).
    The donor's main chart *is* a strip unwrapped around the leg, so the mapping can be
    measured instead: the u span covers 2*pi, and the phase and the v gradient are least
    squares.  Only the dominant chart is measured - a small second chart (a ribbon ring)
    would otherwise stretch the u span and wreck the fit.
    """
    tid = uv_islands(DV, DT, DUV)
    ids, cnt = np.unique(tid, return_counts=True)
    dom = ids[np.argmax(cnt)]
    sel = tid == dom
    tv = np.unique(DT[sel])
    print("SOCK> uv charts: %d, dominant has %d tris / %d verts"
          % (len(ids), int(cnt.max()), len(tv)))
    dv, du = DV[tv], DUV[tv]
    th = np.arctan2(dv[:, 2] - cen[1], dv[:, 0] - cen[0])
    u0, u1 = float(du[:, 0].min()), float(du[:, 0].max())
    v0, v1 = float(DUV[:, 1].min()), float(DUV[:, 1].max())
    span = u1 - u0
    m = span / (2.0 * np.pi)
    d = (du[:, 0] - m * th - u0) % span
    ang = d / span * 2.0 * np.pi
    c = float(np.angle(np.exp(1j * ang).mean()) / (2.0 * np.pi) * span) + u0
    u_pred = u0 + np.mod(m * th + (c - u0) - u0, span)
    ru = float(np.sqrt(np.mean(((u_pred - du[:, 0] + span / 2) % span - span / 2) ** 2))) * span
    # v gradient: the upper part of the chart is the leg tube, the lower part is the foot chart
    yv = dv[:, 1]
    keep = yv > yv.min() + 0.4 * (yv.max() - yv.min())
    A = np.stack([yv[keep], np.ones(keep.sum())], 1)
    (av, bv), *_ = np.linalg.lstsq(A, du[keep, 1], rcond=None)
    rv = float(np.sqrt(np.mean((av * yv[keep] + bv - du[keep, 1]) ** 2)))
    other = [i for i in ids if i != dom]
    # only a chart that sits on the *lower* part of the donor is the foot chart; a small
    # chart at the top is a ribbon ring and must not be applied to the whole sock
    if other:
        other.sort(key=lambda c: -(tid == c).sum())
        vv = np.unique(DT[tid == other[0]])
        lo, hi = DV[:, 1].min(), DV[:, 1].max()
        if len(np.nonzero(tid == other[0])[0]) < 40 or DV[vv, 1].max() > lo + 0.5 * (hi - lo):
            other = []
    print("SOCK> uv cyl fit: u %.4f..%.4f (span %.4f) m=%.5f c=%.5f  resid %.4f  "
          "v=%.4f*y%+.4f resid %.4f (v0 %.4f v1 %.4f)"
          % (u0, u1, span, m, c, ru, av, bv, rv, v0, v1))
    # The chart is a tapered unwrap: its width changes with v, so a fixed u range runs off
    # the chart where it is narrower and samples the padded background (a grey strip down
    # the inside of the leg).  Measure u_min/u_max per v band and interpolate.
    vb = np.clip(((du[:, 1] - v0) / max(v1 - v0, 1e-9) * (NB - 1)).astype(int), 0, NB - 1)
    umin = np.full(NB, np.inf)
    umax = np.full(NB, -np.inf)
    for b in range(NB):
        k = vb == b
        if k.any():
            umin[b] = np.percentile(du[k, 0], 3)
            umax[b] = np.percentile(du[k, 0], 97)
    ok = np.isfinite(umin)
    if ok.sum() >= 2:
        idx = np.nonzero(ok)[0]
        umin = np.interp(np.arange(NB), idx, umin[ok])
        umax = np.interp(np.arange(NB), idx, umax[ok])

        def sm(a):
            k = np.array([0.25, 0.5, 0.25])
            return np.convolve(np.pad(a, 1, mode="edge"), k, mode="valid")
        umin, umax = sm(umin), sm(umax)
    else:
        umin = np.full(NB, u0)
        umax = np.full(NB, u1)
    fr = (du[:, 0] - np.interp(vb, np.arange(NB), umin)) / \
         np.maximum(np.interp(vb, np.arange(NB), umax) - np.interp(vb, np.arange(NB), umin), 1e-9)
    th0 = float(np.angle(np.exp(1j * (th - 2.0 * np.pi * fr)).mean()) / (2.0 * np.pi) * 2.0 * np.pi)
    out = {"u0": u0, "u1": u1, "span": span, "m": m, "c": c, "av": float(av), "bv": float(bv),
           "v0": v0, "v1": v1, "charts": len(ids),
           "nb": NB, "umin": umin.tolist(), "umax": umax.tolist(),
           "umin_c": float(np.median(umin)), "umax_c": float(np.median(umax)), "theta0": th0}
    print("SOCK> tapered u range: %.4f..%.4f over %d bands, phase theta0 %+.1f deg"
          % (float(np.median(umin)), float(np.median(umax)), NB, np.degrees(th0)))
    if other:
        sub = np.nonzero(np.isin(tid, other))[0]
        out["other_tris"] = DT[sub]
        out["other_ycut"] = float(DV[np.unique(DT[sub]), 1].max())
        print("SOCK> secondary chart(s) %d tris: y <= %.3f will use their own chart"
              % (len(sub), out["other_ycut"]))
    return out


def uv_cylindrical(P, cen, fit, seam=None, taper=True):
    """Tapered cylinder unwrap, U wrap placed on the mesh's own seam.

    u follows the measured u_min/u_max of the donor chart at the vertex's v, and the wrap
    sits on the mesh's UV seam so no triangle interpolates across the whole chart.
    """
    th = np.arctan2(P[:, 2] - cen[1], P[:, 0] - cen[0])
    v = np.clip(fit["av"] * P[:, 1] + fit["bv"], fit["v0"], fit["v1"])
    # the pattern phase is the donor's, snapped to the body seam nearest to it
    th0 = fit["theta0"]
    if seam is not None:
        k = np.round((seam - th0) / (2.0 * np.pi))
        th0 = th0 + k * 2.0 * np.pi
        if abs(np.degrees(th0 - seam)) > 20.0:
            th0 = seam
    frac = np.mod((th - th0) / (2.0 * np.pi), 1.0)
    vb = np.clip(((v - fit["v0"]) / max(fit["v1"] - fit["v0"], 1e-9) * (fit["nb"] - 1)).astype(int),
                 0, fit["nb"] - 1)
    if taper:
        lo = np.interp(vb, np.arange(fit["nb"]), np.array(fit["umin"]))
        hi = np.interp(vb, np.arange(fit["nb"]), np.array(fit["umax"]))
    else:
        lo = np.full(len(P), fit["umin_c"])
        hi = np.full(len(P), fit["umax_c"])
    u = lo + frac * (hi - lo)
    return np.stack([u, v], 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--body", required=True)
    ap.add_argument("--src", required=True, help="source sock json (one leg)")
    ap.add_argument("--reg", required=True, help="registration json (s, A, t) for that leg")
    ap.add_argument("--out", required=True)
    ap.add_argument("--side", required=True, choices=("plus", "minus"),
                    help="game leg: plus = +x (HC right side), minus = -x")
    ap.add_argument("--offset", type=float, default=0.0016, help="nominal standoff (m)")
    ap.add_argument("--min-offset", type=float, default=0.0009)
    ap.add_argument("--check-atlas", default=None,
                    help="unpadded source atlas, used to pick the u-range reading objectively")
    ap.add_argument("--uv-mode", default="cyl", choices=("cyl", "proj"),
                    help="cyl = measured cylinder unwrap (no seam tears); proj = nearest-point transfer")
    ap.add_argument("--min-clear", type=float, default=0.0006,
                    help="hard minimum standoff (m) enforced after the offset")
    ap.add_argument("--miter", type=float, default=0.0)
    ap.add_argument("--facing-cap", type=float, default=0.45,
                    help="cap the standoff to this fraction of the gap to a facing wall, so the "
                         "two sides of a tight crease (toe clefts) never grow into each other")
    ap.add_argument("--smooth", type=int, default=4)
    ap.add_argument("--taper", type=float, default=0.006)
    ap.add_argument("--toe-cap", dest="toe_cap", action="store_true", default=True,
                    help="cut the shell in front of the toes and loft a cap to the toe envelope, "
                         "so the foot front is one rounded piece of fabric instead of five tubes")
    ap.add_argument("--no-toe-cap", dest="toe_cap", action="store_false")
    ap.add_argument("--toe-z0", type=float, default=0.030,
                    help="start of the section range used to measure the foot (m, game z)")
    ap.add_argument("--toe-z1", type=float, default=0.130)
    ap.add_argument("--toe-nz", type=int, default=64)
    ap.add_argument("--toe-rings", type=int, default=10,
                    help="rings of the toe cap between the cut and the pole")
    ap.add_argument("--toe-lead", type=float, default=0.004,
                    help="cut this far behind the toes' first split (m)")
    ap.add_argument("--flat-top", action="store_true",
                    help="cut at the mean rim height instead of following the donor silhouette")
    ap.add_argument("--rim-margin", type=float, default=0.0,
                    help="shift the whole rim curve by this much in Y (m)")
    a = ap.parse_args()

    side = 1.0 if a.side == "plus" else -1.0
    b = hm.load_npz(a.body)
    BV, BT, BW, BI = b["V"], b["T"], b["W"], b["I"]

    DV, DT, DUV, s, t, A = load_donor(a.src, a.reg)
    rim, rth, ry, rcen = top_rim(DV, DT)
    curve = make_curve(rth, ry)
    y_top_mean = float(ry.mean()) + a.rim_margin
    print("SOCK> donor %s: %d verts, rim loop %d verts, y %.3f..%.3f (mean %.3f)"
          % (os.path.basename(a.src), len(DV), len(rim), ry.min(), ry.max(), ry.mean()))

    if side > 0:
        sel = (BV[:, 0] > 0.015)
    else:
        sel = (BV[:, 0] < -0.015)

    # leg axis (vertical through the mean of the leg's low band) for the theta reference
    lm = sel & (BV[:, 1] < 0.32) & (BV[:, 1] > 0.15)
    if lm.sum() < 10:
        lm = sel
    ax_cx, ax_cz = float(BV[lm, 0].mean()), float(BV[lm, 2].mean())
    # align the curve's theta reference with the body's own axis: same x-flip convention
    th_body = np.arctan2(BV[:, 2] - ax_cz, BV[:, 0] - ax_cx)

    yt = np.full(len(BV), y_top_mean) if a.flat_top else curve(th_body)
    yt = yt + a.rim_margin
    vin = sel & (BV[:, 1] < yt)
    # keep a leg only: drop the torso above the crotch, whatever the curve says
    vin &= BV[:, 1] < min(yt.max(), 0.93)
    tri_in = vin[BT].all(axis=1)
    print("SOCK> body side %+d: %d verts in, %d triangles in (cut y %.3f..%.3f)"
          % (side, int(vin.sum()), int(tri_in.sum()), yt[vin].min() if vin.any() else 0, yt.max()))

    SV, ST, sidx = gs.submesh(BV, BT, tri_in)
    nv = len(SV)
    sq_body = hm.SurfaceQuery(BV, BT)
    lab = gs.weld_groups(SV)
    ng = int(lab.max()) + 1
    SN = gs.area_weighted_normals(SV, ST, lab, ng)[lab]
    E = gs.graph_edges(ST, nv)
    SN = gs.group_smooth_vec(SN, E, lab, ng, passes=2)

    # rim = vertices of kept triangles that touch a dropped triangle
    inv_idx = -np.ones(len(BV), np.int64)
    inv_idx[sidx] = np.arange(nv)
    dropped = ~tri_in
    rim_local = np.zeros(nv, bool)
    for tri in BT[dropped]:
        for v in tri:
            j = inv_idx[v]
            if j >= 0:
                rim_local[j] = True
    # snap the rim onto the donor's silhouette curve
    if a.flat_top:
        rim_local = rim_local & (SV[:, 1] > y_top_mean - 0.05)
    if rim_local.any():
        ridx = np.nonzero(rim_local)[0]
        want_y = yt[sidx[ridx]] if not a.flat_top else np.full(len(ridx), y_top_mean)
        moved = SV[ridx].copy()
        moved[:, 1] = want_y
        _, cp, _, _ = sq_body.closest(moved)
        SV[ridx] = cp
        print("SOCK> rim snapped: %d verts onto the donor rim curve" % len(ridx))

    # --- standoff -------------------------------------------------------
    off = np.full(nv, a.offset)
    if a.facing_cap > 0.0:
        bN = hm.vertex_normals(BV, BT)
        k = min(48, len(BV))
        dd, ii = cKDTree(BV).query(SV, k=k, workers=-1)
        dots = np.einsum("ijk,ik->ij", bN[ii], SN)
        facing = dots < -0.2
        gap = np.where(facing, dd, np.inf).min(axis=1)
        off = np.minimum(off, np.where(np.isfinite(gap), a.facing_cap * gap, np.inf))
        off = np.clip(off, a.min_offset, a.offset)
        # the toe clefts are the only place this bites; report it
        fin = gap[np.isfinite(gap)]
        print("SOCK> facing cap: %d verts limited (min gap %.2f mm)" % (len(fin), fin.min() * 1000))
    if a.miter > 1.0:
        fn = hm.face_normals(SV, ST)
        pts = np.concatenate([ST[:, 0], ST[:, 1], ST[:, 2]])
        fns = np.tile(fn, (3, 1))
        cosv = np.einsum("ij,ij->i", fns, SN[pts])
        cos_min = np.ones(nv)
        np.minimum.at(cos_min, pts, cosv)
        cen_f = np.repeat(SV[ST].mean(axis=1), 3, axis=0)
        conv = np.zeros(nv)
        np.add.at(conv, pts, np.einsum("ij,ij->i", fns, cen_f - SV[pts]))
        convex = conv < 0
        scale = np.where(convex & (cos_min < 0.999), 1.0 / np.clip(cos_min, 1.0 / a.miter, 1.0), 1.0)
        scale = gs.group_smooth(scale, E, lab, ng, lam=0.5, passes=2)
        off = off * scale
    # fade to the minimum standoff at the rim, so the edge does not stand proud
    src = np.nonzero(rim_local)[0] if rim_local.any() else gs.boundary_vertices(ST, nv)
    hops = gs.hop_distance(ST, nv, src)
    elen = np.linalg.norm(SV[E[:, 0]] - SV[E[:, 1]], axis=1).mean()
    tt = np.clip(hops * max(elen, 1e-5) / max(a.taper, 1e-6), 0.0, 1.0)
    tt = tt * tt * (3.0 - 2.0 * tt)
    off = a.min_offset + (off - a.min_offset) * tt
    off = gs.group_smooth(off, E, lab, ng, lam=0.5, passes=a.smooth)

    P = SV + SN * off[:, None]

    # --- the toes are one piece of fabric ----------------------------------
    # The shell follows the body per vertex, so across five separate toes it comes out as
    # five tubes.  A sock's fabric spans the grooves between them, which means the sock has
    # *less* area over the toes than the skin does -- so moving the skin's toes onto that
    # spanned surface has to pile the surplus up somewhere (measured: a creased, faceted toe
    # with skin poking through).  The toe end is therefore built the way the vanilla socks
    # are: cut in front of the toes, then loft a cap from the cut ring to the envelope that
    # sock_foot.py measures.  Detail and the measurements behind it: sock_toe.py.
    if a.toe_cap:
        env = sf.build(BV, BT, side, a.toe_z0, a.toe_z1, nz=a.toe_nz)
        split = float(env.z[env.loops >= 2].min()) if (env.loops >= 2).any() else float(env.z[-1])
        zc = split - a.toe_lead
        off_foot = float(np.median(off[P[:, 2] > zc - 0.02]))
        P, ST, par, used, ti = toe.cut_and_cap(P, ST, zc, env, off_foot, nring=a.toe_rings)
        fixed = toe.repair_cap(P, ti["ring_start"], sq_body, a.min_clear)
        # Rows of P2: [kept shell verts][loft rings][pole].  `used` names canonical rows of
        # the ORIGINAL shell (identity sidx[used]); every later row copies the identity of
        # the row it was lofted from (`par`).  A parent that snap_ring welded away follows
        # its weld chain onto the surviving keeper.  Rows no triangle references carry
        # nothing -- drop them and reindex triangles to match.
        alive = np.zeros(len(P), bool)
        alive[ST] = True
        kept_ids = np.flatnonzero(alive[:len(used)])
        fold = np.full(len(used), -1, np.int64)
        fold[kept_ids] = np.arange(len(kept_ids))
        cap_alive = np.flatnonzero(alive[len(used):]) + len(used)
        # `par` is a P2-row map inside cut_and_cap; translate it to the canonical slot space
        # of `used`, then follow the weld chain (rows welded away point at their keeper).
        pslot = np.where(par < len(used), fold[np.clip(par, 0, len(fold) - 1)], par)
        guard = 0
        while (pslot[cap_alive] >= len(used)).any() and guard < 8:
            bad = cap_alive[pslot[cap_alive] >= len(used)]
            pslot[bad] = np.where(par[pslot[bad]] < len(used), fold[np.clip(par[pslot[bad]], 0, len(fold) - 1)], par[pslot[bad]])
            guard += 1
        if (pslot[cap_alive] >= len(used)).any():
            # A loft row whose parent ring vertex was folded away takes the nearest surviving
            # shell row's identity -- same spot on the body, so the skinning is unchanged.
            bad = cap_alive[pslot[cap_alive] >= len(used)]
            d2 = ((P[bad][:, None, :2] - P[kept_ids][None, :, :2]) ** 2).sum(2)
            pslot[bad] = kept_ids[np.argmin(d2, axis=1)]
        new_id = np.full(len(P), -1, np.int64)
        new_id[kept_ids] = np.arange(len(kept_ids))
        new_id[cap_alive] = len(kept_ids) + np.arange(len(cap_alive))
        ST = new_id[ST]
        P = P[alive]
        sidx = np.concatenate([sidx[used][kept_ids], sidx[used][pslot[cap_alive]]])
        nv = len(P)
        zc = ti["zc"]
        print("SOCK> toe cap: toes split from z %.3f, cut at z %.4f; %d tris removed, ring %d "
              "verts (%d cycles), dev %+.1f/%+.1f mm, %d cap rings to the pole at z %.4f, "
              "+%d verts (%d total), cap repaired %d placements"
              % (split, ti["zc"], ti["cut_tris"], ti["ring"], ti["cycles"],
                 ti["dev_min_mm"], ti["dev_max_mm"], ti["rings"], ti["z_apex"],
                 ti["new_verts"], nv, fixed))

    # --- guarantee the standoff -----------------------------------------
    # At the toe clefts the averaged normal tilts so far that a 1.6 mm push lands *inside*
    # the neighbouring wall (measured: 31 verts up to 1.5 mm in, visible as a hairline of
    # skin along the top of the toes).  Where that happens, re-place the vertex on the
    # body's own outward normal field, which is the field the vanilla socks ride on.
    bno = hm.vertex_normals(BV, BT)
    worst = 0.0
    toezone = P[:, 2] < (zc - 0.004) if a.toe_cap else np.ones(len(P), bool)
    bad = np.zeros(0, bool)
    for _ in range(3):
        d, cp, ti, bary = sq_body.closest(P)
        nrm = np.einsum("ij,ijk->ik", bary, bno[BT[ti]])
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
        sd = np.einsum("ij,ij->i", P - cp, nrm)
        worst = min(worst, float(sd[toezone].min()))
        bad = (sd < a.min_clear * 0.99) & toezone
        if not bad.any():
            break
        P[bad] = cp[bad] + nrm[bad] * a.min_clear
    print("SOCK> standoff repaired at %d verts (worst %.2f mm before)" % (int(bad.sum()), worst * 1000))

    # --- no skin may poke through the fabric ------------------------------
    # The shell is offset along its own averaged normal field.  On concave patches (the
    # outer sole edge) a pushed vertex can end up behind the strip its neighbours form:
    # measured, one body vertex 0.61 mm proud of the fabric at x ±0.1166 y 0.021 z 0.0741
    # -- the pink hole in the sole render.  Test BODY vertices against the final mesh
    # itself (nearest face, side by that face's outward normal) and lift whichever faces
    # bound an escapee until none remain.  The cuff rim rows stay anchored so the opening
    # height does not move; the donor's own cuff stands proud of the leg there, so body
    # vertices above the sock's top ring are excluded from the test (measured: seven
    # ankle-high verts at y 0.77..0.781, none in the foot).
    rim_rows = np.zeros(len(P), bool)
    if len(sidx):
        rmap = inv_idx[sidx]
        rim_rows[(rmap >= 0) & (rmap < len(P))] = rim_local[rmap[(rmap >= 0) & (rmap < len(P))]]
    cuff_y = float(P[:, 1].max()) - 0.005
    rounds = 0
    for _ in range(8):
        sq_sock = hm.SurfaceQuery(P, ST)
        dd_b, cp_b, tri_b, _ = sq_sock.closest(BV)
        fn_s = hm.face_normals(P, ST)
        nrm_b = fn_s[np.asarray(tri_b).astype(np.int64)]
        ln = np.linalg.norm(nrm_b, axis=1)
        sd_b = np.einsum("ij,ij->i", BV - cp_b, nrm_b) / np.maximum(ln, 1e-12)
        outw = (dd_b < 0.02) & (ln > 1e-9) & (sd_b > 0.0) & (BV[:, 1] < cuff_y)
        if not outw.any():
            break
        rounds += 1
        # Lift the bounding face along its own outward normal by depth/cos + margin: any
        # point of the plane then moves strictly away from the escapee, so it provably ends
        # up outside the fabric -- unlike moving along the body normal, which can tilt back
        # under neighbouring verts.  Faces whose rows are all rim-pinned get lifted along the
        # escapee's body normal instead (the rim anchor only protects the opening height).
        fidx = np.asarray(tri_b).astype(np.int64)[outw]
        nf = fn_s[fidx]
        nb = nrm_b[outw]
        cosang = np.abs(np.einsum("ij,ij->i", nb, nf)) / np.maximum(
            np.linalg.norm(nb, axis=1) * np.linalg.norm(nf, axis=1), 1e-12)
        dep = np.minimum((sd_b[outw] + 0.0006) / np.maximum(cosang, 0.25), 0.006)
        _, _, nrm_e, _ = sq_body.signed(BV[outw])
        moved = {}
        for k in range(len(fidx)):
            f = int(fidx[k])
            if f in moved:
                continue
            moved[f] = True
            rows = [int(r) for r in ST[f]]
            free = [r for r in rows if not rim_rows[r]]
            if free:
                P[free] = P[free] + nf[k] * dep[k]
            else:
                P[rows] = P[rows] + nrm_e[k] * dep[k]
        # A shell vertex deeper inside the body than min_clear pokes through whichever face
        # queries it -- re-place those on the body's outward normal.
        sd_t, cp_t, nrm_t, _ = sq_body.signed(P)
        deep = (sd_t < a.min_clear) & ~rim_rows
        P[deep] = cp_t[deep] + nrm_t[deep] * a.min_clear
    print("SOCK> escapee repair: %d rounds" % rounds)

    if a.uv_mode == "cyl":
        fit = fit_cylindrical_uv(DV, DUV, DT, (ax_cx, ax_cz))
        sth, snum = seam_theta(SV)
        if sth is None:
            sth = 0.0
        print("SOCK> u wrap placed on the body seam at %+.1f deg (%d split verts)"
              % (np.degrees(sth), snum))
        # Which reading of the donor's atlas is right depends on how the artist packed it:
        # a chart that splits into a leg strip plus a separate foot chart is a cylinder
        # unwrap and can be measured (band by band, because it is tapered); a chart packed
        # as the sock's own outline cannot, and there the donor's own UVs are transferred
        # by nearest point instead.  The background-sample count is printed either way.
        UVt = uv_cylindrical(P, (ax_cx, ax_cz), fit, seam=sth, taper=True)
        sqd = hm.SurfaceQuery(DV, DT)
        _, _, tid2, bd = sqd.closest(P)
        UVp = np.einsum("ij,ijk->ik", bd, DUV[DT[tid2]])
        use_cyl = fit.get("other_tris") is not None
        UV = UVt if use_cyl else UVp
        if a.check_atlas:
            chk = np.asarray(PILImage.open(a.check_atlas).convert("RGB"), dtype=np.float64)
            bgc, Hc, Wc = chk[5, 5], chk.shape[0], chk.shape[1]

            def hits(uv):
                uu = np.clip((uv[:, 0] % 1.0) * (Wc - 1), 0, Wc - 1).astype(int)
                vv = np.clip((1.0 - uv[:, 1] % 1.0) * (Hc - 1), 0, Hc - 1).astype(int)
                return int((np.abs(chk[vv, uu] - bgc).max(1) < 14).sum())
            print("SOCK> uv mode %s (background samples: cyl %d, proj %d)"
                  % ("cyl" if use_cyl else "proj", hits(UVt), hits(UVp)))
        else:
            print("SOCK> uv mode %s" % ("cyl" if use_cyl else "proj"))
        if fit.get("other_tris") is not None:
            # The donor splits into a leg strip and a separate foot chart.  A cylinder
            # unwrap only describes the leg: applied to the foot it ran off the chart and
            # painted the padded background along the inner side of the foot.
            sqf = hm.SurfaceQuery(DV, fit["other_tris"])
            _, _, tif, bf = sqf.closest(P)
            UVf = np.einsum("ij,ijk->ik", bf, DUV[fit["other_tris"][tif]])
            foot = P[:, 1] < fit["other_ycut"]
            UV[foot] = UVf[foot]
            print("SOCK> %d of %d verts took the donor's foot chart" % (int(foot.sum()), len(P)))
    else:
        sq_donor = hm.SurfaceQuery(DV, DT)
        _, _, ti, bary = sq_donor.closest(P)
        UV = np.einsum("ij,ijk->ik", bary, DUV[DT[ti]])

    W = BW[sidx]
    I = BI[sidx]
    Nw = welded_normals(P, ST)
    hm.save_npz(a.out, P, ST, UV=UV, W=W, I=I, N=Nw, name="sock_%s" % a.side)
    print("SOCK> wrote %s  %d verts / %d tris  offset mean %.2f mm (min %.2f max %.2f)"
          % (a.out, len(P), len(ST), off.mean() * 1000, off.min() * 1000, off.max() * 1000))
    print("SOCK> bbox %s .. %s" % (np.round(P.min(0), 4), np.round(P.max(0), 4)))
    sp, _, _, _ = sq_body.signed_parity(P)
    print("SOCK> standoff to body (parity, mm): min %.2f  median %.2f  max %.2f  inside %d"
          % (sp.min() * 1000, np.median(sp) * 1000, sp.max() * 1000, int((sp < -0.0002).sum())))


if __name__ == "__main__":
    main()
