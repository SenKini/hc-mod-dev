# -*- coding: utf-8 -*-
"""Sock UV repair / cuff levelling / densify (R2).

Why
---
The delivered sock carried three measured defects (docs/parts/23-腿部-袜子.md 6.1):
  * 13.0% / 5.9% of the calf / thigh surface sampled the donor atlas' pale-pink
    leg-skin chart -- the shell's cylindrical UV unwrap runs past the edge (and
    through the holes) of the sock's own chart, which is packed right next to it;
  * 35.1% (area) of the foot triangles had zero UV area -- the foot UV was taken
    by nearest-triangle transfer from the donor's foot piece, and a convex-hull
    foot projects many vertices onto the same donor triangle;
  * the sock rims were jagged (+-30 mm) instead of a level cuff.

What this does
--------------
  --report   measure the three defects (area weighted) and print them
  --fix      rewrite uv0 (legal-chart snap + cylindrical foot extension),
             level both sock rims onto the body surface, densify by 1->4 split

Usage
-----
  python tools/sock_uv.py --report
  python tools/sock_uv.py --fix --out-suffix _r2
"""
import argparse
import collections
import io
import json
import os

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

from mw.core import mesh as hm

AW, AH = 2048, 1024
FOOT_YCUT = 0.055


# --------------------------------------------------------------------------- atlas
def uv_to_px(U, W=AW, H=AH):
    return np.stack([(U[:, 0] % 1.0) * (W - 1), (1.0 - U[:, 1] % 1.0) * (H - 1)], 1)


def raster(UV, T, W=AW, H=AH):
    m = np.zeros((H, W), bool)
    P = uv_to_px(UV, W, H)
    for a, b, c in T:
        t = P[[a, b, c]]
        ix0, ix1 = int(np.floor(t[:, 0].min())), int(np.ceil(t[:, 0].max()))
        iy0, iy1 = int(np.floor(t[:, 1].min())), int(np.ceil(t[:, 1].max()))
        ix0, ix1 = max(ix0, 0), min(ix1, W - 1)
        iy0, iy1 = max(iy0, 0), min(iy1, H - 1)
        if ix1 < ix0 or iy1 < iy0:
            continue
        gx, gy = np.meshgrid(np.arange(ix0, ix1 + 1) + 0.5, np.arange(iy0, iy1 + 1) + 0.5)

        def edge(p1, p2):
            return (gx - p1[0]) * (p2[1] - p1[1]) - (gy - p1[1]) * (p2[0] - p1[0])

        e0, e1, e2 = edge(t[0], t[1]), edge(t[1], t[2]), edge(t[2], t[0])
        s = np.sign(e0 + e1 + e2)
        m[iy0:iy1 + 1, ix0:ix1 + 1] |= (np.sign(e0) == s) & (np.sign(e1) == s) & (np.sign(e2) == s)
    return m


def donor_charts():
    """Rasterised coverage of the donor's own charts (both legs, all materials)."""
    m = np.zeros((AH, AW), bool)
    for side in ("left", "right"):
        p = "work/socks/src_%s.json" % side
        if not os.path.exists(p):
            continue
        d = json.load(io.open(p, encoding="utf-8"))
        UV = np.array(d["uv"], float)
        T = np.array(d["tris"], int).reshape(-1, 3)
        m |= raster(UV, T)
    return ndi.binary_closing(m, np.ones((3, 3)))


def bary_probe(n=9):
    k = 2
    while (k + 1) * (k + 2) // 2 < n:
        k += 1
    pts = []
    for i in range(k + 1):
        for j in range(k + 1 - i):
            w0, w1 = (i + 0.5) / (k + 1.0), (j + 0.5) / (k + 1.0)
            pts.append((w0, w1, 1.0 - w0 - w1))
    return np.array(pts[:n], float)


def tri_area(V, T):
    return 0.5 * np.linalg.norm(np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]), axis=1)


def uv_area(UV, T):
    e0 = UV[T[:, 1]] - UV[T[:, 0]]
    e1 = UV[T[:, 2]] - UV[T[:, 0]]
    return 0.5 * np.abs(e0[:, 0] * e1[:, 1] - e0[:, 1] * e1[:, 0])


def outside_frac(V, T, UV, legal, nprobe=9):
    """Area fraction of triangles that sample outside the legal chart mask."""
    bary = bary_probe(nprobe)
    P = uv_to_px(UV)
    acc = np.zeros(len(T), bool)
    for w in bary:
        q = w[0] * P[T[:, 0]] + w[1] * P[T[:, 1]] + w[2] * P[T[:, 2]]
        xi = np.clip(np.round(q[:, 0]).astype(int), 0, AW - 1)
        yi = np.clip(np.round(q[:, 1]).astype(int), 0, AH - 1)
        acc |= ~legal[yi, xi]
    a = tri_area(V, T)
    return acc, 100.0 * a[acc].sum() / a.sum()


def band_frac(V, T, bad, ylo, yhi):
    yc = V[T, 1].mean(1)
    sel = (yc >= ylo) & (yc < yhi) if yhi is not None else (yc >= ylo)
    if not sel.any():
        return float("nan"), 0
    a = tri_area(V, T)[sel]
    return 100.0 * a[bad[sel]].sum() / a.sum(), int(sel.sum())


# --------------------------------------------------------------------------- io
def load_sock(side):
    p = "work/socks/mod_%s.npz" % side
    d = np.load(p, allow_pickle=True)
    return dict(path=p, name=str(d["name"]), V=np.asarray(d["positions"], float),
                T=np.asarray(d["triangles"], int).reshape(-1, 3),
                UV=np.asarray(d["uv0"], float), W=np.asarray(d["weights"], float),
                I=np.asarray(d["bone_indices"], int))


def save_sock(path, name, V, T, UV, W, I, N=None):
    np.savez(path, name=name, positions=V, triangles=T.ravel(), uv0=UV,
             normals=np.zeros((0, 3)) if N is None else N, weights=W, bone_indices=I)


def vertex_normals(V, T):
    fn = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    n = np.zeros_like(V)
    for k in range(3):
        np.add.at(n, T[:, k], fn)
    ln = np.linalg.norm(n, axis=1)
    ln[ln == 0] = 1.0
    return n / ln[:, None]


# --------------------------------------------------------------------------- snap
def legal_snap(UV, legal, iters=4, erode=2, verbose=True):
    """Pull every UV that samples outside the chart onto the chart's interior."""
    if erode > 0:
        legal = ndi.binary_erosion(legal, np.ones((2 * erode + 1,) * 2))
    edt, inds = ndi.distance_transform_edt(~legal, return_indices=True)
    P = uv_to_px(UV)
    U = UV.copy()
    for it in range(iters + 1):
        P = uv_to_px(U)
        xi = np.clip(np.round(P[:, 0]).astype(int), 0, AW - 1)
        yi = np.clip(np.round(P[:, 1]).astype(int), 0, AH - 1)
        bad = ~legal[yi, xi]
        if not bad.any():
            break
        ny, nx = inds[0][yi[bad], xi[bad]], inds[1][yi[bad], xi[bad]]
        U[bad, 0] = nx / (AW - 1.0)
        U[bad, 1] = 1.0 - ny / (AH - 1.0)
    if verbose:
        print("UV> snap(erode %d): %d verts moved off-chart, %d left" % (erode, int((U != UV).any(1).sum()), int(bad.sum())))
    return U


# --------------------------------------------------------------------------- foot
def donor_sock(side):
    """Donor sock in game space: positions + UV, sock (and leg-ring) material only."""
    p = "work/socks/src_%s.json" % side
    d = json.load(io.open(p, encoding="utf-8"))
    V = np.array(d["verts"], float)
    UV = np.array(d["uv"], float)
    T = np.array(d["tris"], int).reshape(-1, 3)
    r = json.load(io.open("work/socks/reg_sock.json", encoding="utf-8"))
    s, t, A = r["s"], np.array(r["t"], float), np.array(r["A"], float)
    P = s * (V @ A.T) + t
    return P, UV


def donor_transfer(V, side, k=8, verbose=True):
    """UV by inverse-distance blending of the nearest donor vertices.

    Nearest-triangle transfer (what the shell used) projects a fattened convex-hull foot
    onto far too few donor triangles, which is what collapsed the foot UV.  Blending the
    k nearest donor *vertices* keeps the field smooth and non-degenerate, and restricting
    the blend to the nearest vertex's chart half avoids averaging across the donor's u
    seam.
    """
    from scipy.spatial import cKDTree
    P, DUV = donor_sock(side)
    tree = cKDTree(P)
    d, idx = tree.query(V, k=k)
    w = 1.0 / (d + 1e-4) ** 2
    U = np.zeros((len(V), 2))
    u0 = DUV[idx[:, 0], 0]
    for i in range(len(V)):
        same = np.abs(DUV[idx[i], 0] - u0[i]) < 0.05
        if same.sum() >= 2:
            ww = w[i][same]
            uu = DUV[idx[i][same]]
            U[i] = (ww[:, None] * uu).sum(0) / ww.sum()
        else:
            U[i] = DUV[idx[i, 0]]
    if verbose:
        print("UV> donor transfer from src_%s: %d verts, median nearest %.1f mm"
              % (side, len(V), np.median(d[:, 0]) * 1000))
    return U


def snap_triangles(V, T, UV, legal, iters=12, erode=4, verbose=True):
    """Push the vertices of still-offending triangles into the chart's interior.

    A vertex can sit on a legal texel while its triangle still bridges a hole in the
    chart.  For those, the nearest *interior* texel is used as the target and the
    triangle is re-tested, so the repaired field ends up sampling the sock's own fabric
    everywhere instead of the padded background.
    """
    inner = ndi.binary_erosion(legal, np.ones((2 * erode + 1,) * 2))
    if not inner.any():
        inner = legal
    edt, inds = ndi.distance_transform_edt(~inner, return_indices=True)

    def nearest(U):
        P = uv_to_px(U)
        xi = np.clip(np.round(P[:, 0]).astype(int), 0, AW - 1)
        yi = np.clip(np.round(P[:, 1]).astype(int), 0, AH - 1)
        ny, nx = inds[0][yi, xi], inds[1][yi, xi]
        return np.stack([nx / (AW - 1.0), 1.0 - ny / (AH - 1.0)], 1), (xi, yi), ny, nx

    U = UV.copy()
    best = 1e9
    for it in range(iters):
        bad, frac = outside_frac(V, T, U, legal)
        if frac < best:
            best = frac
        if frac <= 0.3:
            break
        Uc, (xi, yi), _, _ = nearest(U)
        move = np.zeros(len(U), bool)
        move[T[bad].ravel()] = True
        U[move] = Uc[move]
    if verbose:
        print("UV> triangle snap: %.2f%% outside after %d iters (start %.2f%%)"
              % (frac, it + 1, best))
    return U


# The donor's sock-body chart, in atlas UV, measured from the donor's own vertices:
#   right: u 0.011..0.148  v 0.281..0.968   (one long sock, cuff to toe)
#   left : u 0.150..0.450  v 0.157..0.313   (one short sock, so the chart is short and wide)
# Everything else in the atlas belongs to the rings, the ruffles, the outfit or the body.
CHART = {"right": (0.005, 0.160, 0.270, 0.980),
         "left": (0.140, 0.460, 0.150, 0.320)}


def refit_leg_uv(V, T, side, ycut=FOOT_YCUT, verbose=True):
    """Rebuild the leg UV from the donor's sock-body chart.

    The shell's cylindrical fit was taken over every donor triangle, which for the left
    leg includes the leg-rings' chart and stretches the sock's UV three times too tall --
    that is why 24% of the left calf sampled the padded background.  Fitting only the
    donor's sock-body verts gives u(theta) and v(y) that stay inside the chart.
    """
    P, DUV = donor_sock(side)
    u0, u1, v0, v1 = CHART[side]
    m = (DUV[:, 0] >= u0) & (DUV[:, 0] <= u1) & (DUV[:, 1] >= v0) & (DUV[:, 1] <= v1)
    m &= P[:, 1] > 0.06
    if m.sum() < 30:
        print("UV> refit %s: only %d donor verts in the chart, skipped" % (side, m.sum()))
        return None
    b = hm.load_npz("work/verify/body.npz")
    BV = b["V"]
    left = side == "left"
    sel = (BV[:, 0] < -0.015) if left else (BV[:, 0] > 0.015)
    lm = sel & (BV[:, 1] < 0.32) & (BV[:, 1] > 0.15)
    ax_cx, ax_cz = float(BV[lm, 0].mean()), float(BV[lm, 2].mean())

    def th_of(Q):
        return np.arctan2(Q[:, 2] - ax_cz, Q[:, 0] - ax_cx)

    A = np.stack([th_of(P[m]), np.ones(m.sum())], 1)
    cu, *_ = np.linalg.lstsq(A, DUV[m, 0], rcond=None)
    ru = np.sqrt(((A @ cu - DUV[m, 0]) ** 2).mean())
    B = np.stack([P[m, 1], np.ones(m.sum())], 1)
    cv, *_ = np.linalg.lstsq(B, DUV[m, 1], rcond=None)
    rv = np.sqrt(((B @ cv - DUV[m, 1]) ** 2).mean())
    if verbose:
        print("UV> refit %s: %d donor verts, u rms %.4f, v rms %.4f" % (side, m.sum(), ru, rv))
    U = np.empty((len(V), 2))
    U[:, 0] = cu[0] * th_of(V) + cu[1]
    U[:, 1] = cv[0] * V[:, 1] + cv[1]
    return U


def adj_list(T, nvert):
    adj = [set() for _ in range(nvert)]
    for a, b, c in T:
        adj[a].update((b, c))
        adj[b].update((a, c))
        adj[c].update((a, b))
    return [sorted(s) for s in adj]


def harmonic_foot_uv(V, UV, T, ycut=FOOT_YCUT, iters=3000, verbose=True):
    """Continue the leg's UV field over the foot by harmonic extrapolation.

    The cylindrical fit is only valid on the leg; below the ankle it collapses or runs
    off the chart.  Solving Laplace's equation for u and v over the foot band with the
    leg values as Dirichlet data gives a continuous, non-degenerate extension that
    follows the surface, which is what the pattern needs in order to run over the
    ankle and onto the toe without a seam or a flat colour.
    """
    nv = len(V)
    free = V[:, 1] < ycut
    if free.sum() < 10:
        return UV, 0
    e = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    # cut the u seam: an edge whose UV jump dwarfs the mean is a chart cut, not a surface edge
    du = np.abs(UV[e[:, 0], 0] - UV[e[:, 1], 0])
    keep = du < 0.02
    e = e[keep]
    src = np.concatenate([e[:, 0], e[:, 1]])
    dst = np.concatenate([e[:, 1], e[:, 0]])
    deg = np.bincount(src, minlength=nv).astype(float)
    deg[deg == 0] = 1.0
    U = UV.copy()
    fv = np.nonzero(free)[0]
    for _ in range(iters):
        s = np.zeros((nv, 2))
        np.add.at(s, src, U[dst])
        U[fv] = s[fv] / deg[fv, None]
    if verbose:
        print("UV> harmonic foot extension over %d verts" % int(free.sum()))
    return U, int(free.sum())


# --------------------------------------------------------------------------- rim
def boundary_loops(T, nvert):
    e = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    uq, cnt = np.unique(e, axis=0, return_counts=True)
    adj = collections.defaultdict(list)
    for a, b in uq[cnt == 1]:
        adj[a].append(b)
        adj[b].append(a)
    seen, loops = set(), []
    for s in list(adj):
        if s in seen:
            continue
        st, comp = [s], []
        seen.add(s)
        while st:
            v = st.pop()
            comp.append(v)
            for w in adj[v]:
                if w not in seen:
                    seen.add(w)
                    st.append(w)
        loops.append(np.array(sorted(comp)))
    return loops


def level_rim(V, T, sq_body, target=None, push_mm=1.9, verbose=True):
    """Flatten the sock rim onto the body surface at one height."""
    if sq_body is None:
        return V, 0.0
    loops = [lp for lp in boundary_loops(T, len(V)) if len(lp) >= 8]
    if not loops:
        return V, 0.0
    V = V.copy()
    moved = []
    for lp in loops:
        y0 = V[lp, 1]
        tgt = float(y0.max()) if target is None else target
        spread = (y0.max() - y0.min()) * 1000.0
        # radial placement: closest body point at the same azimuth, pushed out
        cx, cz = V[lp, 0].mean(), V[lp, 2].mean()
        for v in lp:
            ang = np.arctan2(V[v, 2] - cz, V[v, 0] - cx)
            # walk the ring at height tgt: query the body along a thin vertical probe
            probe = np.array([[V[v, 0], tgt, V[v, 2]]])
            d, cp, nrm, _ = sq_body.signed(probe)
            if not np.isfinite(d).all() or abs(d[0]) > 0.25:
                continue
            V[v] = cp[0] + nrm[0] * (push_mm / 1000.0)
        moved.append((len(lp), spread))
    if verbose:
        for n, sp in moved:
            print("UV> rim levelled: %d verts, was spread %.1f mm" % (n, sp))
    return V, max(sp for _, sp in moved) if moved else 0.0


# --------------------------------------------------------------------------- densify
def densify(V, T, UV, W, I, max_edge=0.0125, verbose=True):
    """1->4 split of triangles whose longest edge is too long and not a UV seam."""
    el = np.linalg.norm(V[T[:, [1, 2, 0]]] - V[T[:, [0, 1, 2]]], axis=2).max(1)
    duv = np.linalg.norm(UV[T[:, [1, 2, 0]]] - UV[T[:, [0, 1, 2]]], axis=2).max(1)
    seam = duv > 0.02
    pick = (el > max_edge) & ~seam
    if not pick.any():
        return V, T, UV, W, I, 0
    key = {}
    nv = [len(V)]
    newV = [V]
    newUV = [UV]
    newW = [W]
    newI = [I]

    def mid(a, b):
        k = (min(a, b), max(a, b))
        if k not in key:
            key[k] = nv[0]
            nv[0] += 1
            newV.append((V[a] + V[b]) / 2.0)
            newUV.append((UV[a] + UV[b]) / 2.0)
            w = (W[a] + W[b]) / 2.0
            s = w.sum()
            newW.append(w / s if s > 0 else w)
            newI.append(I[a] if W[a].sum() >= W[b].sum() else I[b])
        return key[k]

    out = [T[~pick]]
    for tri in T[pick]:
        a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
        ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
        out.append(np.array([[a, ab, ca], [ab, b, bc], [ca, bc, c], [ab, bc, ca]]))
    T2 = np.vstack(out).astype(int)
    V2 = np.vstack(newV)
    UV2 = np.vstack(newUV)
    W2 = np.vstack(newW)
    I2 = np.vstack(newI)
    if verbose:
        print("UV> densify: %d -> %d verts, %d -> %d tris"
              % (len(V), len(V2), len(T), len(T2)))
    return V2, T2, UV2, W2, I2, len(V2) - len(V)


# --------------------------------------------------------------------------- report
def report(socks, legal, img=None):
    print("== defect report")
    for s in socks:
        V, T, UV = s["V"], s["T"], s["UV"]
        bad, frac = outside_frac(V, T, UV, legal)
        z = uv_area(UV, T) <= 1e-12
        a = tri_area(V, T)
        el = np.linalg.norm(V[T[:, 1]] - V[T[:, 0]], axis=1)
        yc = V[T, 1].mean(1)
        foot = yc < FOOT_YCUT
        print(" %s: outside-chart %.2f%% | zero-uv area %.2f%% | median edge %.2f mm "
              "| foot edge %.2f mm | median tri %.1f mm2"
              % (s["path"], frac, 100.0 * a[z].sum() / a.sum(), np.median(el) * 1000,
                 np.median(el[foot]) * 1000 if foot.any() else float("nan"),
                 np.median(a) * 1e6))
        for nm, lo, hi in (("calf", 0.055, 0.25), ("thigh", 0.25, None), ("foot", 0.0, 0.055)):
            f, n = band_frac(V, T, bad, lo, hi)
            sel = (yc >= lo) if hi is None else ((yc >= lo) & (yc < hi))
            zf = 100.0 * a[sel & z].sum() / max(a[sel].sum(), 1e-12)
            print("    %-5s tris %4d  outside %6.2f%%  zero-uv %6.2f%%" % (nm, n, f, zf))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--body", default="work/verify/body.npz")
    ap.add_argument("--out-suffix", default="_r2")
    ap.add_argument("--uv-mode", default="donor", choices=("donor", "harm"))
    ap.add_argument("--no-densify", action="store_true")
    ap.add_argument("--no-rim", action="store_true")
    a = ap.parse_args()

    socks = [load_sock("R"), load_sock("L")]
    legal = donor_charts()
    img = None
    if a.report:
        report(socks, legal, img)

    if not a.fix:
        return

    sq_body = None
    if not a.no_rim and os.path.exists(a.body):
        b = hm.load_npz(a.body)
        sq_body = hm.SurfaceQuery(b["V"], b["T"])

    for s in socks:
        V, T, UV, W, I = s["V"], s["T"], s["UV"], s["W"], s["I"]
        side = "right" if s["path"].endswith("mod_R.npz") else "left"
        if a.uv_mode == "donor":
            UVf = refit_leg_uv(V, T, side)
        else:
            UVf = None
        if UVf is None:
            UVf, nfoot = harmonic_foot_uv(V, UV, T)
        else:
            UVf, nfoot = harmonic_foot_uv(V, UVf, T)
        UVf = legal_snap(UVf, legal)
        UVf = snap_triangles(V, T, UVf, legal)
        if sq_body is not None and not a.no_rim:
            V, spread = level_rim(V, T, sq_body)
        if not a.no_densify:
            V, T, UVf, W, I, added = densify(V, T, UVf, W, I)
            UVf = legal_snap(UVf, legal)
        out = s["path"].replace(".npz", a.out_suffix + ".npz")
        save_sock(out, s["name"] + a.out_suffix, V, T, UVf, W, I, vertex_normals(V, T))
        print("UV> wrote %s  %d v / %d t" % (out, len(V), len(T)))

    socks2 = [load_sock_path(p) for p in
              [s["path"].replace(".npz", a.out_suffix + ".npz") for s in socks]]
    report(socks2, legal)


def load_sock_path(p):
    d = np.load(p, allow_pickle=True)
    return dict(path=p, V=np.asarray(d["positions"], float),
                T=np.asarray(d["triangles"], int).reshape(-1, 3),
                UV=np.asarray(d["uv0"], float))


if __name__ == "__main__":
    main()






