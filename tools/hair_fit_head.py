# -*- coding: utf-8 -*-
"""Fit a finished hair bundle to the head that is actually shipped.

The hair set was fitted to the *stock* skull (docs/parts/25 §2.5).  Once the head
itself is replaced by a bigger / rounder head, the same hair is partly swallowed
(crown and forehead push through the cap) and its lower edge leaves the neck.
This tool re-does only that contact work on the delivered bundle:

  * inside / outside is decided by **ray parity**, not by the closest triangle's
    normal - that normal flips on strongly convex geometry (the crown) and calls a
    vertex 30 mm *outside* the head a 30 mm deep penetration;
  * vertices whose closest triangle sits on an **open boundary** (neck hole, eye
    sockets, mouth) are never pushed: the test is undefined there;
  * the missing clearance is splatted onto the head mesh, diffused over the head
    surface (`--diffuse`) and interpolated back, so the push spreads over a patch
    instead of creasing a single ribbon (the set is 19-46 separate sheets);
  * the push is applied along the **head normal** (`--push-mode head`); the radial
    alternative overshoots on long side locks (15.7 mm vs 11.0 mm at the same
    clearance);
  * push + re-project iterate until the clearance is `--stand`; normals are
    recomputed only where a vertex actually moved, blended back to the authored
    ones at the border;
  * with `--nape`, the lower edge of the piece (boundary vertices of the cap
    component inside a y/z/x band) is pulled to `--nape-stand` from whichever skin
    is nearer (skull or neck) with a gaussian follow-up over its neighbourhood.

Nothing else changes: vertex count, triangles, UVs, weights, bones, materials,
textures and the bundle's other objects are copied through untouched.

NOT idempotent with `--nape`: it re-picks the edge band from whatever it is given
and pulls again (2 vertices / 1.5 mm on an already-fitted bundle - small, but it
breaks byte-for-byte reproduction).  Always start from the unfitted source.

usage:
  python tools/hair_fit_head.py --bundle <hair.unity3d> --mesh <mesh name> \
      --head <head bundle> [--out <new.unity3d>] [--nape] [--stand 2.0] [--dry]
"""
import argparse
import os
import sys

import numpy as np
import UnityPy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "face"))

from mw.core import mesh as hm                                    # noqa: E402
from face.meshio import FaceMesh, CH_NRM, CH_POS       # noqa: E402

HEAD_OFF = np.array([0.0, 1.46595, -0.04586])          # cf_j_head, character space


# ---------------------------------------------------------------- helpers
def head_surface(bundle, name="cf_O_face"):
    fm = FaceMesh(bundle, name)
    q = hm.SurfaceQuery(fm.pos, fm.index)
    # triangles that own an open boundary edge (neck hole, eye sockets, mouth): the
    # inside/outside test is not meaningful there, so they are excluded from pushes
    e = np.vstack([fm.index[:, [0, 1]], fm.index[:, [1, 2]], fm.index[:, [2, 0]]])
    uniq, cnt = np.unique(np.sort(e, axis=1), axis=0, return_counts=True)
    open_edges = {tuple(x) for x in uniq[cnt == 1]}
    open_tri = np.zeros(len(fm.index), dtype=bool)
    for t_i, tri in enumerate(fm.index):
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            if (min(a, b), max(a, b)) in open_edges:
                open_tri[t_i] = True
                break
    return q, fm.pos, fm.index, open_tri


def body_surface(path, mesh_name):
    fm = FaceMesh(path, mesh_name)
    return hm.SurfaceQuery(fm.pos - HEAD_OFF, fm.index)


def boundary_verts(T):
    e = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    uniq, cnt = np.unique(np.sort(e, axis=1), axis=0, return_counts=True)
    return np.unique(uniq[cnt == 1])


def components(T, n):
    """Connected components of a triangle mesh (union-find)."""
    parent = np.arange(n)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in T:
        ra, rb, rc = find(a), find(b), find(c)
        parent[rb] = ra
        parent[find(rc)] = ra
    root = np.array([find(i) for i in range(n)])
    return root


def neighbours(T, n):
    """Vertex adjacency of a triangle mesh."""
    e = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    e = np.vstack([e, e[:, ::-1]])
    order = np.argsort(e[:, 0], kind="stable")
    e = e[order]
    idx = [[] for _ in range(n)]
    for a, b in e:
        idx[a].append(b)
    return idx


def laplacian(vec, idx, w=0.5, iters=1, fixed=None):
    out = vec.copy()
    for _ in range(iters):
        avg = np.empty_like(out)
        for i, nb in enumerate(idx):
            avg[i] = out[nb].mean(axis=0) if nb else out[i]
        out = (1.0 - w) * out + w * avg
        if fixed is not None:
            out[fixed] = vec[fixed]
    return out


def vertex_normals(V, T, weights=None):
    fn = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    if weights is not None:
        fn *= weights[:, None]
    vn = np.zeros_like(V)
    for k in range(3):
        np.add.at(vn, T[:, k], fn)
    ln = np.linalg.norm(vn, axis=1)
    ln[ln < 1e-12] = 1.0
    return vn / ln[:, None]


def spatial_smooth(P, val, sigma, radius):
    """Gaussian average of `val` sampled at points `P`, queried at `P`.

    Hair strands are separate little sheets; averaging the *requirement* over a
    neighbourhood of scalp positions (not over mesh edges) moves neighbouring
    strands by the same amount, so the layering between them survives.
    """
    from scipy.spatial import cKDTree
    tree = cKDTree(P)
    out = np.zeros(len(P))
    wsum = np.zeros(len(P))
    nb = tree.query_ball_point(P, radius)
    for i, js in enumerate(nb):
        js = np.asarray(js, dtype=np.int64)
        r = np.linalg.norm(P[js] - P[i], axis=1)
        w = np.exp(-0.5 * (r / sigma) ** 2)
        out[i] = float((val[js] * w).sum() / max(w.sum(), 1e-12))
        wsum[i] = 1.0
    return out


def stats(d, cap=0.05, solid=None):
    ok = np.ones(len(d), dtype=bool) if solid is None else solid
    pen = (d < -0.0005) & (np.abs(d) <= cap) & ok
    return dict(sunk=int(pen.sum()),
                worst=float(d[pen].min() * 1000) if pen.any() else 0.0,
                fake=int(((d < -0.0005) & (np.abs(d) <= cap) & ~ok).sum()),
                p1=float(np.percentile(d[ok], 1) * 1000) if ok.any() else 0.0,
                p5=float(np.percentile(d[ok], 5) * 1000) if ok.any() else 0.0,
                p50=float(np.percentile(d[ok], 50) * 1000) if ok.any() else 0.0,
                near=int(((np.abs(d) < 0.0015) & ok).sum()))


def line(tag, s):
    print("   %-9s sink %-4d worst %7.2f mm | fake %-3d | clearance p1 %7.2f p5 %8.2f p50 %8.2f | near %d"
          % (tag, s["sunk"], s["worst"], s["fake"], s["p1"], s["p5"], s["p50"], s["near"]))


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--head", required=True, help="head bundle with cf_O_face")
    ap.add_argument("--out", default=None)
    ap.add_argument("--stand", type=float, default=2.0, help="mm, clearance to the head")
    ap.add_argument("--band", type=float, default=60.0, help="mm, only work inside this band")
    ap.add_argument("--smooth", type=float, default=0.5, help="Laplacian weight")
    ap.add_argument("--smooth-iters", type=int, default=6)
    ap.add_argument("--sigma", type=float, default=22.0,
                    help="mm, spatial radius over which the push is averaged")
    ap.add_argument("--sigma-iters", type=int, default=4)
    ap.add_argument("--diffuse", type=int, default=30,
                    help="Laplacian iterations of the push field on the head surface")
    ap.add_argument("--push-mode", choices=("radial", "head"), default="head",
                    help="push direction: the head normal (default) or radial from the "
                         "skull centre (smoother in space but it overshoots on long locks)")
    ap.add_argument("--damp", type=float, default=1.0, help="step damping")
    ap.add_argument("--project-iters", type=int, default=4)
    ap.add_argument("--nape", action="store_true", help="hug the lower edge to the skin")
    ap.add_argument("--nape-y", type=float, default=60.0, help="mm, edge band top")
    ap.add_argument("--nape-z", type=float, default=30.0, help="mm, edge band front limit")
    ap.add_argument("--nape-x", type=float, default=220.0, help="mm, edge band half width")
    ap.add_argument("--nape-body", default="D:/game_copy/HC/abdata/chara/oo_base.unity3d")
    ap.add_argument("--nape-mesh", default="o_body")
    ap.add_argument("--nape-stand", type=float, default=3.0, help="mm to the neck skin")
    ap.add_argument("--nape-radius", type=float, default=14.0, help="mm gaussian radius")
    ap.add_argument("--nape-max", type=float, default=25.0, help="mm, biggest edge gap fixed")
    ap.add_argument("--nape-pull", type=float, default=1.0, help="0..1 fraction of the gap")
    ap.add_argument("--normal-blend", type=float, default=1.0,
                    help="mm of displacement above which normals are recomputed")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    qh, Vh, Th, open_tri = head_surface(a.head)
    fm = FaceMesh(a.bundle, a.mesh)
    V, T = fm.pos.copy(), fm.index.copy()
    d0, cp0, n0, ti0 = qh.signed_parity(V)
    solid = ~open_tri[ti0]
    print("IN > %s %s v=%d tri=%d" % (os.path.basename(a.bundle), a.mesh, len(V), len(T)))
    line("before", stats(d0))
    line("before*", stats(d0, solid=solid))
    # radial direction from the middle of the *skull*: robust where the head mesh is
    # open (neck hole, eye sockets) and smooth in space, unlike a per-vertex normal
    center = 0.5 * (Vh.min(0) + Vh.max(0))
    center[1] += 0.02
    def radial(P):
        r = P - center
        ln = np.linalg.norm(r, axis=1)
        ln[ln < 1e-9] = 1.0
        return r / ln[:, None]

    stand = a.stand / 1000.0
    band = a.band / 1000.0
    off = np.zeros_like(V)
    wmask = np.zeros(len(V), dtype=bool)
    inside_band = np.abs(d0) <= band
    idx = neighbours(T, len(V))

    # ---- 1./2. clearance deficit -> a smooth field on the *head* surface.
    # Hair pieces are dozens of separate strand ribbons; the push has to be a
    # function of where on the skull you are, not of which ribbon you are on,
    # so neighbouring ribbons keep their layering and cannot crack apart.
    off = np.zeros_like(V)
    Vt = V.copy()
    h_idx = neighbours(Th, len(Vh))
    for it in range(a.sigma_iters):
        d, cp, n, ti = qh.signed_parity(Vt)
        ok = ~open_tri[ti]
        need = np.where(ok & (np.abs(d) <= band) & (d < stand), stand - d, 0.0)
        if not need.any():
            print("PUSH> nothing left to push (it %d)" % it)
            break
        _, cp2, ti, bary = qh.closest(Vt)
        near = Th[ti]                                 # 3 head verts of the closest tri
        w = np.clip(bary, 0, None)
        w = w / np.clip(w.sum(axis=1)[:, None], 1e-9, None)
        field = np.zeros(len(Vh))
        for k in range(3):
            np.maximum.at(field, near[:, k], need * w[:, k])
        base = field.copy()
        for _ in range(a.diffuse):                    # smooth on the skull surface
            field = laplacian(field[:, None], h_idx, 0.6, 1)[:, 0]
        field = np.maximum(field, base)               # keep coverage after smoothing
        g = (field[near] * w).sum(axis=1)
        g = np.maximum(g, 0.0)
        if a.push_mode == "radial":
            dirv = radial(Vt)
            cos = np.abs(np.einsum("ij,ij->i", dirv, n))
            cos = np.clip(cos, 0.35, 1.0)
            g = g / cos
            step = (g * a.damp)[:, None] * dirv
        else:
            step = (g * a.damp)[:, None] * (n / np.clip(np.linalg.norm(n, axis=1)[:, None], 1e-9, None))
        off += step
        Vt = V + off
        print("PUSH> it %d: %d verts, max push %.2f mm"
              % (it, int((g > 1e-6).sum()), float(g.max() * 1000)))

    # ---- 3. never leave anything inside: project the residual out along the head normal
    for it in range(a.project_iters):
        Vt = V + off
        d, cp, n, ti = qh.signed_parity(Vt)
        resid = (~open_tri[ti]) & (np.abs(d) <= band) & (d < stand)
        if not resid.any():
            break
        off[resid] += n[resid] * (stand - d[resid])[:, None]
        print("REPROJECT> %d verts (it %d, worst residual %.2f mm)"
              % (int(resid.sum()), it, float((stand - d[resid]).max() * 1000)))

    # ---- 4. optional: pull the lower edge onto the skin (nape arc)
    nape_used = 0
    if a.nape:
        qb = body_surface(a.nape_body, a.nape_mesh)
        bnd = boundary_verts(T)
        root = components(T, len(V))
        # the cap is the component that sits on the skull; tails are their own shells
        near = np.abs(d0) <= 0.04
        best, best_n = None, -1
        for r in np.unique(root):
            k = int((near & (root == r)).sum())
            if k > best_n:
                best, best_n = r, k
        pick = bnd[(root[bnd] == best) & (V[bnd, 1] < a.nape_y / 1000.0) &
                   (V[bnd, 2] < a.nape_z / 1000.0) &
                   (np.abs(V[bnd, 0]) < a.nape_x / 1000.0)]
        if len(pick):
            Vp = V[pick] + off[pick]
            dh_, cph_, nh_, tih_ = qh.signed_parity(Vp)
            db_, cpb_, nb_, tib_ = qb.signed(Vp)
            # whichever skin is nearer decides: skull on the sides, neck at the nape
            use_body = db_ < dh_
            gapd = np.where(use_body, db_, dh_)
            nn = np.where(use_body[:, None], nb_, nh_)
            gap = gapd - a.nape_stand / 1000.0
            move = (gap * a.nape_pull)[:, None] * (-nn)
            move[gap <= 0] = 0.0            # only pull in, never shove the edge out
            big = np.linalg.norm(move, axis=1) > a.nape_max / 1000.0
            if big.any():                   # an edge that far out is not this hairline
                pick = pick[~big]
                gapd, nn = gapd[~big], nn[~big]
                gap = gapd - a.nape_stand / 1000.0
                move = (gap * a.nape_pull)[:, None] * (-nn)
                move[gap <= 0] = 0.0
            delta = np.zeros_like(V)
            delta[pick] = move
            keep = root == best              # the follow-up must stay on the cap
            dist = np.linalg.norm(V - V[pick][:, None, :], axis=2).min(0)
            rad = a.nape_radius / 1000.0
            w = np.exp(-0.5 * (np.nan_to_num(dist, posinf=9.0) / rad) ** 2)
            w[~keep] = 0.0
            num = delta * w[:, None]
            denom = w.copy()
            for _ in range(6):
                num = laplacian(num, idx, 0.6, 1)
                denom = laplacian(denom[:, None], idx, 0.6, 1)[:, 0]
            nape_off = num / np.clip(denom[:, None], 1e-9, None)
            nape_off[pick] = delta[pick]
            off = off + nape_off
            # measure, do not estimate: same query, one step later
            Vn = V + off
            dhn, _, _, tihn = qh.signed_parity(Vn[pick])
            dbn, _, _, _ = qb.signed(Vn[pick])
            okn = ~open_tri[tihn]
            gapn = np.where(okn, np.where(use_body, dbn, dhn), np.nan)
            print("NAPE> comp %d, %d edge verts in band | gap p50 %.2f -> %.2f mm "
                  "(p95 %.2f -> %.2f) | max pull %.1f mm"
                  % (best, len(pick), float(np.nanmedian(gapd) * 1000),
                     float(np.nanmedian(gapn) * 1000),
                     float(np.nanpercentile(gapd, 95) * 1000),
                     float(np.nanpercentile(gapn, 95) * 1000),
                     float(np.abs(move).max() * 1000)))
            nape_used = len(pick)
        else:
            print("NAPE> no edge verts matched")

    # ---- 5. normals where the surface actually moved
    disp = np.linalg.norm(off, axis=1)
    moved = disp > a.normal_blend / 1000.0
    if moved.any():
        nv = vertex_normals(V + off, T)
        bw = np.clip(disp / (a.normal_blend / 1000.0 * 4.0), 0.0, 1.0)[:, None]
        nrm_old = fm.nrm.copy()
        nrm_new = nrm_old * (1.0 - bw) + nv * bw
        ln = np.linalg.norm(nrm_new, axis=1)
        ln[ln < 1e-12] = 1.0
        nrm_new = nrm_new / ln[:, None]
    else:
        nrm_new = None
        nv = None

    # ---- 7. sheet continuity: how differently neighbouring vertices moved
    E = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    jump = np.linalg.norm(off[E[:, 0]] - off[E[:, 1]], axis=1)
    print("EDGE> offset jump p50 %.2f p95 %.2f max %.2f mm"
          % tuple(float(np.percentile(jump, q) * 1000) for q in (50, 95, 100)))

    V2 = V + off
    d2, cp2, n2, ti2 = qh.signed_parity(V2)
    line("after", stats(d2))
    line("after*", stats(d2, solid=~open_tri[ti2]))
    print("MOVE> %d verts moved (max %.2f mm, mean %.2f mm) | normals %s"
          % (int(moved.sum()), float(disp.max() * 1000),
             float(disp[moved].mean() * 1000) if moved.any() else 0.0,
             "recomputed" if nrm_new is not None else "untouched"))

    # ---- 6. invariants
    assert len(V2) == len(V)
    assert np.allclose(np.linalg.norm(V2 - V, axis=1)[disp == 0], 0.0)

    if a.dry:
        print("DRY> no bundle written")
        return
    assert a.out, "--out is required unless --dry"
    fm.set_positions(V2)
    if nrm_new is not None:
        fm.lay.write(fm.buf, CH_NRM, nrm_new)
        fm.vd["m_DataSize"] = bytes(fm.buf)
    # keep the baked bounds coherent with the moved vertices (the source packer
    # wrote a tight box; a stale one can frustum-cull the piece at screen edges)
    lo2, hi2 = V2.min(0), V2.max(0)
    aabb = fm.tree["m_LocalAABB"]
    for key, val in zip(("m_Center", "m_Extent"), (0.5 * (lo2 + hi2), 0.5 * (hi2 - lo2))):
        node = aabb[key]
        for i, k in enumerate("xyz"):
            node[k] = float(val[i])
    fm.save(a.out)
    print("SAVED> %s (%d B)" % (a.out, os.path.getsize(a.out)))
    from bundle import diff                              # noqa: E402
    diff(a.bundle, a.out)


if __name__ == "__main__":
    main()