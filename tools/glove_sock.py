# -*- coding: utf-8 -*-
"""Build the hand-covering part of a glove as an offset shell of the *body* surface.

Why this exists
---------------
The source (MMD) glove is a two-layer shell whose two layers meet at the cuff, at the
finger crotches and around every finger tip.  It was authored for a slim hand with the
four fingers held together: between two neighbouring finger tubes there are **no faces
at all** (a slot, not a hole with a rim).  Fitting that shell to the HoneyCome hand -
whose fingers are ~1.4x thicker and fan apart - can only end in one of two ways:

  * the tubes are grown until they touch  -> the fingers fuse (webbing),
  * or they are left alone               -> a slot of bare skin shows (a "tear").

Moving vertices cannot create the surface that is missing.  So the hand part is
*generated* instead: take the body's own hand skin, push it out along its normals and
you get a sleeve that (a) is closed, (b) has real grooves between the fingers, because
the body has them, and (c) can never show skin through a slot.

The offset is adaptive: it is capped by a fraction of the distance to the nearest
*facing* surface, so the two walls of a finger crotch never grow into each other.

Texture / material are transferred from the donor glove by nearest-point projection,
and the skinning weights are inherited from the body vertices, so the result is
ready for `hc_write_mesh` without a separate weighting pass.
"""

import argparse
import sys
from collections import deque

import numpy as np
from scipy.spatial import cKDTree

try:
    from mw.core import mesh as hm
except ImportError:
    from mw.core import mesh as hm


def smooth_scalar(a, E, n, lam=0.5, passes=3):
    for _ in range(passes):
        s = np.zeros(n)
        c = np.zeros(n)
        np.add.at(s, E[:, 0], a[E[:, 1]])
        np.add.at(s, E[:, 1], a[E[:, 0]])
        np.add.at(c, E[:, 0], 1)
        np.add.at(c, E[:, 1], 1)
        avg = s / np.maximum(c, 1)
        a = (1.0 - lam) * a + lam * avg
    return a


def smooth_normals(N, E, passes=2, lam=0.5):
    for _ in range(passes):
        s = np.zeros_like(N)
        c = np.zeros(len(N))
        np.add.at(s, E[:, 0], N[E[:, 1]])
        np.add.at(s, E[:, 1], N[E[:, 0]])
        np.add.at(c, E[:, 0], 1)
        np.add.at(c, E[:, 1], 1)
        avg = s / np.maximum(c, 1)[:, None]
        N = (1.0 - lam) * N + lam * avg
        ln = np.linalg.norm(N, axis=1)
        ln[ln < 1e-12] = 1.0
        N /= ln[:, None]
    return N


def boundary_vertices(T, nvert):
    """Vertices that sit on an open rim."""
    cnt = {}
    for tri in T:
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            k = (a, b) if a < b else (b, a)
            cnt[k] = cnt.get(k, 0) + 1
    out = set()
    for (a, b), c in cnt.items():
        if c == 1:
            out.add(a)
            out.add(b)
    return np.fromiter(out, dtype=np.int64, count=len(out))


def graph_edges(T, nvert):
    E = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    E = np.sort(E, axis=1)
    return np.unique(E, axis=0)


def weld_groups(P, tol=1e-5):
    """Union-find over coincident vertices; returns a compact group id per vertex.

    The body mesh is split at every UV / hard-edge seam: two vertices sit at exactly the
    same position but are not topologically connected.  Extruding them independently is
    what tears the sleeve open along the palm edge - the two copies get different
    smoothed normals, so they walk apart by 1-2 mm and the skin shows through the gap.
    Grouping them first lets us give the whole group one normal and one offset, so the
    seam stays closed while each copy keeps its own UV.
    """
    n = len(P)
    parent = np.arange(n)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    tree = cKDTree(P)
    for a, b in tree.query_pairs(tol, output_type="ndarray"):
        ra, rb = find(int(a)), find(int(b))
        if ra != rb:
            parent[rb] = ra
    lab = np.fromiter((find(i) for i in range(n)), dtype=np.int64, count=n)
    _, inv = np.unique(lab, return_inverse=True)
    return inv


def area_weighted_normals(V, T, lab, ng):
    """Vertex normals accumulated per *group*, so a split vertex gets one direction."""
    cr = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    area = 0.5 * np.linalg.norm(cr, axis=1)
    w = cr * area[:, None]           # cr already carries 2*area, so this is area^2 weighted
    acc = np.zeros((ng, 3))
    gl = lab[T]
    for c in range(3):
        np.add.at(acc, gl[:, c], w)
    ln = np.linalg.norm(acc, axis=1)
    ln[ln < 1e-12] = 1.0
    return acc / ln[:, None]


def group_smooth(a, E, lab, ng, lam=0.5, passes=3):
    """Smooth a per-vertex scalar on the *group* graph, then broadcast back.

    Smoothing on the vertex graph cannot work here: the two copies of a seam vertex have
    disjoint neighbourhoods, so any averaging pulls them apart again.
    """
    gu, gv = lab[E[:, 0]], lab[E[:, 1]]
    m = gu != gv
    GE = np.stack([gu[m], gv[m]], axis=1)
    ga = np.zeros(ng)
    gc = np.zeros(ng)
    np.add.at(ga, lab, a)
    np.add.at(gc, lab, 1)
    ga /= np.maximum(gc, 1)
    for _ in range(passes):
        s = np.zeros(ng)
        c = np.zeros(ng)
        np.add.at(s, GE[:, 0], ga[GE[:, 1]])
        np.add.at(s, GE[:, 1], ga[GE[:, 0]])
        np.add.at(c, GE[:, 0], 1)
        np.add.at(c, GE[:, 1], 1)
        avg = s / np.maximum(c, 1)
        ga = (1.0 - lam) * ga + lam * avg
    return ga[lab]


def group_smooth_vec(N, E, lab, ng, lam=0.5, passes=2, normalize=True):
    """Smooth a per-vertex *vector* on the group graph.

    ``normalize`` is on for directions (normals) and must be **off** for displacement
    vectors - renormalising a displacement to unit length turns a 2 mm push into 1000 mm.
    """

    gu, gv = lab[E[:, 0]], lab[E[:, 1]]
    m = gu != gv
    GE = np.stack([gu[m], gv[m]], axis=1)
    ga = np.zeros((ng, 3))
    gc = np.zeros(ng)
    np.add.at(ga, lab, N)
    np.add.at(gc, lab, 1)
    ga /= np.maximum(gc, 1)[:, None]
    for _ in range(passes):
        s = np.zeros((ng, 3))
        c = np.zeros(ng)
        np.add.at(s, GE[:, 0], ga[GE[:, 1]])
        np.add.at(s, GE[:, 1], ga[GE[:, 0]])
        np.add.at(c, GE[:, 0], 1)
        np.add.at(c, GE[:, 1], 1)
        avg = s / np.maximum(c, 1)[:, None]
        ga = (1.0 - lam) * ga + lam * avg
        if normalize:
            ln = np.linalg.norm(ga, axis=1)
            ln[ln < 1e-12] = 1.0
            ga /= ln[:, None]
    return ga[lab]


def hop_distance(T, nvert, sources):
    E = graph_edges(T, nvert)
    adj = [[] for _ in range(nvert)]
    for a, b in E:
        adj[a].append(b)
        adj[b].append(a)
    dist = np.full(nvert, -1, dtype=np.int64)
    q = deque()
    for s in sources:
        dist[s] = 0
        q.append(int(s))
    while q:
        cur = q.popleft()
        for nb in adj[cur]:
            if dist[nb] < 0:
                dist[nb] = dist[cur] + 1
                q.append(nb)
    return dist.astype(np.float64)


def submesh(V, T, tri_mask):
    """Extract the triangles, remap to compact vertices."""
    T2 = T[tri_mask]
    used = np.unique(T2)
    remap = -np.ones(len(V), dtype=np.int64)
    remap[used] = np.arange(len(used))
    return V[used], remap[T2], used


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--body", required=True)
    ap.add_argument("--donor", required=True,
                    help="placed glove npz in game space; UV/material are taken from it")
    ap.add_argument("--out", required=True)
    ap.add_argument("--x0", type=float, default=0.505,
                    help="cut plane distance from the body centre line (m)")
    ap.add_argument("--offset", type=float, default=0.0026,
                    help="nominal thickness of the sleeve (m)")
    ap.add_argument("--min-offset", type=float, default=0.0007)
    ap.add_argument("--facing-cap", type=float, default=0.45,
                    help="cap the offset to this fraction of the gap to a facing surface")
    ap.add_argument("--taper", type=float, default=0.012,
                    help="fade the offset to min at the cut rim over this distance (m)")
    ap.add_argument("--donor-x0", type=float, default=0.552,
                    help="only donor faces past this |x| are used for UV projection")
    ap.add_argument("--smooth", type=int, default=4)
    ap.add_argument("--sides", default="both", choices=["both", "R", "L"],
                    help="which hands to build. The source pair is NOT symmetric: the right "
                         "hand wears a full glove, the left one only a flared cuff, so the "
                         "sleeve is normally built for the right hand only")
    ap.add_argument("--miter", type=float, default=0.0,
                    help="miter the offset at convex creases: 1/cos(theta) capped at this value "
                         "(0 = off). Measured: it does *not* remove the bare-skin hairline at "
                         "the thumb/palm crevice (that comes from the two walls of the "
                         "crevice nearly meeting) and slightly raises poke-through, so it "
                         "stays off")
    a = ap.parse_args()

    b = hm.load_npz(a.body)
    BV, BT, BW, BI = b["V"], b["T"], b["W"], b["I"]

    dsrc = np.load(a.donor, allow_pickle=True)
    DV = dsrc["positions"].astype(np.float64)
    DT = dsrc["triangles"].reshape(-1, 3)
    DUV = dsrc["uv0"].astype(np.float64)
    dtm = dsrc["tri_mat"].astype(np.int64) if "tri_mat" in dsrc.files else np.zeros(len(DT), np.int64)
    dmats = dsrc["mats"] if "mats" in dsrc.files else np.array(["glove"], dtype=object)

    bN = hm.vertex_normals(BV, BT)
    tree_all = cKDTree(BV)

    # the donor's cuff (ribbon, flared bell) must not be projected onto the sleeve
    sel = np.abs(DV[DT].mean(axis=1)[:, 0]) > a.donor_x0
    DTs = DT[sel]
    sq_donor = hm.SurfaceQuery(DV, DTs)
    print("SOCK> donor triangles used for projection: %d / %d (|x| > %.3f)"
          % (len(DTs), len(DT), a.donor_x0))

    allV, allT, allUV, allTM, allW, allI = [], [], [], [], [], []
    base = 0
    sides = [(1,), (-1,)]
    sides = (1,-1) if a.sides == "both" else ((1,) if a.sides == "R" else (-1,))
    for side in sides:
        tri_mask = (side * BV[BT][:, :, 0]).min(axis=1) > a.x0
        if not tri_mask.any():
            sys.exit("no triangles past x0=%.3f on side %+d" % (a.x0, side))
        SV, ST, sidx = submesh(BV, BT, tri_mask)
        nv = len(SV)
        lab = weld_groups(SV)
        ng = int(lab.max()) + 1
        nsplit = nv - ng
        SN = area_weighted_normals(SV, ST, lab, ng)[lab]
        E = graph_edges(ST, nv)
        SN = group_smooth_vec(SN, E, lab, ng, passes=2)
        print("SOCK> side %+d  %d verts / %d tris  |  %d split seams welded into %d groups"
              % (side, nv, len(ST), nsplit, ng))

        # --- adaptive offset ------------------------------------------------
        off = np.full(nv, a.offset)
        # facing surfaces: neighbours whose normal points back at us (finger crotch walls)
        k = min(48, len(BV))
        dd, ii = tree_all.query(SV, k=k, workers=-1)
        dots = np.einsum("ijk,ik->ij", bN[ii], SN)
        facing = dots < -0.2
        gap = np.where(facing, dd, np.inf).min(axis=1)
        cap = a.facing_cap * gap
        off = np.minimum(off, np.where(np.isfinite(gap), cap, np.inf))
        off = np.clip(off, a.min_offset, a.offset)

        # --- fade to min at the cut rim (it hides under the cuff) -----------
        src = boundary_vertices(ST, nv)
        hops = hop_distance(ST, nv, src)
        elen = np.linalg.norm(SV[E[:, 0]] - SV[E[:, 1]], axis=1).mean()
        dmet = hops * max(elen, 1e-5)
        t = np.clip(dmet / max(a.taper, 1e-6), 0.0, 1.0)
        t = t * t * (3.0 - 2.0 * t)
        off = a.min_offset + (off - a.min_offset) * t
        off = group_smooth(off, E, lab, ng, lam=0.5, passes=a.smooth)

        # --- miter at convex creases ---------------------------------------
        # The offset follows the *averaged* normal, so on a hard edge (the thin rim of a
        # palm, the flat side of a finger) the shell slides inward by 1-cos(theta) and the
        # skin's sharper silhouette pokes out by a pixel.  Scaling the displacement by
        # 1/cos(theta) keeps every adjacent face at the full offset.  Concave creases (the
        # finger crotch) are left alone - there the walls must not grow into each other.
        if a.miter > 1.0:
            fn = hm.face_normals(SV, ST)
            pts = np.concatenate([ST[:, 0], ST[:, 1], ST[:, 2]])
            fns = np.tile(fn, (3, 1))
            cosv = np.einsum("ij,ij->i", fns, SN[pts])
            cos_min = np.ones(nv)
            np.minimum.at(cos_min, pts, cosv)
            side_, _ = np.unique(pts, return_counts=True)
            conv = np.zeros(nv)
            cen_f = np.repeat(SV[ST].mean(axis=1), 3, axis=0)
            np.add.at(conv, pts, np.einsum("ij,ij->i", fns, cen_f - SV[pts]))
            convex = conv < 0          # adjacent face centroids sit behind the tangent plane
            scale = np.where(convex & (cos_min < 0.999), 1.0 / np.clip(cos_min, 1.0 / a.miter, 1.0), 1.0)
            scale = group_smooth(scale, E, lab, ng, lam=0.5, passes=2)
            off = off * scale
            print("SOCK> side %+d miter: %d verts scaled, max %.2f, mean off %.2f mm"
                  % (side, int((scale > 1.01).sum()), scale.max(), 1000 * off.mean()))

        P = SV + SN * off[:, None]

        # --- texture + material from the donor ------------------------------
        _, _, ti, bary = sq_donor.closest(P)
        UV = np.einsum("ij,ijk->ik", bary, DUV[DTs[ti]])
        # material is per triangle: vote from the nearest donor triangle at the centroid
        cen = P[ST].mean(axis=1)
        _, _, tci, _ = sq_donor.closest(cen)
        TM = dtm[tci]

        allV.append(P)
        allT.append(ST + base)
        allUV.append(UV)
        allTM.append(TM)
        allW.append(BW[sidx])
        allI.append(BI[sidx])
        base += nv
        print("SOCK> side %+d  %d verts / %d tris  offset mean %.2f mm (min %.2f max %.2f)  cut rim %d"
              % (side, nv, len(ST), off.mean() * 1000, off.min() * 1000, off.max() * 1000, len(src)))

    V = np.vstack(allV)
    T = np.vstack(allT)
    UV = np.vstack(allUV)
    TM = np.concatenate(allTM)
    W = np.vstack(allW)
    I = np.vstack(allI)

    hm.save_npz(a.out, V, T, UV=UV, W=W, I=I, name="glove_sock", tri_mat=TM, mats=dmats)
    print("SOCK> wrote %s  %d verts / %d tris" % (a.out, len(V), len(T)))


if __name__ == "__main__":
    main()
