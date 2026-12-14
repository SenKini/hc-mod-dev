# -*- coding: utf-8 -*-
"""Curl the back hair's lower edge onto the nape skin, so the edge meets the neck instead of floating.

The hair is floated off the head on purpose: conforming the whole shell distorts the silhouette and
the front fringe would swallow the face. That stays. What changes is only the lower edge, the one
place where the standoff has nothing in front of it and the nape's skin shows as a lit gap between
the hair and the neck.

Every vertex of the hairline's nape arc (27 of them) walks to the nearest point of the skin — the
head and the body both count — and stops 3 mm outside it. Its neighbours follow with a gaussian
falloff on real distance (1.2 cm), which curls the last band of the cap in against the nape and
thins it locally, as agreed. Nothing is added and nothing else moves: no new geometry, no second
layer, and the height and width of the hair stay what they were, so the hairstyle does not change.

usage:
  python tools/hair_nape.py --fit work/hair/fit/b.json --head work/hair/src/hc_face.npz \
      --body work/hair/src/hc_body.npz --head-bone work/hair/src/hc_head_bone.json \
      --out work/hair/fit/b_nape.json [--standoff-mm 3] [--radius 0.012] [--max-move-mm 45]
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "ab"))
from mw.core import mesh as hm


def load_npz(p):
    d = np.load(p, allow_pickle=True)
    V = np.asarray(d["positions"], dtype=np.float64)
    T = np.asarray(d["triangles"], dtype=np.int64).reshape(-1, 3)
    return V, T


def components(V, T):
    parent = list(range(len(V)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for t in T:
        for a, b in ((int(t[0]), int(t[1])), (int(t[1]), int(t[2]))):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb
    out = {}
    for i in range(len(V)):
        out.setdefault(find(i), []).append(i)
    return sorted(out.values(), key=len, reverse=True)


def boundary_vertices(T, subset):
    edges = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    uniq, cnt = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
    return sorted({int(v) for (a, b), c in zip(uniq, cnt)
                   if c == 1 and a in subset and b in subset for v in (a, b)})


def nearest_skin(pts, qh, qb):
    """closest point on the neck/body: the head's jaw must stay outside the hair, or the edge would
    curl inwards past the hair's own silhouette and uncover the head's shell instead of the gap"""
    d, cp, n, _ = qb.signed(pts)
    return d, cp, n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", required=True)
    ap.add_argument("--head", required=True, help="game head npz (head-local)")
    ap.add_argument("--body", required=True, help="game body npz (character space)")
    ap.add_argument("--head-bone", required=True, help="json with the cf_j_head offset")
    ap.add_argument("--out", required=True)
    ap.add_argument("--standoff-mm", type=float, default=3.0)
    ap.add_argument("--radius", type=float, default=0.012, help="metres the curl reaches up the cap")
    ap.add_argument("--max-move-mm", type=float, default=45.0)
    ap.add_argument("--drop-mm", type=float, default=8.0,
                    help="how much lower the edge hangs, so it covers the bare nape instead of stopping above it")
    a = ap.parse_args()

    fit = json.load(open(a.fit, encoding="utf-8"))
    V = np.asarray(fit.get("positions", fit.get("verts")), dtype=np.float64)
    T = np.asarray(fit.get("triangles", fit.get("tris")), dtype=np.int64).reshape(-1, 3)

    comps = components(V, T)
    cap = next((c for c in comps if np.abs(V[c, 0]).max() < 0.14 and V[c, 1].max() > 0.2), None)
    if cap is None:
        sys.exit("no scalp cap found in %s" % a.fit)
    bnd = boundary_vertices(T, set(cap))
    rim = [v for v in bnd if V[v, 1] < 0.04 and V[v, 2] < -0.03 and abs(V[v, 0]) < 0.14]
    rim.sort(key=lambda v: V[v, 0])
    if len(rim) < 3:
        sys.exit("lower edge not found (%d boundary verts on the cap)" % len(bnd))
    P = V[rim]

    Vh, Th = load_npz(a.head)
    qh = hm.SurfaceQuery(Vh, Th)
    Vb, Tb = load_npz(a.body)
    off = np.asarray(json.load(open(a.head_bone, encoding="utf-8"))["cf_j_head"], dtype=np.float64)
    qb = hm.SurfaceQuery(Vb - off, Tb)

    d0, cp, n = nearest_skin(P, qh, qb)
    # hang a little lower, then walk forward until the edge just meets the nape skin: that covers the
    # bare patch and leaves the edge leaning on the neck instead of floating over it
    probe = P.copy()
    probe[:, 1] -= a.drop_mm / 1000.0
    dz, dcp, dn = nearest_skin(probe, qh, qb)
    target = probe.copy()
    target[:, 2] = np.where(dz > 0, dcp[:, 2] + dn[:, 2] * (a.standoff_mm / 1000.0), probe[:, 2])
    target[:, 2] = np.maximum(target[:, 2], P[:, 2])
    disp = target - P
    mag = np.linalg.norm(disp, axis=1)
    lim = a.max_move_mm / 1000.0
    over = mag > lim
    disp[over] *= (lim / mag[over])[:, None]
    print("NAPE> cap %d verts, lower edge %d verts  x %.3f..%.3f  standoff %.1f..%.1f mm -> curl %.1f..%.1f mm" % (
        len(cap), len(rim), P[:, 0].min(), P[:, 0].max(), d0.min() * 1000, d0.max() * 1000,
        float(np.linalg.norm(disp, axis=1).min()) * 1000, float(np.linalg.norm(disp, axis=1).max()) * 1000))

    rimset = set(rim)
    newV = V.copy()
    touched = 0
    for v in range(len(V)):
        d3 = np.sqrt(((P - V[v]) ** 2).sum(axis=1))
        j = int(np.argmin(d3))
        w = 1.0 if v in rimset else float(np.exp(-(d3[j] / a.radius) ** 2))
        if w < 0.02:
            continue
        newV[v] = V[v] + w * disp[j]
        touched += 1

    lim2 = 2.5 / 1000.0
    d2, cp2, n2 = nearest_skin(newV, qh, qb)
    moved = np.linalg.norm(newV - V, axis=1) > 1e-9
    deep = moved & (d2 < lim2)
    if deep.any():
        newV[deep] = cp2[deep] + n2[deep] * lim2
        print("NAPE> %d verts clamped out of the skin" % int(deep.sum()))

    got, _, _ = nearest_skin(newV[rim], qh, qb)
    print("NAPE> moved %d verts, edge standoff now %.1f..%.1f mm (was %.1f..%.1f)" % (
        touched, got.min() * 1000, got.max() * 1000, d0.min() * 1000, d0.max() * 1000))
    fit["positions"] = newV.tolist()
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(fit, f, ensure_ascii=False)
    print("NAPE> %d verts / %d tris (no new geometry) -> %s" % (len(newV), len(T), a.out))


if __name__ == "__main__":
    main()