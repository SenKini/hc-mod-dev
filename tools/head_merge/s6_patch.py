# -*- coding: utf-8 -*-
# [archived] library used by s25_fix.py / s27_verify.py: closest-point-on-mesh queries
#            (voronoi/nearest triangle + barycentric projection) for the stock cap.
# inputs : skull/s1_src.npz, skull/s5_loops.{json,npz}, out/scratch/fitbase/stock_skin.npz
# output : skull/s6_patch.{npz,json}   (only when run as __main__)
# NOTE   : imported at s25/s27 import time -> keep it next to those scripts.
"""s6: stock back patch = the part of the stock head surface NOT covered by the source sheet.

Coverage test per stock vertex:
    d  = distance to the source outer sheet (component 0)
    dr = distance from that nearest sheet point to the source rear rim loop (loop 5, 46 v)
    covered  <=>  d < 10 mm and dr > 4 mm
Patch = stock vertices not covered; patch triangles = triangles whose 3 vertices are in the patch;
then the patch boundary ring is extracted and compared with the source rim.
"""
import json
import os

import numpy as np
from scipy.spatial import cKDTree

ROOT = r"C:/Users/SenKini/文件/pi_workspace/game-mod-dev"
SK = os.path.join(ROOT, "out/scratch/kks_head/skull")


def closest_on_tri(p, A, B, C):
    ab = B - A; ac = C - A; ap = p - A
    d1 = (ab * ap).sum(1); d2 = (ac * ap).sum(1)
    bp = p - B; d3 = (ab * bp).sum(1); d4 = (ac * bp).sum(1)
    cp = p - C; d5 = (ab * cp).sum(1); d6 = (ac * cp).sum(1)
    vc = d1 * d4 - d3 * d2; vb = d5 * d2 - d1 * d6; va = d3 * d6 - d5 * d4
    out = np.empty_like(p); done = np.zeros(len(p), bool)
    m = (d1 <= 0) & (d2 <= 0); out[m] = A[m]; done |= m
    m = (~done) & (d3 >= 0) & (d4 <= d3); out[m] = B[m]; done |= m
    m = (~done) & (d6 >= 0) & (d5 <= d6); out[m] = C[m]; done |= m
    m = (~done) & (vc <= 0) & (d1 >= 0) & (d3 <= 0)
    if m.any():
        v = d1[m] / np.maximum(d1[m] - d3[m], 1e-20); out[m] = A[m] + v[:, None] * ab[m]; done |= m
    m = (~done) & (vb <= 0) & (d2 >= 0) & (d6 <= 0)
    if m.any():
        v = d2[m] / np.maximum(d2[m] - d6[m], 1e-20); out[m] = A[m] + v[:, None] * ac[m]; done |= m
    m = (~done) & (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0)
    if m.any():
        v = (d4[m] - d3[m]) / np.maximum((d4[m] - d3[m]) + (d5[m] - d6[m]), 1e-20)
        out[m] = B[m] + v[:, None] * (C[m] - B[m]); done |= m
    m = ~done
    if m.any():
        den = np.maximum(va[m] + vb[m] + vc[m], 1e-20)
        v = vb[m] / den; w = vc[m] / den
        out[m] = A[m] + v[:, None] * ab[m] + w[:, None] * ac[m]
    return out


def nearest_on_mesh(P, W, T, k=12, tree=None, vtri=None):
    """nearest point on a welded triangle mesh for query points P."""
    if tree is None:
        tree = cKDTree(W)
    if vtri is None:
        vtri = [[] for _ in range(len(W))]
        for ti, tri in enumerate(T):
            for v in tri:
                vtri[v].append(ti)
    _, nb = tree.query(P, k=k)
    out = np.zeros_like(P)
    dmin = np.full(len(P), 1e18)
    tbest = np.zeros(len(P), np.int64)
    for i in range(len(P)):
        cand = set()
        for v in nb[i]:
            cand.update(vtri[v])
        if not cand:                      # nearest sheet verts only own dropped triangles
            j0 = int(nb[i][0])
            out[i] = W[j0]
            dmin[i] = np.linalg.norm(W[j0] - P[i])
            tbest[i] = -1
            continue
        cand = np.fromiter(cand, np.int32)
        pp = np.repeat(P[i][None], len(cand), 0)
        cp = closest_on_tri(pp, W[T[cand, 0]], W[T[cand, 1]], W[T[cand, 2]])
        d = np.linalg.norm(cp - P[i], axis=1)
        j = int(np.argmin(d))
        out[i] = cp[j]
        if d[j] < dmin[i]:
            dmin[i] = d[j]
            tbest[i] = cand[j]
    return out, dmin, tbest


def main():
    s = np.load(os.path.join(SK, "s1_src.npz"), allow_pickle=True)
    lp = json.load(open(os.path.join(SK, "s5_loops.json"), encoding="utf-8"))
    z = np.load(os.path.join(SK, "s5_loops.npz"), allow_pickle=True)
    srcW, srcTw, srcCl = z["src_W"], z["src_Tw"], z["src_cl"]
    stW, stTw, stCl = z["st_W"], z["st_Tw"], z["st_cl"]
    st = np.load(os.path.join(ROOT, "out/scratch/fitbase/stock_skin.npz"), allow_pickle=True)

    # source outer sheet = component 0
    comp0 = srcCl[srcTw[:, 0]]
    ST = srcTw[comp0 == 0]
    print("source outer sheet: %d tris, verts %d" % (len(ST), len(np.unique(ST))))

    # rear rim = the biggest-arc loop of comp 0 whose bbox spans the back
    loops = lp["src"]["loops"]
    rim = None
    for L in loops:
        if L["component"] != 0:
            continue
        if L["closed"] and L["bbox_lo"][2] < -60:
            rim = L
            break
    assert rim is not None
    RV = np.array([srcW[i] for i in rim["verts"]])
    print("rear rim loop: n=%d closed=%s arc=%.1f mm bbox %s .. %s" % (
        rim["n"], rim["closed"], rim["arc"], np.round(rim["bbox_lo"], 1), np.round(rim["bbox_hi"], 1)))
    # densify the rim polyline for distance queries
    dens = []
    for i in range(len(RV)):
        a, b = RV[i], RV[(i + 1) % len(RV)]
        n = max(2, int(np.linalg.norm(b - a) / 0.5))
        t = np.linspace(0, 1, n, endpoint=False)[:, None]
        dens.append(a * (1 - t) + b * t)
    RP = np.vstack(dens)
    rtree = cKDTree(RP)

    # coverage per stock welded vertex
    tree = cKDTree(srcW)
    vtri = [[] for _ in range(len(srcW))]
    for ti, tri in enumerate(ST):
        for v in tri:
            vtri[v].append(ti)
    q, dmin, tbest = nearest_on_mesh(stW, srcW, ST, tree=tree, vtri=vtri)
    drim, _ = rtree.query(q, k=1)
    COV_D, COV_R = 10.0, 4.0
    covered = (dmin < COV_D) & (drim > COV_R)
    patch = ~covered
    print("\ncoverage (d<%.0f, dr>%.0f): covered %d / %d stock verts ; patch %d" % (
        COV_D, COV_R, covered.sum(), len(stW), patch.sum()))
    print("  patch bbox %s .. %s" % (np.round(stW[patch].min(0), 1), np.round(stW[patch].max(0), 1)))
    print("  patch z distribution: z<-72: %d , -72..-40: %d , -40..0: %d , 0..60: %d , >60: %d" % (
        ((stW[patch][:, 2] < -72).sum()), ((stW[patch][:, 2] >= -72) & (stW[patch][:, 2] < -40)).sum(),
        ((stW[patch][:, 2] >= -40) & (stW[patch][:, 2] < 0)).sum(),
        ((stW[patch][:, 2] >= 0) & (stW[patch][:, 2] < 60)).sum(), (stW[patch][:, 2] >= 60).sum()))

    # patch triangles + boundary ring
    pv = patch[stTw]
    pT = stTw[pv.all(1)]
    print("  patch tris %d" % len(pT))
    E = np.vstack([pT[:, [0, 1]], pT[:, [1, 2]], pT[:, [2, 0]]])
    key = np.sort(E, 1)
    uq, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    bnd = uq[cnt == 1]
    ring = np.unique(bnd)
    print("  patch boundary edges %d, ring verts %d" % (len(bnd), len(ring)))
    RPst = stW[ring]
    print("  ring bbox %s .. %s" % (np.round(RPst.min(0), 1), np.round(RPst.max(0), 1)))

    # seam distances: source rim -> stock ring and back
    d1, i1 = cKDTree(RPst).query(RV, k=1)
    d2, i2 = cKDTree(RV).query(RPst, k=1)
    print("\nSEAM source rim(46 v) -> stock patch ring: p50 %.2f p95 %.2f max %.2f mm (rms %.2f)" % (
        np.median(d1), np.percentile(d1, 95), d1.max(), np.sqrt((d1 ** 2).mean())))
    print("     stock ring(%d v) -> source rim: p50 %.2f p95 %.2f max %.2f mm" % (
        len(ring), np.median(d2), np.percentile(d2, 95), d2.max()))

    np.savez(os.path.join(SK, "s6_patch.npz"), src_sheet_T=ST, RV=RV, RP=RP,
             patch=patch, patch_T=pT, ring=ring, dmin=dmin, drim=drim, tbest=tbest,
             stW=stW, stTw=stTw, st_bnd=bnd)
    json.dump(dict(sheet_tris=int(len(ST)), rim=rim, patch_verts=int(patch.sum()),
                   patch_tris=int(len(pT)), ring_verts=int(len(ring)),
                   ring_bbox=[RPst.min(0).tolist(), RPst.max(0).tolist()],
                   seam_src_to_ring=dict(p50=float(np.median(d1)), p95=float(np.percentile(d1, 95)),
                                         max=float(d1.max()), rms=float(np.sqrt((d1 ** 2).mean()))),
                   seam_ring_to_src=dict(p50=float(np.median(d2)), p95=float(np.percentile(d2, 95)),
                                         max=float(d2.max())),
                   cov=dict(d=COV_D, dr=COV_R)),
              open(os.path.join(SK, "s6_patch.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("\nsaved s6_patch.npz / s6_patch.json")


if __name__ == "__main__":
    main()