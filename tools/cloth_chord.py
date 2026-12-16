# -*- coding: utf-8 -*-
"""Fix chord sink: the garment surface cuts inside the body between vertices.

The vertex-based sink test only looks at vertices, so a garment whose vertices sit
`clearance` outside the body can still show skin through it: a large flat triangle
chording across a concave body region (lumbar curve, waist) dips below the body's own
polygon surface.  The pixel test (`fidelity_ops.poke_through`) sees it, the vertex test
does not.

This tool samples each triangle's interior, finds the ones that cut in, and pushes the
affected vertices out along the body normal by the deficit, smoothing the displacement
over the mesh so the patch stays a smooth bulge instead of a spike.

    python tools/cloth_chord.py --fit work/fit/top_final.npz --body work/geom/body.npz \
        --out work/fit/top_chord.npz --margin 0.002 --rounds 3
"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm  # noqa: E402


def bary_grid(n):
    """Barycentric samples with all coordinates >= 1/(2n) (interior points only)."""
    u = (np.arange(n) + 0.5) / n
    pts = []
    for i in range(n):
        for j in range(n - i):
            pts.append([1.0 - u[i] - u[j], u[i], u[j]])
    return np.array(pts)


def tri_edges(idx, T):
    """Vertex ids of the 3 edges of each triangle, and the neighbour lookup."""
    e = np.stack([T[idx][:, [0, 1]], T[idx][:, [1, 2]], T[idx][:, [2, 0]]], 1)
    return e


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", required=True, help="input npz (positions/triangles)")
    ap.add_argument("--body", required=True, help="body npz")
    ap.add_argument("--out", required=True, help="output npz")
    ap.add_argument("--margin", type=float, default=0.002,
                    help="required interior clearance (m); interiors below this are pushed out")
    ap.add_argument("--samples", type=int, default=5, help="barycentric grid per triangle")
    ap.add_argument("--smooth", type=int, default=3, help="Laplacian passes on the displacement")
    ap.add_argument("--rounds", type=int, default=3, help="repeat until no interior sinks")
    ap.add_argument("--weld", type=float, default=1e-5,
                    help="coincident vertices (m) share one displacement so UV/material seams stay closed")
    ap.add_argument("--only", default="", help="comma separated materials to touch (default all)")
    a = ap.parse_args()

    body = hm.load_npz(a.body)
    sq = hm.SurfaceQuery(body["V"], body["T"])
    d = np.load(a.fit, allow_pickle=True)
    V = np.array(d["positions"], dtype=np.float64)
    T = d["triangles"].reshape(-1, 3)
    tm = d["tri_mat"]
    mats = [str(x) for x in d["mats"]]
    only = [x for x in a.only.split(",") if x]
    keep_mat = np.ones(len(mats), bool)
    if only:
        keep_mat = np.array([m in only for m in mats])
    sel = np.flatnonzero(keep_mat[tm])
    if len(sel) == 0:
        raise SystemExit("no triangles selected")

    B = bary_grid(a.samples)
    nb = [[] for _ in range(len(V))]
    for t in T:
        for k in range(3):
            nb[t[k]].extend([t[(k + 1) % 3], t[(k + 2) % 3]])
    nb = [np.array(sorted(set(x)), dtype=np.int64) if x else np.array([], np.int64) for x in nb]

    # weld groups: vertices at the same position (UV / material seams) must move together
    from collections import defaultdict
    cell = max(a.weld, 1e-7)
    grid = defaultdict(list)
    for i, p in enumerate(V):
        grid[tuple(np.round(p / cell).astype(np.int64))].append(i)
    groups = [np.array(g, dtype=np.int64) for g in grid.values() if len(g) > 1]
    print("CHORD weld groups: %d (of %d verts)" % (len(groups), sum(len(g) for g in groups)))

    def interiors(P):
        pts = np.einsum("kj,tjd->tkd", B, P[T[sel]])
        sd, cp, nrm, _ = sq.signed(pts.reshape(-1, 3))
        return sd.reshape(len(sel), -1), cp.reshape(len(sel), -1, 3), nrm.reshape(len(sel), -1, 3)

    total_moved = 0
    for rd in range(a.rounds):
        sd, cp, nrm = interiors(V)
        worst = sd.min(1)
        bad = np.flatnonzero(worst < a.margin)
        if len(bad) == 0:
            print("CHORD round %d: no interior below margin (min %+.2f mm)"
                  % (rd, worst.min() * 1000))
            break
        # per-vertex deficit: the worst triangle that uses the vertex; the push direction is
        # the body normal at the vertex's own closest point (not the chord's sample point).
        vsd, vcp, vnrm, _ = sq.signed(V)
        def_res = np.zeros(len(V))
        for k in range(len(bad)):
            ti = sel[bad[k]]
            need = a.margin - sd[bad[k]].min()
            for vid in T[ti]:
                if need > def_res[vid]:
                    def_res[vid] = need
        D = def_res[:, None] * vnrm
        # smooth the field over the mesh, keeping untouched vertices pinned at zero
        pinned = def_res == 0
        for _ in range(a.smooth):
            Dn = D.copy()
            for vid in np.flatnonzero(~pinned):
                if len(nb[vid]):
                    Dn[vid] = 0.5 * D[vid] + 0.5 * D[nb[vid]].mean(0)
            D = Dn
        D[pinned] = 0.0
        for g in groups:
            D[g] = D[g].mean(axis=0)
        mag = np.linalg.norm(D, axis=1)
        V = V + D
        total_moved += int((mag > 1e-6).sum())
        print("CHORD round %d: %d tris cut in, worst %+.2f mm, moved %d verts (max push %.2f mm)"
              % (rd, len(bad), worst.min() * 1000, int((mag > 1e-6).sum()), mag.max() * 1000))

    sd, cp, nrm = interiors(V)
    print("CHORD final: interior min %+.2f mm, tris below margin %d / %d"
          % (sd.min() * 1000, int((sd.min(1) < a.margin).sum()), len(sel)))

    out = {}
    for k in d.files:
        out[k] = d[k]
    out["positions"] = V
    np.savez(a.out, **out)
    print("CHORD> wrote %s" % a.out)


if __name__ == "__main__":
    main()
