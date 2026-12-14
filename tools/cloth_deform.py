# -*- coding: utf-8 -*-
"""Shape-preserving collision repair for a fitted garment.

Why not per-vertex pushes (the previous approach):
    each vertex was displaced along its own normal and then the field was smoothed.  Two
    neighbouring vertices with different normals (a pleat, a lace rim, a 1 mm-wide strap)
    end up centimetres apart, so the surface shatters into shards: measured on the old fits
    a garment edge stretched 10.8x while its neighbour collapsed to 0.1x.  That is the
    "distortion / split" a player sees, and no per-vertex metric can catch it after the fact.

What this tool does instead : constrained Laplacian deformation (as in mesh editing /
ARAP-style shape preservation, Sorkine 2005):

    min_X   || L X - L X_ref ||^2  +  lam * sum_{c in C} || x_c - t_c ||^2

  * L is the graph Laplacian of the *welded* surface, so UV-seam duplicates share one
    solution and can never drift apart (no cracks along seams, by construction).
  * L X - L X_ref keeps every vertex's offset from its neighbours, i.e. the local shape.
    A vertex is not moved on its own: it drags its neighbourhood the way a cloth panel
    would bend.
  * C = vertices that violate the clearance; t_c = nearest body point + clearance * normal.
  * The penalty lam is raised each outer iteration (penalty method), so the constraint is
    met with a smooth field instead of a sharp spike.

A rigid-ish drift is allowed on purpose: a garment may slide/bend to follow the body, it
may not fold into shards.  Distortion is measured against the *source* mesh, not against
the previous iterate, and the check runs every iteration.

usage:
  python tools/cloth_deform.py --src work/art/top_src.json --align work/fit/top_align.json \
      --body work/geom/body.npz --out work/fit/top_fixed.npz \
      --tight 衣服:0.004 --loose 裙后:0.03 --iters 12 --lam 20,50,120
"""
import argparse
import json
import sys

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import splu
from scipy.spatial import cKDTree

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
from mw.core import mesh as hm


# ---------------------------------------------------------------- topology

def weld(V, eps=1e-4):
    """Group coincident vertices.  Returns (wid, Vw, nw) with wid[i] the welded index."""
    tree = cKDTree(V)
    pairs = tree.query_pairs(eps, output_type="ndarray")
    parent = np.arange(len(V))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i, j in pairs:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri
    roots = np.array([find(i) for i in range(len(V))])
    uniq, wid = np.unique(roots, return_inverse=True)
    Vw = np.zeros((len(uniq), 3))
    cnt = np.zeros(len(uniq))
    np.add.at(Vw, wid, V)
    np.add.at(cnt, wid, 1)
    Vw /= cnt[:, None]
    return wid, Vw, len(uniq)


def graph_laplacian(nw, Tw, weight_mode="uniform"):
    """(Lx)_i = x_i - mean of neighbours.  Row-normalised, so it is a pure shape operator."""
    e = np.vstack([Tw[:, [0, 1]], Tw[:, [1, 2]], Tw[:, [2, 0]]])
    e = np.unique(np.sort(e, axis=1), axis=0)
    i = np.concatenate([e[:, 0], e[:, 1]])
    j = np.concatenate([e[:, 1], e[:, 0]])
    s = np.ones(len(i))
    Adj = sp.coo_matrix((s, (i, j)), shape=(nw, nw)).tocsr()
    deg = np.asarray(Adj.sum(axis=1)).ravel()
    deg[deg == 0] = 1.0
    Dinv = sp.diags(1.0 / deg)
    L = sp.identity(nw, format="csr") - Dinv @ Adj
    return L, e


# ---------------------------------------------------------------- geometry

def clearance_per_vertex(V, T, tri_mat, mats, specs, default):
    clr = np.full(len(V), default)
    for k, v in specs.items():
        if k in mats:
            vids = np.unique(T[tri_mat == mats.index(k)])
            clr[vids] = v
    return clr


def dist_to_body(bsq, P):
    d, cp, ti, bary = bsq.closest(P)
    nrm = np.einsum("ij,ijk->ik", bary, bsq.nv[bsq.T[ti]])
    ln = np.linalg.norm(nrm, axis=1)
    ln[ln < 1e-12] = 1.0
    return d, cp, nrm / ln[:, None], ti


def build_grid(V, nx, ny, nz, margin=0.12, box=None):
    """Coarse trilinear cage over the garment.  Returns (nodes, M) with D = M @ U.

    The cage is the whole point: the repair is expressed as the displacement of ~10^3 cage
    nodes, so the garment can only bend and stretch *coherently*.  A per-vertex field can
    put one vertex 4 mm away from its neighbour (the shards), a cage cannot.
    `box=(lo,hi)` restricts the cage to one part's bounding box, so a 1 cm cord can be
    bent to follow the back without the cage cell being 7 cm wide.
    """
    if box is None:
        lo = V.min(axis=0)
        hi = V.max(axis=0)
    else:
        lo = np.asarray(box[0], dtype=float)
        hi = np.asarray(box[1], dtype=float)
    span = np.maximum(hi - lo, 1e-6) * (1 + margin)
    cen = 0.5 * (lo + hi)
    lo, hi = cen - span / 2, cen + span / 2
    axes = [np.linspace(lo[d], hi[d], (nx, ny, nz)[d]) for d in range(3)]
    nodes = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    idx = [np.clip(np.searchsorted(axes[d], V[:, d]) - 1, 0, (nx, ny, nz)[d] - 2) for d in range(3)]
    frac = [(V[:, d] - axes[d][idx[d]]) / (axes[d][idx[d] + 1] - axes[d][idx[d]]) for d in range(3)]
    rows, cols, vals = [], [], []
    for c in range(8):
        cx, cy, cz = c & 1, (c >> 1) & 1, (c >> 2) & 1
        w = (frac[0] if cx else 1 - frac[0]) * (frac[1] if cy else 1 - frac[1]) * (frac[2] if cz else 1 - frac[2])
        ni = ((idx[0] + cx) * ny + (idx[1] + cy)) * nz + (idx[2] + cz)
        rows.append(np.arange(len(V)))
        cols.append(ni)
        vals.append(w)
    M = sp.coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                      shape=(len(V), len(nodes))).tocsr()
    return nodes, M


def grid_laplacian(nx, ny, nz):
    n = nx * ny * nz
    rows, cols = [], []
    idx = np.arange(n).reshape(nx, ny, nz)
    for d in range(3):
        a = [slice(None)] * 3
        b = [slice(None)] * 3
        a[d] = slice(0, -1)
        b[d] = slice(1, None)
        rows.append(idx[tuple(a)].ravel())
        cols.append(idx[tuple(b)].ravel())
    i = np.concatenate(rows + cols)
    j = np.concatenate(cols + rows)
    Adj = sp.coo_matrix((np.ones(len(i)), (i, j)), shape=(n, n)).tocsr()
    deg = np.asarray(Adj.sum(axis=1)).ravel()
    deg[deg == 0] = 1.0
    return sp.identity(n, format="csr") - sp.diags(1.0 / deg) @ Adj


def solve_cage(Lc, M, cons_idx, cons_tgt, cur, lam):
    """Solve the cage displacements U that satisfy the clearance constraints smoothly.

        min_U   || Lc U ||^2  +  lam * sum_c || (M U)_c - (t_c - x_c) ||^2

    The constraint rows go through M, so a garment vertex never moves on its own: it can
    only move as an interpolation of its 8 cage nodes.  Two coincident vertices therefore
    move identically (no seam cracks) and a 1 mm lace edge cannot be torn away from its
    neighbour (no shards).
    """
    nc = Lc.shape[0]
    if len(cons_idx) == 0:
        return cur.copy()
    Mc = M[cons_idx]
    A = sp.vstack([Lc, np.sqrt(lam) * Mc], format="csr")
    b = np.vstack([np.zeros((nc, 3)), np.sqrt(lam) * (cons_tgt - cur[cons_idx])])
    ATA = (A.T @ A).tocsc()
    lu = splu(ATA)
    U = np.empty((nc, 3))
    for k in range(3):
        U[:, k] = lu.solve(np.asarray(A.T @ b[:, k]).ravel())
    return cur + np.asarray(M @ U)


def shape_metrics(V, Vref, T):
    e = np.unique(np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1), axis=0)
    l0 = np.linalg.norm(Vref[e[:, 0]] - Vref[e[:, 1]], axis=1)
    l1 = np.linalg.norm(V[e[:, 0]] - V[e[:, 1]], axis=1)
    ok = l0 > 1e-5
    r = l1[ok] / l0[ok]
    a0 = hm.triangle_areas(Vref, T)
    a1 = hm.triangle_areas(V, T)
    ok2 = a0 > 1e-9
    ar = a1[ok2] / a0[ok2]
    return {
        "edge_ratio_max": float(r.max()) if len(r) else 0.0,
        "edge_gt125": int((r > 1.25).sum()), "edge_gt150": int((r > 1.50).sum()),
        "edge_lt080": int((r < 0.80).sum()), "edge_lt050": int((r < 0.50).sum()),
        "area_out_band": int(((ar < 0.6) | (ar > 1.7)).sum()),
        "area_min": float(ar.min()) if len(ar) else 0.0,
        "area_max": float(ar.max()) if len(ar) else 0.0,
    }


# ---------------------------------------------------------------- main

def back_height_field(bsq, step=0.002):
    """Rasterise the body's back (z < 0) into a height field z(x, y): the outer back surface.

    A strip that spans the back needs its *depth* to follow the back's cross-section curve, so
    the target has to be a smooth function of (x, y) — the per-vertex nearest point is not, it
    jumps between the flanks and the spine and crumples the strip when used as a target.
    """
    P = bsq.V
    back = P[P[:, 2] < 0.0]
    if len(back) == 0:
        return None
    x0, x1 = back[:, 0].min(), back[:, 0].max()
    y0, y1 = back[:, 1].min(), back[:, 1].max()
    nx = int(np.ceil((x1 - x0) / step)) + 3
    ny = int(np.ceil((y1 - y0) / step)) + 3
    Z = np.full((nx, ny), np.inf)
    ix = np.clip(((back[:, 0] - x0) / step).astype(int) + 1, 0, nx - 1)
    iy = np.clip(((back[:, 1] - y0) / step).astype(int) + 1, 0, ny - 1)
    np.minimum.at(Z, (ix, iy), back[:, 2])
    have = np.isfinite(Z)
    from scipy.ndimage import distance_transform_edt
    idx = distance_transform_edt(~have, return_distances=False, return_indices=True)
    Z = Z[tuple(idx)]
    return dict(x0=x0, y0=y0, step=step, Z=Z, have=have)

def sample_back(field, P):
    x0, y0, step, Z = field["x0"], field["y0"], field["step"], field["Z"]
    have = field["have"]
    fx = (P[:, 0] - x0) / step + 1
    fy = (P[:, 1] - y0) / step + 1
    nx, ny = Z.shape
    ok = (fx > 0) & (fx < nx - 2) & (fy > 0) & (fy < ny - 2)
    # a cell that was never sampled is a hole filled from elsewhere: projecting there would
    # drag the strip onto the flanks, so require real samples in the 2x2 neighbourhood.
    near = np.zeros(len(P), dtype=bool)
    cfx = np.clip(np.floor(fx).astype(int), 0, nx - 2)
    cfy = np.clip(np.floor(fy).astype(int), 0, ny - 2)
    for dx in (0, 1):
        for dy in (0, 1):
            near |= have[np.clip(cfx + dx, 0, nx - 1), np.clip(cfy + dy, 0, ny - 1)]
    ok = ok & near
    ix = np.clip(np.floor(fx).astype(int), 0, nx - 2)
    iy = np.clip(np.floor(fy).astype(int), 0, ny - 2)
    tx = np.clip(fx - ix, 0, 1)
    ty = np.clip(fy - iy, 0, 1)
    z = (Z[ix, iy] * (1 - tx) * (1 - ty) + Z[ix + 1, iy] * tx * (1 - ty)
         + Z[ix, iy + 1] * (1 - tx) * ty + Z[ix + 1, iy + 1] * tx * ty)
    return z, ok

def shift_above(V, T, tri_mat, mats, want, y0, delta, taper=0.04):
    """Translate everything above y0 by `delta`, tapering the move over `taper` metres.

    A collar band whose ring is offset from the neck (measured: 13.5 mm behind the neck axis)
    does not need to be *stretched* onto the neck — translating it is a rigid isometry, so this
    cannot stretch a single edge; the taper spreads the move over the fabric below, where a
    shear of a few percent costs almost nothing.
    """
    sel = [i for i, n in enumerate(mats) if n in want]
    vsel = np.unique(T[np.isin(tri_mat, sel)])
    if len(vsel) == 0:
        return V
    y = V[vsel, 1]
    w = np.clip((y - (y0 - taper)) / taper, 0.0, 1.0)
    w = w * w * (3 - 2 * w)
    V[vsel] += w[:, None] * np.asarray(delta, dtype=float)[None, :]
    print("DEFORM shift %s above y=%.3f by (%+.1f,%+.1f,%+.1f) mm, taper %.0f mm, %d verts moved"
          % (sorted(want), y0, delta[0] * 1000, delta[1] * 1000, delta[2] * 1000,
             taper * 1000, int((w > 1e-6).sum())))
    return V


def torso_axis(bsq, y, half=0.02):
    """Cross-section centre of the body at height y — the axis a band wraps around."""
    m = np.abs(bsq.V[:, 1] - y) < half
    if not m.any():
        return 0.0, 0.0
    return float(bsq.V[m, 0].mean()), float(bsq.V[m, 2].mean())


def body_radius_field(bsq, step_y=0.01, bins=144):
    """Outermost body radius r(theta, y) around the local torso axis."""
    ys = bsq.V[:, 1]
    y0, y1 = float(ys.min()), float(ys.max())
    ny = int(np.ceil((y1 - y0) / step_y)) + 1
    R = np.zeros((bins, ny))
    w = np.zeros((bins, ny))
    for j in range(ny):
        yc = y0 + j * step_y
        m = np.abs(ys - yc) < step_y
        if not m.any():
            continue
        cx, cz = torso_axis(bsq, yc, half=step_y)
        d = bsq.V[m] - np.array([cx, 0.0, cz])
        th = np.arctan2(d[:, 2], d[:, 0])
        r = np.hypot(d[:, 0], d[:, 2])
        b = np.clip(((th + np.pi) / (2 * np.pi) * bins).astype(int), 0, bins - 1)
        np.maximum.at(R[:, j], b, r)
        np.add.at(w[:, j], b, 1.0)
    have = w > 0
    R = np.where(have, R, 0.0)
    # fill empty (theta, y) cells from the nearest filled one so the field is closed
    from scipy.ndimage import distance_transform_edt
    idx = distance_transform_edt(~have, return_distances=False, return_indices=True)
    R = R[tuple(idx)]
    return dict(y0=y0, step_y=step_y, bins=bins, R=R)


def cyl_conform(V, T, tri_mat, mats, want, bsq, clr, smooth=1, max_stretch=1.6):
    """Wrap a band around the torso by radius substitution in cylindrical coordinates.

    theta and y are preserved and only the radius changes, so the band is *shorter around*
    (which is what a band that stands off the back is: cut for a bigger torso) while its
    angular order is untouched — no fold, no self-intersection, and every rim vertex lands on
    the body plus clearance instead of being pushed out by a cage (which tears narrow rims).
    """
    sel = [i for i, n in enumerate(mats) if n in want]
    vsel = np.unique(T[np.isin(tri_mat, sel)])
    if len(vsel) == 0:
        return V
    F = body_radius_field(bsq)
    P = V[vsel]
    out = P.copy()
    moved = np.zeros(len(vsel), dtype=bool)
    for k in range(len(vsel)):
        y = P[k, 1]
        j = int(round((y - F["y0"]) / F["step_y"]))
        if j < 0 or j >= F["R"].shape[1]:
            continue
        cx, cz = torso_axis(bsq, y)
        dx, dz = P[k, 0] - cx, P[k, 2] - cz
        r = np.hypot(dx, dz)
        if r < 1e-6:
            continue
        th = np.arctan2(dz, dx)
        b = int(np.clip((th + np.pi) / (2 * np.pi) * F["bins"], 0, F["bins"] - 1))
        rb = F["R"][b, j]
        if rb <= 0:
            continue
        r_new = min(max(rb + clr, r / max_stretch), r)  # only ever tighten
        if r_new <= 0:
            continue
        out[k] = [cx + dx / r * r_new, y, cz + dz / r * r_new]
        moved[k] = r_new < r - 1e-6
    E = np.vstack([T[np.isin(tri_mat, sel)][:, [0, 1]], T[np.isin(tri_mat, sel)][:, [1, 2]],
                   T[np.isin(tri_mat, sel)][:, [2, 0]]])
    pos = np.full(len(V), -1)
    pos[vsel] = np.arange(len(vsel))
    E = pos[E]
    E = E[(E >= 0).all(axis=1)]
    # smooth the *radial* delta so neighbours do not step, then reproject
    rad = out - P
    for _ in range(smooth):
        acc = np.zeros_like(rad)
        cnt = np.zeros(len(vsel))
        np.add.at(acc, E[:, 0], rad[E[:, 1]])
        np.add.at(acc, E[:, 1], rad[E[:, 0]])
        np.add.at(cnt, E[:, 0], 1.0)
        np.add.at(cnt, E[:, 1], 1.0)
        rad = 0.5 * rad + 0.5 * acc / np.maximum(cnt, 1)[:, None]
    V[vsel] = P + rad
    print("DEFORM cyl %s: %d verts, tightened %d, mean radius move %.1f mm, max %.1f mm"
          % (sorted(want), len(vsel), int(moved.sum()),
             np.linalg.norm(rad, axis=1).mean() * 1000,
             np.linalg.norm(rad, axis=1).max() * 1000))
    return V


def cyl_fix(V, T, tri_mat, mats, want, bsq, clr, smooth=3):
    """Push back out only the vertices a wrap left inside, along their own radial ray.

    A full cage solve re-inflates the whole band (the gather is undone); the residual after a
    wrap is a few millimetres on a handful of vertices, so a local radial nudge with a
    smoothed falloff is enough and leaves the gathered neighbours alone.
    """
    sel = [i for i, n in enumerate(mats) if n in want]
    vsel = np.unique(T[np.isin(tri_mat, sel)])
    if len(vsel) == 0:
        return V
    E = np.vstack([T[np.isin(tri_mat, sel)][:, [0, 1]], T[np.isin(tri_mat, sel)][:, [1, 2]],
                   T[np.isin(tri_mat, sel)][:, [2, 0]]])
    pos = np.full(len(V), -1)
    pos[vsel] = np.arange(len(vsel))
    E = pos[E]
    E = E[(E >= 0).all(axis=1)]
    for rnd in range(4):
        P = V[vsel]
        sd, _, _, _ = bsq.signed_parity(P)
        sd = np.asarray(sd).reshape(-1).astype(float)
        need = np.maximum(clr - sd, 0.0)
        if need.max() < 1e-5:
            break
        ys = np.round(P[:, 1], 4)
        ax = {float(y): torso_axis(bsq, float(y)) for y in np.unique(ys)}
        cx = np.array([ax[float(y)][0] for y in ys])
        cz = np.array([ax[float(y)][1] for y in ys])
        dx, dz = P[:, 0] - cx, P[:, 2] - cz
        r = np.hypot(dx, dz)
        r = np.where(r < 1e-6, 1e-6, r)
        d = np.zeros(len(vsel))
        d += need
        for _ in range(smooth):
            acc = np.zeros(len(vsel))
            cnt = np.zeros(len(vsel))
            np.add.at(acc, E[:, 0], d[E[:, 1]])
            np.add.at(acc, E[:, 1], d[E[:, 0]])
            np.add.at(cnt, E[:, 0], 1.0)
            np.add.at(cnt, E[:, 1], 1.0)
            d = np.maximum(0.5 * d + 0.5 * acc / np.maximum(cnt, 1), need)
        scale = (r + d) / r
        V[vsel] = np.stack([cx + dx * scale, P[:, 1], cz + dz * scale], axis=1)
    sd, _, _, _ = bsq.signed_parity(V[vsel])
    sd = np.asarray(sd).reshape(-1).astype(float)
    print("DEFORM cyl-fix %s: min clearance %.2f mm, still inside %d"
          % (sorted(want), sd.min() * 1000, int((sd < 0).sum())))
    return V


def cyl_pull(V, T, tri_mat, mats, want, bsq, clr, iters=14, max_pull=0.5):
    """Pull a band onto the body along each vertex's own radial ray (theta, y fixed).

    Bisection on the ray: the vertex slides toward the local torso axis until its true signed
    distance to the body is exactly `clr`.  Because every vertex keeps its angle and height,
    the map is monotone in radius — no fold — while the strip's width really does shorten,
    which is the only way a band that is "too flat for the back" can touch it.
    `max_pull` caps how much of the radius may be eaten (keeps the slide local).
    """
    sel = [i for i, n in enumerate(mats) if n in want]
    vsel = np.unique(T[np.isin(tri_mat, sel)])
    if len(vsel) == 0:
        return V
    P = V[vsel].copy()
    ys = np.unique(np.round(P[:, 1], 4))
    ax = {float(y): torso_axis(bsq, float(y)) for y in ys}
    cx = np.array([ax[float(y)][0] for y in np.round(P[:, 1], 4)])
    cz = np.array([ax[float(y)][1] for y in np.round(P[:, 1], 4)])
    dx, dz = P[:, 0] - cx, P[:, 2] - cz
    r = np.hypot(dx, dz)
    r = np.where(r < 1e-6, 1e-6, r)
    ux, uz = dx / r, dz / r
    sd0, _, _, _ = bsq.signed_parity(P)
    sd0 = np.asarray(sd0).reshape(-1).astype(float)
    # t = how far to slide along -radial; t=0 keeps the vertex, t=r_max eats max_pull of r
    lo = np.where(sd0 > clr, 0.0, 0.0)
    hi = np.where(sd0 > clr, r * max_pull, 0.0)
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        Q = np.stack([cx + ux * (r - mid), P[:, 1], cz + uz * (r - mid)], axis=1)
        sd, _, _, _ = bsq.signed_parity(Q)
        sd = np.asarray(sd).reshape(-1).astype(float)
        ok = sd >= clr
        lo = np.where(ok, mid, lo)
        hi = np.where(ok, hi, mid)
    t = lo
    # Erode the slide over the band's own mesh: neighbouring vertices must move together,
    # otherwise the short thickness edges (2–5 mm across the shell) collapse to zero length.
    E = np.vstack([T[np.isin(tri_mat, sel)][:, [0, 1]], T[np.isin(tri_mat, sel)][:, [1, 2]],
                   T[np.isin(tri_mat, sel)][:, [2, 0]]])
    pos = np.full(len(V), -1)
    pos[vsel] = np.arange(len(vsel))
    E = pos[E]
    E = E[(E >= 0).all(axis=1)]
    for _ in range(2):
        tmin = t.copy()
        np.minimum.at(tmin, E[:, 0], t[E[:, 1]])
        np.minimum.at(tmin, E[:, 1], t[E[:, 0]])
        t = tmin
    V[vsel] = np.stack([cx + ux * (r - t), P[:, 1], cz + uz * (r - t)], axis=1)
    print("DEFORM cyl-pull %s: %d verts, slid %d, mean %.1f mm, max %.1f mm"
          % (sorted(want), len(vsel), int((t > 1e-6).sum()), t.mean() * 1000, t.max() * 1000))
    return V


def strip_conform(V, T, tri_mat, mats, want, bsq, clr, smooth=2):
    """Lay a back-spanning strip onto the back's cross-section by a depth field z(x, y).

    x and y are preserved; only the depth follows the back plus clearance.  The target is a
    smooth raster of the body's back, so the strip curves into the spinal groove instead of
    being crumpled by nearest-point jumps.  Depth-only keeps the map a height field over the
    strip (cannot self-intersect).
    """
    sel = [i for i, n in enumerate(mats) if n in want]
    vsel = np.unique(T[np.isin(tri_mat, sel)])
    if len(vsel) == 0:
        return V
    field = back_height_field(bsq)
    if field is None:
        print("DEFORM strip %s: no back surface to conform to" % sorted(want))
        return V
    z, ok = sample_back(field, V[vsel])
    sd, _, _, _ = bsq.signed_parity(V[vsel])
    sd = np.asarray(sd).reshape(-1)
    tgt = z - clr  # outside the back is more negative z
    dz = np.where(ok, tgt - V[vsel, 2], 0.0)
    lim = np.maximum(sd - clr, 0.0)
    dz = np.clip(dz, -lim, lim)
    E = np.vstack([T[np.isin(tri_mat, sel)][:, [0, 1]], T[np.isin(tri_mat, sel)][:, [1, 2]],
                   T[np.isin(tri_mat, sel)][:, [2, 0]]])
    pos = np.full(len(V), -1)
    pos[vsel] = np.arange(len(vsel))
    E = pos[E]
    E = E[(E >= 0).all(axis=1)]
    for _ in range(smooth):
        acc = np.zeros(len(vsel))
        cnt = np.zeros(len(vsel))
        np.add.at(acc, E[:, 0], dz[E[:, 1]])
        np.add.at(acc, E[:, 1], dz[E[:, 0]])
        np.add.at(cnt, E[:, 0], 1.0)
        np.add.at(cnt, E[:, 1], 1.0)
        dz = 0.5 * dz + 0.5 * acc / np.maximum(cnt, 1)
        dz = np.clip(dz, -lim, lim)
    V[vsel, 2] += dz
    print("DEFORM strip %s: %d verts, depth move mean %.1f mm max %.1f mm"
          % (sorted(want), len(vsel), dz.mean() * 1000, np.abs(dz).max() * 1000))
    return V


def wrap_band(V, T, tri_mat, mats, want, bsq, clr, smooth=4):
    """Wrap a band that spans the back onto the body by a depth-only (height field) move.

    The band is wider than the back is deep: it bridges the spinal groove and touches the
    sides, so *any* per-vertex 3D projection folds it (min edge ratio 0.09).  Keeping x and
    y and moving only z cannot fold: it is a height field over the band's own surface.
    The depth offsets are smoothed over the band's mesh so the wrap is a curve, not facets.
    """
    sel = [i for i, n in enumerate(mats) if n in want]
    vsel = np.unique(T[np.isin(tri_mat, sel)])
    if len(vsel) == 0:
        return V
    E = np.vstack([T[np.isin(tri_mat, sel)][:, [0, 1]], T[np.isin(tri_mat, sel)][:, [1, 2]],
                   T[np.isin(tri_mat, sel)][:, [2, 0]]])
    pos = np.full(len(V), -1)
    pos[vsel] = np.arange(len(vsel))
    E = pos[E]
    E = E[(E >= 0).all(axis=1)]
    for rnd in range(3):
        d, cp, n, _ = dist_to_body(bsq, V[vsel])
        sd, _, _, _ = bsq.signed_parity(V[vsel])
        sd = np.asarray(sd).reshape(-1)
        dz = (cp[:, 2] + n[:, 2] * clr) - V[vsel, 2]
        lim = np.maximum(sd - clr, 0.0)  # moving along z by d changes the distance by at most |d|
        dz = np.clip(dz, -lim, lim)
        if abs(dz).max() < 1e-5:
            break
        for _ in range(smooth):
            acc = np.zeros(len(vsel))
            cnt = np.zeros(len(vsel))
            np.add.at(acc, E[:, 0], dz[E[:, 1]])
            np.add.at(acc, E[:, 1], dz[E[:, 0]])
            np.add.at(cnt, E[:, 0], 1.0)
            np.add.at(cnt, E[:, 1], 1.0)
            dz = 0.5 * dz + 0.5 * acc / np.maximum(cnt, 1)
            dz = np.clip(dz, -lim, lim)
        V[vsel, 2] += dz
    d, cp, n, _ = dist_to_body(bsq, V[vsel])
    print("DEFORM wrap %s: %d verts, remaining gap mean %.1f mm / max %.1f mm"
          % (sorted(want), len(vsel), np.asarray(d).reshape(-1).mean() * 1000,
             np.asarray(d).reshape(-1).max() * 1000))
    return V


def radial_fit(V, T, tri_mat, mats, want, bsq, clr, lo=0.70, step=0.005):
    """Tighten a band that wraps the torso by scaling it radially about the torso axis.

    A back band that stands 2 cm off the spine is too *big around*, not too flat: it was
    cut for a body with a deeper back.  A uniform radial shrink is a similarity of the band
    (edge ratio = k everywhere, no tear, no crumple), which is what tightening a band
    physically is.  The cage/vertex field instead crushes it (min edge ratio 0.10) because
    it pulls every vertex along its own normal.
    """
    sel = [i for i, n in enumerate(mats) if n in want]
    vsel = np.unique(T[np.isin(tri_mat, sel)])
    if len(vsel) == 0:
        return V
    y0, y1 = V[vsel, 1].min(), V[vsel, 1].max()
    bm = (bsq.V[:, 1] > y0) & (bsq.V[:, 1] < y1)
    cz = float(bsq.V[bm, 2].mean()) if bm.any() else float(V[vsel, 2].mean())
    base = V[vsel].copy()
    chosen = None
    for k in np.arange(1.0, lo - 1e-9, -step):
        P = np.stack([base[:, 0] * k, base[:, 1], cz + (base[:, 2] - cz) * k], axis=1)
        sd, _, _, _ = bsq.signed_parity(P)
        sd = np.asarray(sd).reshape(-1)
        if sd.min() >= clr * 0.9:
            chosen = k
    if chosen is None:
        chosen = lo
    V[vsel] = np.stack([base[:, 0] * chosen, base[:, 1], cz + (base[:, 2] - cz) * chosen], axis=1)
    print("DEFORM radial %s: k=%.3f about (0, %.3f)" % (sorted(want), chosen, cz))
    return V


def band_bend(V, T, tri_mat, mats, want, bsq, target, bin_m=0.010):
    """Bend a thin band/strap onto the body without changing its cross-section.

    A strap is a ribbon: the only legitimate deformation is curvature along its length.
    Each 1 cm slice along the principal axis is moved *rigidly* (so the width is untouched
    to the last decimal) and the slice offsets are smoothed, which is exactly a bend.
    A cage solve instead crushes the ribbon (min edge ratio 0.10) because a trilinear field
    has no notion of the band's frame.
    """
    sel = [i for i, n in enumerate(mats) if n in want]
    tsel = np.isin(tri_mat, sel)
    lab, _ = hm.components(len(V), T)
    tot = 0
    for k in range(int(lab.max()) + 1):
        vs = np.where(lab == k)[0]
        if len(vs) < 8:
            continue
        if not tsel[np.any(np.isin(T, vs), axis=1)].any():
            continue
        P = V[vs]
        c = P.mean(axis=0)
        w_, vec = np.linalg.eigh(np.cov((P - c).T))
        a = vec[:, -1]
        t = (P - c) @ a
        nb = max(4, int((t.max() - t.min()) / bin_m))
        edges = np.linspace(t.min(), t.max() + 1e-9, nb + 1)
        bidx = np.clip(np.digitize(t, edges) - 1, 0, nb - 1)
        delta = np.zeros((nb, 3))
        for b in range(nb):
            m = bidx == b
            if not m.any():
                continue
            moved = align_component(bsq, P[m], np.full(int(m.sum()), target), hug=True)
            delta[b] = moved.mean(axis=0) - P[m].mean(axis=0)
        for _ in range(3):  # smooth across slices: a bend, not a staircase
            nb_ = np.vstack([delta[:1], (delta[:-1] + delta[1:]) / 2, delta[-1:]])
            delta = 0.5 * delta + 0.5 * nb_[:nb]
        V[vs] = P + delta[bidx]
        tot += len(vs)
    print("DEFORM band-bend %s: %d verts" % (sorted(want), tot))
    return V


def align_component(bsq, Vs, clrs, hug=False):
    """Translate one connected component as a rigid body.

    Decoration that never entered the body must not be deformed at all, and a part that
    did enter (a shoulder strap 6 mm in) needs a few millimetres of slide, not a warp.
    With hug=True the component is also pulled as close to the body as the clearance
    allows -- a strap that stands 12 mm off the back is a visible gap, and sliding it in
    costs no shape at all.
    """
    for _ in range(8):
        d, cp, n, _ = dist_to_body(bsq, Vs)
        sd = np.where(np.einsum("ij,ij->i", Vs - cp, n) < 0, -d, d)
        bad = sd < clrs
        if not bad.any():
            break
        Vs = Vs + (cp[bad] + n[bad] * clrs[bad, None] - Vs[bad]).mean(axis=0)
    if not hug:
        return Vs
    d, cp, n, _ = dist_to_body(bsq, Vs)
    sd = np.where(np.einsum("ij,ij->i", Vs - cp, n) < 0, -d, d)
    dirv = -n.mean(axis=0)
    ln = np.linalg.norm(dirv)
    if ln < 1e-6:
        return Vs
    dirv /= ln
    best, best_off = None, 0.0
    for off in np.arange(0.0, 0.041, 0.002):
        W = Vs + dirv * off
        d2, cp2, n2, _ = dist_to_body(bsq, W)
        sd2 = np.where(np.einsum("ij,ij->i", W - cp2, n2) < 0, -d2, d2)
        if (sd2 < clrs).any():
            continue
        score = float(np.median(np.abs(sd2 - clrs)))
        if best is None or score < best:
            best, best_off = score, off
    return Vs + dirv * best_off


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", help="source garment json (rest shape for distortion metrics)")
    ap.add_argument("--from-npz", default=None, help="start from an npz instead of --src/--align")
    ap.add_argument("--align", default=None, help="align json (s,tx,ty,tz)")
    ap.add_argument("--body", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tight", action="append", default=[], help="mat:clearance (must be outside)")
    ap.add_argument("--float", action="append", default=[], help="mat:max clearance (must not float)")
    ap.add_argument("--default-clearance", type=float, default=0.002)
    ap.add_argument("--loose", type=float, default=0.03,
                    help="beyond this distance from the body a vertex is a hanging part, no float test")
    ap.add_argument("--iters", type=int, default=12)
    ap.add_argument("--lam", default="20,50,120", help="penalty schedule per outer iteration")
    ap.add_argument("--grid", default="9,15,9", help="cage resolution nx,ny,nz")
    ap.add_argument("--weld", type=float, default=1e-4)
    ap.add_argument("--sign", choices=["pseudo", "parity"], default="pseudo",
                    help="in/out test during the iterations; the final report always uses parity")
    ap.add_argument("--only", default=None,
                    help="comma separated materials that may be constrained; every other part is carried by the "
                         "field but never driven by a constraint (a choker that does not touch the body must not be "
                         "pulled 12 mm by the corset's constraints)")
    ap.add_argument("--freeze-y", type=float, default=None,
                    help="vertices above this height are neither constrained nor moved "
                         "(a collar that was widened in place instead of pushed)")
    ap.add_argument("--apply-only", action="store_true",
                    help="apply the solved field only to the --only materials; parts that were never inside the "
                         "body stay bit-identical to the source (shape preserved exactly)")
    ap.add_argument("--rigid-hug", action="store_true",
                    help="also slide rigid parts onto the body (closest safe placement)")
    ap.add_argument("--rigid", default=None,
                    help="comma separated materials moved as rigid bodies (per connected component) instead of "
                         "being warped")
    ap.add_argument("--cage-bbox", default=None,
                    help="comma separated materials whose bbox defines the cage (bend one cord, not the whole garment)")
    ap.add_argument("--shift", default=None, metavar="MATS:Y0:DX,DY,DZ[:TAPER]",
                    help="rigidly translate the given materials above Y0 (an isometry: cannot stretch); "
                         "the taper spreads the move over the fabric below")
    ap.add_argument("--neck-open", default=None, metavar="Y0,FACTOR",
                    help="scale the collar ring above Y0 radially about its own axis (widens a too-small neck "
                         "opening uniformly instead of letting the field tear the rim)")
    ap.add_argument("--cyl", default=None,
                    help="comma separated materials wrapped around the torso by radius substitution")
    ap.add_argument("--cyl-fix", default=None,
                    help="comma separated materials whose residual penetration is nudged back out radially")
    ap.add_argument("--cyl-pull", default=None,
                    help="comma separated materials pulled onto the body along their own radial ray")
    ap.add_argument("--cyl-pull-max", type=float, default=0.5)
    ap.add_argument("--cyl-smooth", type=int, default=1)
    ap.add_argument("--cyl-max", type=float, default=1.6,
                    help="most the band may be gathered in width (radius ratio, i.e. allowed compression)")
    ap.add_argument("--strip", default=None,
                    help="comma separated materials laid onto the back by the depth field z(x,y)")
    ap.add_argument("--strip-smooth", type=int, default=2)
    ap.add_argument("--wrap", default=None,
                    help="comma separated materials wrapped onto the body by a depth-only move")
    ap.add_argument("--wrap-smooth", type=int, default=4)
    ap.add_argument("--radial", default=None,
                    help="comma separated materials tightened radially about the torso axis (a band that is "
                         "too big around is a size problem, not a shape problem)")
    ap.add_argument("--radial-lo", type=float, default=0.70)
    ap.add_argument("--band", default=None,
                    help="comma separated materials bent onto the body as a ribbon (keeps the cross-section)")
    ap.add_argument("--band-target", type=float, default=0.006)
    ap.add_argument("--polish", type=int, default=0,
                    help="parity-sign polish passes at the end (fixes the few vertices whose pseudo-normal sign was wrong)")
    ap.add_argument("--report", default=None)
    a = ap.parse_args()

    # ---- load garment
    if a.from_npz:
        d = np.load(a.from_npz, allow_pickle=True)
        V = np.array(d["positions"], dtype=float)
        T = np.array(d["triangles"], dtype=np.int64).reshape(-1, 3)
        UV = np.array(d["uv0"], dtype=float) if "uv0" in d else None
        mats = [str(m) for m in d["mats"]] if "mats" in d else ["衣服"]
        tri_mat = np.array(d["tri_mat"], dtype=np.int64) if "tri_mat" in d else np.zeros(len(T), dtype=np.int64)
    else:
        s = hm.load_src(a.src)
        V = np.array(s["V"], dtype=float)
        T = np.array(s["T"], dtype=np.int64)
        UV = np.array(s["UV"], dtype=float)
        mats = s["mats"]
        tri_mat = np.array(s["tri_mat"], dtype=np.int64)
        al = json.load(open(a.align, encoding="utf-8"))
        s_ = float(al["s"])
        t = np.array([al["tx"], al["ty"], al["tz"]], dtype=float)
        V = s_ * np.stack([V[:, 0], V[:, 2], -V[:, 1]], axis=1) + t

    Vref = V.copy()
    b = hm.load_npz(a.body)
    bsq = hm.SurfaceQuery(b["V"], b["T"])

    if a.shift:
        head, ys, rest = a.shift.split(":", 2)
        dvec, _, tap = rest.partition(":")
        dv = [float(x) for x in dvec.split(",")]
        taper = float(tap) if tap else 0.04
        V = shift_above(V, T, tri_mat, mats, {m.strip() for m in head.split(",") if m.strip()},
                        float(ys), dv[:3], taper)

    if a.neck_open:
        parts = [float(x) for x in a.neck_open.split(",")]
        y0, fac = parts[0], parts[1]
        width = parts[2] if len(parts) > 2 else 0.0
        dress = [i for i, n in enumerate(mats) if n == "衣服"]
        vsel = np.unique(T[np.isin(tri_mat, dress)])
        vsel = vsel[V[vsel, 1] > y0 - width]
        if len(vsel):
            bm = np.abs(b["V"][:, 1] - (y0 + 0.02)) < 0.02
            if bm.any():
                bc = b["V"][bm].mean(axis=0)
                cen = np.array([bc[0], y0, bc[2]])
            else:
                cen = V[vsel].mean(axis=0)
            if width > 0:
                ramp = np.clip((V[vsel, 1] - (y0 - width)) / width, 0.0, 1.0)
                f = 1.0 + (fac - 1.0) * ramp * ramp * (3 - 2 * ramp)
            else:
                f = fac
            d = V[vsel] - cen
            d[:, 0] *= f
            d[:, 2] *= f
            V[vsel] = cen + d
            print("DEFORM neck-open: %d verts, x%.3f above y=%.3f (taper %.3f m)"
                  % (len(vsel), fac, y0, width))

    if a.cyl_pull:
        want = {m.strip() for m in a.cyl_pull.split(",") if m.strip()}
        V = cyl_pull(V, T, tri_mat, mats, want, bsq, 0.003, max_pull=a.cyl_pull_max)

    if a.cyl:
        want = {m.strip() for m in a.cyl.split(",") if m.strip()}
        V = cyl_conform(V, T, tri_mat, mats, want, bsq, 0.003, a.cyl_smooth, a.cyl_max)

    if a.cyl_fix:
        want = {m.strip() for m in a.cyl_fix.split(",") if m.strip()}
        V = cyl_fix(V, T, tri_mat, mats, want, bsq, 0.003)

    if a.strip:
        want = {m.strip() for m in a.strip.split(",") if m.strip()}
        V = strip_conform(V, T, tri_mat, mats, want, bsq, 0.003, a.strip_smooth)

    if a.wrap:
        want = {m.strip() for m in a.wrap.split(",") if m.strip()}
        V = wrap_band(V, T, tri_mat, mats, want, bsq, 0.003, a.wrap_smooth)

    if a.radial:
        want = {m.strip() for m in a.radial.split(",") if m.strip()}
        V = radial_fit(V, T, tri_mat, mats, want, bsq, 0.002, lo=a.radial_lo)

    if a.band:
        want = {m.strip() for m in a.band.split(",") if m.strip()}
        V = band_bend(V, T, tri_mat, mats, want, bsq, a.band_target)

    tight = {}
    for spec in a.tight:
        mn, _, val = spec.partition(":")
        tight[mn] = float(val)
    loose_spec = {}
    for spec in a.float:
        mn, _, val = spec.partition(":")
        loose_spec[mn] = float(val)
    clr = clearance_per_vertex(V, T, tri_mat, mats, tight, a.default_clearance)
    maxclr = np.full(len(V), np.inf)
    if loose_spec:
        maxclr = clearance_per_vertex(V, T, tri_mat, mats, loose_spec, np.inf)
    can = np.ones(len(V), dtype=bool)
    if a.only:
        want = {m.strip() for m in a.only.split(",") if m.strip()}
        can = np.isin(tri_mat, [i for i, n in enumerate(mats) if n in want])
        v_ok = np.zeros(len(V), dtype=bool)
        v_ok[T[can].ravel()] = True
        can = v_ok
        print("DEFORM constrained materials %s: %d / %d verts eligible" % (sorted(want), int(can.sum()), len(V)))
    if a.freeze_y is not None:
        frozen = V[:, 1] >= a.freeze_y
        can = can & ~frozen
        print("DEFORM frozen above y=%.3f: %d verts" % (a.freeze_y, int(frozen.sum())))

    wid, Vw, nw = weld(V, a.weld)
    clrV = clr
    grid = [int(x) for x in a.grid.split(",")]
    box = None
    if a.cage_bbox:
        want = {m.strip() for m in a.cage_bbox.split(",") if m.strip()}
        sel = [i for i, n in enumerate(mats) if n in want]
        vb = np.unique(T[np.isin(tri_mat, sel)])
        if len(vb):
            box = (V[vb].min(axis=0), V[vb].max(axis=0))
            print("DEFORM cage box from %s: %d verts" % (sorted(want), len(vb)))
    nodes, M = build_grid(V, grid[0], grid[1], grid[2], box=box)
    Lc = grid_laplacian(*grid)
    print("DEFORM cage %dx%dx%d = %d nodes over %d garment verts" % (grid[0], grid[1], grid[2], len(nodes), len(V)))

    lams = [float(x) for x in a.lam.split(",")]
    apply_mask = None
    if a.apply_only:
        # a binary mask makes a hard step at the material boundary and tears the dress along
        # that seam; taper the applied displacement over a few rings instead.
        apply_mask = can.astype(float)
        E = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
        for _ in range(4):
            acc = np.zeros(len(V))
            cnt = np.zeros(len(V))
            np.add.at(acc, E[:, 0], apply_mask[E[:, 1]])
            np.add.at(acc, E[:, 1], apply_mask[E[:, 0]])
            np.add.at(cnt, E[:, 0], 1.0)
            np.add.at(cnt, E[:, 1], 1.0)
            apply_mask = 0.5 * apply_mask + 0.5 * acc / np.maximum(cnt, 1)
        print("DEFORM apply taper: %d full, %d partial" % (int((apply_mask > 0.99).sum()),
                                                           int(((apply_mask > 0.01) & (apply_mask < 0.99)).sum())))
    rigid_mask = None
    rigid_comps = []
    if a.rigid:
        want = {m.strip() for m in a.rigid.split(",") if m.strip()}
        sel = [i for i, n in enumerate(mats) if n in want]
        vsel = np.zeros(len(V), dtype=bool)
        vsel[T[np.isin(tri_mat, sel)].ravel()] = True
        rid = set(np.unique(T[np.isin(tri_mat, sel)]).tolist())
        Vrid = V[vsel]
        Trid = np.array([np.searchsorted(np.where(vsel)[0], t) for t in T[np.isin(tri_mat, sel)]])
        lab, _ = hm.components(len(Vrid), Trid)
        rigid_comps = [np.where(vsel)[0][lab == k] for k in range(int(lab.max()) + 1)]
        rigid_comps = [c for c in rigid_comps if len(c) > 3]
        rigid_mask = vsel
        print("DEFORM rigid materials %s: %d verts in %d components" % (sorted(want), int(vsel.sum()), len(rigid_comps)))
    print("DEFORM start %s" % json.dumps(shape_metrics(V, Vref, T)))

    for it in range(a.iters):
        lam = lams[min(it, len(lams) - 1)]
        v_prev = V.copy()
        d, cp, n, _ = dist_to_body(bsq, V)
        if a.sign == "parity":
            sd, _, _, _ = bsq.signed_parity(V)
        else:
            sd = np.where(np.einsum("ij,ij->i", V - cp, n) < 0, -d, d)
        pen = np.where(sd < 0, d, 0.0)
        need_out = (pen > 1e-6) | ((d < clrV) & (d < a.loose))
        # never pull a hanging part (skirt tail far from the body) onto the surface
        need_out &= ~(sd > a.loose)
        need_in = np.isfinite(maxclr) & (d > maxclr) & (d < a.loose) & (sd > 0)
        need_out &= can
        need_in &= can
        idx = np.where(need_out | need_in)[0]
        if len(idx) == 0:
            print("DEFORM iter %2d lam %5.0f  satisfied" % (it, lam))
            break
        tgt = np.empty((len(idx), 3))
        out = need_out[idx]
        tgt[out] = cp[idx][out] + n[idx][out] * clrV[idx][out, None]
        ins = ~out
        if ins.any():
            tgt[ins] = cp[idx][ins] + n[idx][ins] * maxclr[idx][ins, None]
        V = solve_cage(Lc, M, idx, tgt, V, lam)
        if apply_mask is not None:
            V = v_prev + (V - v_prev) * apply_mask[:, None]
        if rigid_mask is not None:
            for comp in rigid_comps:
                V[comp] = align_component(bsq, V[comp], clrV[comp], a.rigid_hug)
        m = shape_metrics(V, Vref, T)
        print("DEFORM iter %2d lam %5.0f  constrained %4d  pen %4d max %5.2fmm | edge>1.25 %4d >1.5 %3d <0.8 %4d | area out %3d max %5.2f"
              % (it, lam, len(idx), int((pen > 1e-6).sum()), pen.max() * 1000,
                 m["edge_gt125"], m["edge_gt150"], m["edge_lt080"], m["area_out_band"], m["area_max"]))

    d, cp, n, _ = dist_to_body(bsq, V)
    sd, _, _, _ = bsq.signed_parity(V)
    if a.polish:
        # The pseudo-normal sign is right almost everywhere; the few vertices where the parity
        # test disagrees sit in a concave pocket (armpit).  Push them out and extend that
        # displacement *harmonically* over the mesh (sparse solve, Dirichlet at those
        # vertices): the field stays smooth, so no edge is torn by a single spike.
        E = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
        rows = np.concatenate([E[:, 0], E[:, 1]])
        cols = np.concatenate([E[:, 1], E[:, 0]])
        adj = sp.coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(V), len(V))).tocsr()
        deg = np.asarray(adj.sum(axis=1)).ravel()
        Lg = sp.diags(deg) - adj
        for _ in range(a.polish):
            sd, cp, n, _ = bsq.signed_parity(V)
            bad = np.where(sd < clrV)[0]
            if len(bad) == 0:
                break
            u = np.zeros_like(V)
            u[bad] = (cp[bad] + n[bad] * clrV[bad, None]) - V[bad]
            free = np.ones(len(V), dtype=bool)
            free[bad] = False
            A = Lg[free][:, free].tocsc()
            A = A + sp.identity(A.shape[0], format="csc") * 1e-8  # isolated verts would be singular
            lu = splu(A)
            for ax in range(3):
                rhs = -Lg[free][:, bad] @ u[bad, ax]
                u[free, ax] = lu.solve(rhs)
            V = V + u
        sd, cp, n, _ = bsq.signed_parity(V)
        d, cp, n, _ = dist_to_body(bsq, V)
        print("DEFORM polish: %d vertices still inside (max %.2f mm)"
              % (int((sd < 0).sum()), float(np.clip(-sd, 0, None).max() * 1000)))
    pen = np.where(sd < 0, d, 0.0)
    m = shape_metrics(V, Vref, T)
    print("DEFORM final pen %d (%.2f%%) max %.2f mm | edge>1.25 %d >1.5 %d <0.8 %d | area out %d | max edge ratio %.3f"
          % (int((pen > 1e-6).sum()), 100 * (pen > 1e-6).mean(), pen.max() * 1000,
             m["edge_gt125"], m["edge_gt150"], m["edge_lt080"], m["area_out_band"], m["edge_ratio_max"]))

    out = a.from_npz or a.out.replace(".npz", ".npz")
    hm.save_npz(a.out, V, T, UV=UV, name="deformed", tri_mat=tri_mat,
                mats=np.array(mats, dtype=object))
    rep = {"verts": int(len(V)), "tris": int(len(T)), "pen_verts": int((pen > 1e-6).sum()),
           "pen_max_mm": float(pen.max() * 1000), "shape": m}
    if a.report:
        json.dump(rep, open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("DEFORM> wrote", a.out)


if __name__ == "__main__":
    main()
