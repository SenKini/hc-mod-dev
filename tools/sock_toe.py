# -*- coding: utf-8 -*-
"""Close the sock's toe end with a real cap instead of warping the toes' surface.

Why a cap
---------
The body's foot has five separate toes.  The sock's fabric spans the grooves between them,
so over the toes the sock has *less* area than the skin: the skin dips in and out of every
groove, the fabric goes straight across.  Moving the skin's dense toe vertices onto that
spanned surface has to pile the surplus up somewhere -- measured, that gave a creased,
faceted toe with skin poking through (renders t2-t4).  The toe end is therefore rebuilt the
way the vanilla socks are: cut in front of the toes, loft a cap to the front.

The cut
-------
The shell's vertices include coincident duplicates along its seam, and a plane crossing one
of those turns the boundary into open chains (measured: 159 boundary edges when the plane
split triangles around them).  So the cut ring is walked on a *position-keyed* boundary and
represented by one vertex per position.  The shell behind the plane is left untouched, so
its seam, UVs and weights stay exactly as built.

The ring is snapped onto the plane in z only.  Where the shell crosses the plane on a steep
slope -- the big toe's front-top rise -- that snap can move a vertex down *into* the skin
(measured: one vertex per foot at 1.8 mm penetration, exactly on the plane).  Moving the
plane itself does not help: the ring vertices' own x/y already sit inside the toe's bulk, so
every plane from the cut back to 4 mm behind it leaves the same vertex buried (measured:
-1.8 mm at zc, -3.4 mm at zc-4 mm).  `repair_cap()` therefore includes the cut ring in its
selection and pushes any buried vertex straight out along the body normal.

The cap
-------
Ring 0 is the cut ring itself, snapped only in z: snapping it radially as well tucks the
shell into the cap and leaves a crease (render t10).  Every following ring is the toe
envelope's outline (`sock_foot.py`) at that ring's z, at the cut ring's own angles, plus the
standoff, plus a `(r_ring0 - r_env(zc) - off)` term that fades out so the seam stays
continuous without moving the ring.  Rings bunch towards the front (`sin` spacing), the
radii shrink monotonically, and the last ring closes to a pole just in front of the toes,
so the cap cannot fold and the nose is covered: putting the second-to-last ring far behind
the toe tips is what left them a hair proud of the sock (measured, render c2).

    python tools/sock_toe.py --sock work/socks/_shell_R.npz --body work/verify/body.npz \
        --side plus --zc 0.055 --out work/socks/_c_R.npz
"""
import argparse
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mw.core import mesh as hm  # noqa: E402
import sock_foot as sf  # noqa: E402


def _pos_key(P, tol=1e-6):
    return [tuple(x) for x in np.round(P / tol).astype(np.int64)]


def boundary_ring(P, T):
    """Boundary cycles of T keyed by *position*, plus a position -> vertex map.

    The graph is built on positions, not triangle-edge identity: the shell carries
    coincident duplicates along its seam, and after the cut ring is snapped onto the plane
    two of those duplicates can land on one point.  Counting each duplicate's triangles
    separately would leave that point with four half-edges and break the walk; merging them
    keeps the ring a single closed cycle (detail in `snap_ring`).

    A loop need not be 2-regular at every vertex -- where the cut grazes a near-vertical
    wall it crosses a pair of seam duplicates, so one position shows degree 4 as two
    parallel edges through the same point (measured: 45 boundary edges over 45 positions,
    one such vertex).  Components are found by union-find and ordered by walking unused
    half-edges (Euler); a component whose walk ends before consuming all its edges is an
    open chain from a tear, not a loop, and drops out instead of dragging the cap loft
    through unrelated geometry (measured: one stray calf tear turned the "ring" into a
    96-vertex chain up the leg).
    """
    key = _pos_key(P)
    cnt = {}
    rep = {}
    for tri in T:
        for i in range(3):
            a, b = key[tri[i]], key[tri[(i + 1) % 3]]
            e = (a, b) if a <= b else (b, a)
            cnt[e] = cnt.get(e, 0) + 1
            rep.setdefault(a, int(tri[i]))
            rep.setdefault(b, int(tri[(i + 1) % 3]))
    bnd = [e for e, c in cnt.items() if c == 1 and e[0] != e[1]]
    if not bnd:
        return [], rep
    adj, par = {}, {}

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for a, b in bnd:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
        par.setdefault(a, a)
        par.setdefault(b, b)
        ra, rb = find(a), find(b)
        if ra != rb:
            par[ra] = rb
    groups = {}
    for k in adj:
        groups.setdefault(find(k), []).append(k)
    cycles = []
    for g in groups.values():
        if any(len(adj[k]) % 2 for k in g):
            continue                      # an open chain from a tear, not a loop
        nedge = sum(len(adj[k]) for k in g) // 2
        pool = {k: list(adj[k]) for k in g}
        start = min(g, key=lambda k: (P[rep[k], 2], P[rep[k], 0], P[rep[k], 1]))
        cyc, cur = [start], start
        while pool[cur]:
            nxt = pool[cur].pop()
            pool[nxt].remove(cur)
            cyc.append(nxt)
            cur = nxt
        if len(cyc) - 1 == nedge and cyc[0] == cyc[-1]:
            cycles.append(cyc[:-1])       # Euler circuit: every edge used exactly once
    return cycles, rep


def snap_ring(P1, ring, zc):
    """Snap the cut ring onto the plane in z only, welding duplicates that coincide there.

    The shell's seam runs right through the toe region, so a ring vertex and its seam
    duplicate can sit at the SAME xy but different z (measured: v532 at z 0.054761 and its
    twin v591 at z 0.057033, identical [0.039597, 0.031173]).  Two vertices sharing an xy
    position form a zero-area vertical sliver strip between the loft's first rings, which
    shows up as a second micro-loop in every section from the plane to just past it.  A
    global proximity weld was tried and rejected -- cap loft rings sit ~0.4 mm apart in xy
    near the tip, so welding all close pairs shredded the loft (sections jumped from 2 loops
    to 6).  Welding is therefore restricted to *coincident-xy* pairs: exact twins of a ring
    vertex anywhere in the mesh, plus consecutive ring neighbours closer than `tol` after
    snapping.  Dropped verts are removed from P1 outright (the caller re-indexes triangles
    and keeps only vertices still referenced), so no stale twin survives into the final
    mesh.  Returns (P1, remap_or_None, ring); `remap` maps old vertex indices to new ones.
    """

    def collapse_xy(P, ring, parent):
        n = len(ring)
        drop = np.zeros(n, bool)
        for i in range(n):
            j = (i + 1) % n
            if drop[i]:
                continue
            dxy = float(np.hypot(*(P[ring[i], :2] - P[ring[j], :2])))
            if dxy < tol:
                drop[j] = True
        prev_kept = None
        for i in range(n):
            r = int(ring[i])
            if not drop[i]:
                prev_kept = r
            elif prev_kept is not None:
                parent[r] = prev_kept
        return np.array([r for i, r in enumerate(ring) if not drop[i]], np.int64)

    tol = 0.0006
    parent = {}
    new_ring = collapse_xy(P1, ring, parent)

    # exact-xy twins of any kept ring vertex: merge them into the keeper regardless of z.
    # Measured: v532 at z 0.054761 and its seam twin v591 at z 0.057033 share xy exactly;
    # the twin must be found BEFORE the snap moves the ring onto the plane.
    keys = _pos_key(P1[:, :2])
    owner = {}
    for v in new_ring:
        owner.setdefault(keys[int(v)], int(v))
    ring_set = set(int(v) for v in new_ring)
    for v in range(len(P1)):
        if v in parent or v in ring_set:
            continue
        k = keys[v]
        if k in owner and float(np.hypot(*(P1[v, :2] - P1[owner[k], :2]))) < tol:
            parent[v] = owner[k]

    def root(v):
        while v in parent:
            v = parent[v]
        return v

    if not parent:
        P1[ring, 2] = zc
        return P1, None, new_ring
    keep = np.array([root(v) == v for v in range(len(P1))])
    rid = -np.ones(len(P1), np.int64)
    rid[keep] = np.arange(int(keep.sum()))
    remap = np.full(len(P1), -1, np.int64)
    for v in range(len(P1)):
        r = root(v)
        remap[v] = rid[r] if keep[r] else -1
    Q = P1[keep].copy()
    Q[remap[ring], 2] = zc
    return Q, remap, remap[new_ring]


def cut_and_cap(P, T, zc, env, off, nring=9):
    """Cut the shell in front of the toes and loft a cap.  Returns (P2,T2,par,used,info)."""
    cent = P[T].mean(axis=1)
    keep = cent[:, 2] <= zc
    T1 = T[keep]
    # Seam duplicates: rows of P that sit at the same spot as an earlier row (the UV seam
    # splits some shell vertices).  Fold every duplicate onto its first occurrence BEFORE
    # collecting `used`, so `used` only ever names canonical rows -- the caller indexes its
    # per-vertex identity array with these values, and a twin row has no identity there.
    key = np.ascontiguousarray(np.round(P * 1e6).astype(np.int64))
    _, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    # canonical row per position: the lowest original index sharing the same rounded xyz.
    # Ties must keep BOTH rows (they belong to different triangles); only exact-duplicate
    # rows are folded, and folding happens at the `used` collection, not inside T1.
    order = np.argsort(inv, kind="stable")
    sinv = inv[order]
    grp_start = np.concatenate([[0], np.nonzero(sinv[1:] != sinv[:-1])[0] + 1])
    run_len = np.diff(np.concatenate([grp_start, [len(order)]]))
    canon = order[grp_start]
    within = np.arange(len(order)) - np.repeat(grp_start, run_len)
    src = np.empty(len(P), np.int64)
    src[order] = np.where(within == 0, order, np.repeat(canon, run_len))
    used = np.unique(src[T1])      # ORIGINAL-P indices of every vertex kept by the cut
    used = np.unique(src[T1])      # ORIGINAL-P indices of every vertex kept by the cut
    remap = -np.ones(len(P), np.int64)
    remap[used] = np.arange(len(used))
    P1 = P[used].copy()
    T1 = remap[src[T1]]            # fold seam duplicates into their canonical row
    T1 = T1[(T1[:, 0] != T1[:, 1]) & (T1[:, 1] != T1[:, 2]) & (T1[:, 2] != T1[:, 0])]

    cycles, rep = boundary_ring(P1, T1)
    rows = []
    for cyc in cycles:
        idx = np.array([rep[k] for k in cyc], np.int64)
        rows.append({"idx": idx, "n": int(len(idx)), "z": float(P1[idx, 2].mean())})
    if not rows:
        raise SystemExit("toe cap: the cut left no boundary")
    cut = min(rows, key=lambda r: abs(r["z"] - zc))
    ring = cut["idx"]
    if len(ring) < 8:
        raise SystemExit("toe cap: cut ring has only %d vertices" % len(ring))
    P1, weld, ring = snap_ring(P1, ring, zc)
    if weld is not None:
        # Welded-away P1 verts must leave the mesh entirely; their UV identity folds onto
        # the keeper (weld maps old P1 index -> new, -1 for dropped).  `used` indexes the
        # ORIGINAL shell P, so chain it through both remaps -- a stale twin kept alive was
        # copied into the final mesh right beside its snapped keeper, and the sections
        # counted that sliver as a second loop.
        T1 = weld[T1]
        # drop triangles that collapsed when the duplicates were welded
        T1 = T1[(T1[:, 0] != T1[:, 1]) & (T1[:, 1] != T1[:, 2]) & (T1[:, 2] != T1[:, 0])]
        kept = np.unique(T1)
        reidx = -np.ones(len(P1), np.int64)
        reidx[kept] = np.arange(len(kept))
        P1 = P1[kept]
        T1 = reidx[T1]
        ring = reidx[ring]
        # fold welded originals onto their keeper's slot in the filtered `used` list
        ucur = weld[remap[used]]
        keepmask = (ucur >= 0) & (reidx[np.clip(ucur, 0, len(reidx) - 1)] >= 0)
        used = used[keepmask]
        par_pre = np.where(ucur >= 0, reidx[np.clip(ucur, 0, len(reidx) - 1)], 0)[keepmask]

    k0 = int(np.argmin(np.abs(env.z - zc)))
    cen0 = np.array([env.cen[k0, 0], env.cen[k0, 1], zc])
    phi = np.arctan2(P1[ring, 1] - cen0[1], P1[ring, 0] - cen0[0])
    r0 = np.linalg.norm(P1[ring, :2] - cen0[None, :2], axis=1)
    r_env0 = env.radius(zc, phi)
    seam = r0 - r_env0 - off
    # Only a *positive* seam deviation may be carried into the cap: where the built shell
    # sits inside the envelope, carrying that inward would pull the cap into the skin
    # (measured: 53 of 388 toe vertices left proud by up to 1.36 mm).
    seam_up = np.maximum(seam, 0.0)

    def cen_at(zj):
        t = (zj - env.z[0]) / max(env.z[-1] - env.z[0], 1e-12)
        t = float(np.clip(t, 0.0, 1.0)) * (len(env.z) - 1)
        i = int(np.clip(np.floor(t), 0, len(env.z) - 2))
        f = t - i
        return env.cen[i] * (1.0 - f) + env.cen[i + 1] * f

    z_tip = float(env.z[-1])
    z_apex = z_tip + off
    zs = np.array([zc + (z_tip - zc) * np.sin(0.5 * np.pi * j / float(nring + 1))
                   for j in range(nring + 2)])
    nv = len(P1)
    newP, newT, loft_par = [P1], [T1], []
    prev = ring
    for j in range(1, nring + 1):
        u = j / float(nring + 1)
        zj = zs[j]
        # The outline's radius does not fall smoothly towards the tip: the longest toe just
        # stops, so the section hull drops from ~21 mm to ~6 mm within 2 mm of z.  A loft
        # straight through those two rings cuts the corner and comes out *inside* the toes
        # (measured: 17 of 388 toe vertices, up to 1.15 mm).  Taking the max over each
        # ring's own z cell keeps the straight loft outside the envelope everywhere, at the
        # cost of a slightly blunter nose -- which is how a real sock's toe looks anyway.
        half = 0.5 * max(zs[j + 1] - zs[j - 1], 1e-4)
        cell = np.linspace(zj - half, zj + half, 5)
        R = env.radius(cell[0], phi).copy()
        for zc2 in cell[1:]:
            R = np.maximum(R, env.radius(zc2, phi))
        R += off + seam_up * (1.0 - u) ** 2
        cj = cen_at(zj)
        idx = np.arange(nv, nv + len(phi))
        newP.append(np.stack([cj[0] + R * np.cos(phi), cj[1] + R * np.sin(phi),
                              np.full(len(phi), zj)], 1))
        loft_par.append(prev.copy())
        nv += len(phi)
        newT.append(np.concatenate([
            np.stack([prev, np.roll(prev, -1), np.roll(idx, -1)], 1),
            np.stack([prev, np.roll(idx, -1), idx], 1)], 0))
        prev = idx
    apex = nv
    ca = cen_at(z_apex)
    newP.append(np.array([[ca[0], ca[1], z_apex]]))
    newT.append(np.stack([prev, np.roll(prev, -1), np.full(len(prev), apex)], 1))

    P2 = np.concatenate(newP, 0).astype(float)
    T2 = np.concatenate(newT, 0).astype(np.int64)

    cap = T2[len(T1):]
    fn = np.cross(P2[cap[:, 1]] - P2[cap[:, 0]], P2[cap[:, 2]] - P2[cap[:, 0]])
    out = P2[cap].mean(axis=1) - cen0[None, :]
    if float(np.einsum("ij,ij->i", fn, out).sum()) < 0.0:
        T2[len(T1):] = cap[:, [0, 2, 1]]

    if weld is not None:
        par = np.concatenate([par_pre] + loft_par + [ring[:1]])
    else:
        par = np.concatenate(loft_par + [ring[:1]])
    info = {"zc": float(zc), "cut_tris": int((~keep).sum()), "ring": int(len(ring)),
            "cycles": int(len(rows)), "rings": int(nring), "z_apex": float(z_apex),
            "new_verts": int(len(P2) - len(P1)), "ring_start": int(ring.min()),
            "dev_min_mm": float(seam.min() * 1000), "dev_max_mm": float(seam.max() * 1000),
            "others": [("n=%d z=%.3f" % (r["n"], r["z"])) for r in rows if r is not cut]}
    return P2, T2, par, used, info


def repair_cap(P2, start, sq_body, min_clear):
    """Push the cap's vertices (indices >= `start`: the cut ring, lofted rings and pole) out
    to `min_clear` standoff along the body's outward normal field.

    The loft follows the convex-hull envelope; on the toes' front-top slope that hull sits
    up to 2 mm inside the real surface (measured: one vertex per foot at 1.8 mm penetration,
    exactly on the cut plane).  Pushing along the body normal is radial there, so the cap
    stays convex and the seam with the untouched shell behind the plane survives.
    Returns the number of repaired vertices.
    """
    sel = np.arange(start, len(P2))
    fixed = 0
    for _ in range(4):
        sd, cp, nrm, _ = sq_body.signed(P2[sel])
        bad = sd < min_clear * 0.99
        if not bad.any():
            break
        P2[sel[bad]] = cp[bad] + nrm[bad] * min_clear
        fixed += int(bad.sum())
    return fixed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sock", required=True)
    ap.add_argument("--body", default="work/verify/body.npz")
    ap.add_argument("--side", required=True, choices=("plus", "minus"))
    ap.add_argument("--zc", type=float, default=0.055)
    ap.add_argument("--rings", type=int, default=9)
    ap.add_argument("--offset", type=float, default=0.0016)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    side = 1.0 if a.side == "plus" else -1.0
    b = hm.load_npz(a.body)
    env = sf.build(b["V"], b["T"], side, 0.030, 0.130)
    sq_body = hm.SurfaceQuery(b["V"], b["T"])
    d = np.load(a.sock)
    P2, T2, par, used, info = cut_and_cap(d["positions"].astype(float),
                                          d["triangles"].astype(int).reshape(-1, 3),
                                          a.zc, env, a.offset, nring=a.rings)
    fixed = repair_cap(P2, info["ring_start"], sq_body, 0.0009)
    print("TOE> cut %d tris at z %.4f; ring %d verts of %d boundary cycles %s; seam dev "
          "%+.1f..%+.1f mm; %d rings, pole z %.4f; +%d verts; cap repaired %d placements"
          % (info["cut_tris"], info["zc"], info["ring"], info["cycles"], info["others"],
             info["dev_min_mm"], info["dev_max_mm"], info["rings"], info["z_apex"],
             info["new_verts"], fixed))
    N = hm.vertex_normals(P2, T2)
    hm.save_npz(a.out, P2, T2, N=N)
    print("TOE> wrote %s  %d verts / %d tris (geometry only)" % (a.out, len(P2), len(T2)))


if __name__ == "__main__":
    main()
