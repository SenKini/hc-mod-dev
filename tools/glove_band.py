# -*- coding: utf-8 -*-
"""Lift a stiff wrist band / cuff off the body without inflating it.

The source pair is asymmetric: the left hand wears only a flared cuff (161 v, comps 3+4)
that wraps the wrist and throws a pointed flap over the back of the hand.  A radial scale
about the forearm axis is the wrong tool for it - the flap lies over the *hand*, which is
much wider than the forearm, so scaling until the flap clears balloons the band 19 mm off
the wrist.

What is actually wrong is a local 6 mm bite into the knuckles.  So: leave the shape alone
and push the penetrating vertices out along the **body normal**, smoothing the
displacement over the band so the relief survives (a distance-field push, not a
shrinkwrap - vertices that already clear are not touched at all).

usage:
  python tools/glove_band.py --part work/glove/leftcuff_src.npz --body work/verify/body.npz \
      --out work/glove/cuffL.npz --clear 0.0015
"""

import argparse
import sys

import numpy as np
from scipy.spatial import cKDTree

try:
    from mw.core import mesh as hm
except ImportError:
    from mw.core import mesh as hm


def edges_of(T, nv):
    E = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    return np.unique(np.sort(E, axis=1), axis=0)


def boundary_vertices(T, nv):
    cnt = {}
    for tri in T:
        for u, v in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            k = (u, v) if u < v else (v, u)
            cnt[k] = cnt.get(k, 0) + 1
    out = set()
    for (u, v), c in cnt.items():
        if c == 1:
            out.add(u)
            out.add(v)
    return np.fromiter(out, dtype=np.int64, count=len(out))


def hop_distance(T, nv, sources):
    from collections import deque
    E = edges_of(T, nv)
    adj = [[] for _ in range(nv)]
    for u, v in E:
        adj[u].append(v)
        adj[v].append(u)
    dist = np.full(nv, -1, np.int64)
    q = deque()
    for s in sources:
        dist[s] = 0
        q.append(int(s))
    while q:
        c = q.popleft()
        for nb in adj[c]:
            if dist[nb] < 0:
                dist[nb] = dist[c] + 1
                q.append(nb)
    return dist.astype(np.float64)


try:
    from .glove_sock import weld_groups, group_smooth, group_smooth_vec
except ImportError:
    from glove_sock import weld_groups, group_smooth, group_smooth_vec


def collapse_groups(P, lab, ng):
    """Put every split-vertex group back on one point.

    The body is split at the palm-edge / finger-crotch seams.  Each copy gets its own
    nearest-surface normal and its own rim distance, so pushing them independently walks
    the two copies apart again (0.18 mm after a band pass) and the skin shows through the
    hairline.  Collapsing the group keeps the sleeve closed; the copies still carry their
    own UV, so the texture seam stays where it belongs.
    """
    acc = np.zeros((ng, 3))
    cnt = np.zeros(ng)
    np.add.at(acc, lab, P)
    np.add.at(cnt, lab, 1)
    return acc[lab] / cnt[lab][:, None]


def smooth_vec(D, E, lam=0.35, passes=2):
    for _ in range(passes):
        s = np.zeros_like(D)
        c = np.zeros(len(D))
        np.add.at(s, E[:, 0], D[E[:, 1]])
        np.add.at(s, E[:, 1], D[E[:, 0]])
        np.add.at(c, E[:, 0], 1)
        np.add.at(c, E[:, 1], 1)
        s /= np.maximum(c, 1)[:, None]
        D = (1.0 - lam) * D + lam * s
    return D


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", required=True, help="placed band npz (game space)")
    ap.add_argument("--body", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--clear", type=float, default=0.0015, help="wanted clearance (m)")
    ap.add_argument("--iters", type=int, default=24)
    ap.add_argument("--damp", type=float, default=0.8)
    ap.add_argument("--smooth", type=float, default=0.35)
    ap.add_argument("--rim-clear", type=float, default=0.0002,
                    help="clearance the ramp ends at, on the rim itself (m)")
    ap.add_argument("--seal", action="store_true",
                    help="inside the ramp zone also pull the surface *in* towards rim-clear, so the "
                         "open edge really sits on the skin instead of hovering 0.5 mm above it")
    ap.add_argument("--ramp", type=float, default=0.0,
                    help="ramp the wanted clearance to zero over this distance from an open rim "
                         "(m). The rim then stays *on* the skin, which is what seals the sleeve's "
                         "opening: an off-the-skin rim shows a ring of arm skin when seen at a "
                         "grazing angle")
    a = ap.parse_args()

    d = np.load(a.part, allow_pickle=True)
    V = d["positions"].astype(np.float64)
    T = d["triangles"].reshape(-1, 3).astype(np.int64)
    UV = d["uv0"].astype(np.float64)
    TM = d["tri_mat"].astype(np.int64) if "tri_mat" in d.files else np.zeros(len(T), np.int64)
    mats = d["mats"] if "mats" in d.files else np.array(["glove"], dtype=object)

    b = hm.load_npz(a.body)
    BV, BT = b["V"], b["T"]
    sq = hm.SurfaceQuery(BV, BT)
    E = edges_of(T, len(V))

    lab = weld_groups(V)
    ng = int(lab.max()) + 1
    if ng < len(V):
        print("BAND> %d split seams in the part (%d verts) - kept closed"
              % (len(V) - ng, len(V)))

    target = np.full(len(V), a.clear)
    if a.ramp > 0:
        bv = boundary_vertices(T, len(V))
        hop = hop_distance(T, len(V), bv)
        elen = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1).mean()
        t = np.clip(hop * max(elen, 1e-5) / a.ramp, 0.0, 1.0)
        w = t * t * (3.0 - 2.0 * t)
        target = a.rim_clear + (a.clear - a.rim_clear) * w
        target = group_smooth(target, E, lab, ng, lam=0.0, passes=0)
        print("BAND> rim %d verts, clearance ramps over %.1f mm" % (len(bv), 1000 * a.ramp))

    sealzone = np.ones(len(V), bool) if a.ramp <= 0 else (w < 0.999)

    sd = sq.signed(V)[0]
    print("BAND> start  min %+.2f mm  median %+.2f mm  verts below clear %d / %d"
          % (1000 * sd.min(), 1000 * np.median(sd), int((sd < a.clear).sum()), len(V)))

    P = V.copy()
    for it in range(a.iters):
        sd, _, n, _ = sq.signed(P)
        need = target - sd
        if a.seal:
            need = np.where(sealzone, need, np.clip(need, 0.0, None))
        else:
            need = np.clip(need, 0.0, None)
        if np.abs(need).max() < 1e-5:
            break
        D = n * need[:, None]
        # smooth on the *group* graph: the two copies of a seam vertex have disjoint
        # neighbourhoods, so smoothing on the vertex graph pulls them apart again and the
        # closing collapse then has to drag them back (2.19 mm on the refined cuff)
        D = group_smooth_vec(D, E, lab, ng, lam=a.smooth, passes=2, normalize=False)
        P = P + a.damp * D
    sd = sq.signed(P)[0]
    print("BAND> after %2d iters  min %+.2f mm  median %+.2f mm  below clear %d  max move %.2f mm"
          % (it + 1, 1000 * sd.min(), 1000 * np.median(sd), int((sd < a.clear * 0.8).sum()),
             1000 * np.linalg.norm(P - V, axis=1).max()))

    if ng < len(V):
        before = np.abs(P - collapse_groups(P, lab, ng)).max()
        P = collapse_groups(P, lab, ng)
        print("BAND> seam collapse moved up to %.3f mm" % (1000 * before))

    tree = cKDTree(BV)
    _, nn = tree.query(P)
    hm.save_npz(a.out, P, T, UV=UV, W=b["W"][nn], I=b["I"][nn], name="glove_band",
                tri_mat=TM, mats=mats)
    print("BAND> wrote %s  %d verts / %d tris" % (a.out, len(P), len(T)))


if __name__ == "__main__":
    main()
