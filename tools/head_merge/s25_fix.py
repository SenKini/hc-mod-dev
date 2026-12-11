# -*- coding: utf-8 -*-
# [archived] ZIPPER + CAP FIX (v2): rebuilds the occipital "fin" defect-free merge.
# inputs : skull/merged.npz (v1 merge, skull/s20_build.py), skull/s1_src.npz,
#          dist/Sparkle_Head/.../hanabi_head01.unity3d (source face atlas cf_t_head)
# output : skull/merged2.npz + s25_fix.json   -> 3495 v / 5314 tri
# details: nearest-point ring correspondence (v1 was half a turn off), cap scale s=1.086,
#          harmonic Laplacian rim pull (INSET 1.5 mm), 98-tri zipper, whole cap re-weighted
#          to cf_s_Facescale, UV re-projection onto a 12x12 free atlas block.
# NOTE   : paths are SK / ROOT below; intermediates are not archived (see README).
"""s25: v2 fix - kill the crown fin.

 Root cause found: the v1 zipper used the *arc-length origin* of both loops, which are ~half a
 cycle apart -> the 98 band triangles were TWISTED across the head interior (band edges up to
 222 mm, total area 86 922 mm^2). Those stray triangles are what pokes out above the forehead.

 Fix
  1. true correspondence: nearest-point projection cap ring -> source rim polyline (monotone),
     the ring is re-ordered to match -> an untwisted band
  2. modest global scale (default 1.086) about the skull centre -> the cap crown rises toward the
     source crown surface
  3. harmonic boundary warp: ring snapped onto its own nearest rim point (1.5 mm inset along the
     sheet normal), fading to zero at ring depth 6 -> the seam becomes ~1.5 mm
  4. rebuild the zipper band (98 tris, untwisted, watertight)
  5. whole cap reweighted onto cf_s_Facescale with a smooth FaceUp_ty residual
  6. seam normal smoothing (area weighted + relaxation, blended over the surrounding rings)
out: skull/merged2.npz + s25_fix.json
"""
import json
import os
import sys

import numpy as np
import UnityPy
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve

ROOT = r"C:/Users/SenKini/文件/pi_workspace/game-mod-dev"
SK = os.path.join(ROOT, "out/scratch/kks_head/skull")
sys.path.insert(0, SK)

import s6_patch as S6

SCALE = float(os.environ.get("CAP_SCALE", "1.086"))
CENTER = np.array([0.0, 100.0, 0.0])
INSET = 1.5
FADE_K = 6


def uparam(P):
    d = np.linalg.norm(np.diff(np.vstack([P, P[:1]]), axis=0), axis=1)
    c = np.concatenate([[0.0], np.cumsum(d)])
    return c[:-1] / c[-1], c[-1]


def proj_poly(P, L):
    A = np.tile(L, (len(P), 1))
    B = np.tile(np.roll(L, -1, axis=0), (len(P), 1))
    PP = np.repeat(P, len(L), 0)
    cp = S6.closest_on_tri(PP, A, B, B)
    d = np.linalg.norm(cp - PP, axis=1).reshape(len(P), len(L))
    j = d.argmin(1)
    return cp.reshape(len(P), len(L), 3)[np.arange(len(P)), j], d.min(1), j


def correspondence(Qring, R, uR):
    """nearest-point correspondence between a closed ring and a closed polyline.
    returns (ring_order, ring_param_in_the_common_coordinate, proj, rim_idx, frac, dist,
             rim_order, rim_param)
    where ring_order[i] is the input vertex index of the i-th ring vertex in the pairing order and
    ring_param/rim_param are both measured from the same origin so a zipper can walk them."""
    n = len(R)
    proj, dist, j = proj_poly(Qring, R)
    e0 = R[j]
    e1 = R[(j + 1) % n]
    seg = np.linalg.norm(e1 - e0, axis=1)
    frac = np.clip(np.where(seg > 1e-9, np.linalg.norm(proj - e0, axis=1) / np.maximum(seg, 1e-9), 0.0), 0.0, 1.0)
    dpar = np.diff(np.concatenate([uR, [1.0]]))[j]
    u = np.mod(uR[j] + frac * dpar, 1.0)

    def unwrap(u):
        d = np.diff(u)
        d = ((d + 0.5) % 1.0) - 0.5          # wrap into (-0.5, 0.5] -> handles both directions
        return np.maximum.accumulate(np.concatenate([[0.0], np.cumsum(d)]))

    cum = unwrap(u)
    ring_order = np.arange(len(u))
    if cum[-1] < 0.5:                       # the ring runs backwards through the rim
        u, proj, dist, j, frac = u[::-1], proj[::-1], dist[::-1], j[::-1], frac[::-1]
        ring_order = ring_order[::-1]
        cum = unwrap(u)
    uabs = np.mod(u[0] + cum, 1.0)
    # common origin: last rim vertex at or before the ring start
    before = np.where(uR <= uabs[0] + 1e-9)[0]
    i0 = int(before[-1]) if len(before) else int(np.argmax(uR))
    rim_order = np.roll(np.arange(n), -i0)
    rp = np.mod(uR[rim_order] - uR[i0], 1.0)
    rp[0] = 0.0
    rk = np.mod(uabs - uR[i0], 1.0)
    rk = np.maximum.accumulate(rk)
    return ring_order, rk, proj, j, frac, dist, rim_order, rp


def zipper(Ai, Bi, ia, ib):
    nA, nB = len(Ai), len(Bi)
    tris, a, b, guard = [], 0, 0, 0
    while (a < nA or b < nB) and guard < 4 * (nA + nB):
        guard += 1
        if a >= nA:
            adv_a = False
        elif b >= nB:
            adv_a = True
        else:
            na = ia[(a + 1) % nA] + (1.0 if a + 1 >= nA else 0.0)
            nb = ib[(b + 1) % nB] + (1.0 if b + 1 >= nB else 0.0)
            adv_a = (na <= nb)
        i0, i1 = Ai[a % nA], Ai[(a + 1) % nA]
        j0, j1 = Bi[b % nB], Bi[(b + 1) % nB]
        if adv_a:
            tris.append((i0, i1, j0))
            a += 1
        else:
            tris.append((i0, j1, j0))
            b += 1
    return np.array(tris, np.int64)


def area_normals(pos, T):
    nrm = np.zeros_like(pos)
    a = pos[T[:, 0]]
    fn = np.cross(pos[T[:, 1]] - a, pos[T[:, 2]] - a)
    for k in range(3):
        np.add.at(nrm, T[:, k], fn)
    ln = np.linalg.norm(nrm, axis=1)
    bad = ln < 1e-12
    nrm[bad] = (0.0, 1.0, 0.0)
    ln = np.linalg.norm(nrm, axis=1)
    return nrm / ln[:, None], int(bad.sum())


def harmonic_warp(T, ring, far, delta_ring):
    n = int(T.max()) + 1
    dl = {}
    for tri in T:
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            dl.setdefault(int(a), set()).add(int(b))
            dl.setdefault(int(b), set()).add(int(a))
    n = max(n, max(dl) + 1)
    known = np.zeros(n, bool)
    known[np.asarray(ring)] = True
    known[np.asarray(far)] = True
    unk = ~known
    idx = -np.ones(n, np.int64)
    idx[unk] = np.arange(unk.sum())
    delta = np.zeros((n, 3))
    delta[np.asarray(ring)] = delta_ring
    rows, cols, vals = [], [], []
    rhs = np.zeros((unk.sum(), 3))
    for i in np.where(unk)[0]:
        ns = dl[int(i)]
        rows.append(idx[i]); cols.append(idx[i]); vals.append(float(len(ns)))
        for j in ns:
            if unk[j]:
                rows.append(idx[i]); cols.append(idx[j]); vals.append(-1.0)
            else:
                rhs[idx[i]] += delta[j]
    A = coo_matrix((vals, (rows, cols)), shape=(unk.sum(), unk.sum())).tocsr()
    for k in range(3):
        delta[np.where(unk)[0], k] = spsolve(A, rhs[:, k])
    return delta, int(unk.sum())


def main():
    m = np.load(os.path.join(SK, "merged.npz"), allow_pickle=True)
    pos = m["pos"].copy()
    nrm = m["nrm"].copy()
    nrm_auth = nrm.copy()
    uv, tan = m["uv"].copy(), m["tan"].copy()
    widx, wval = m["widx"].copy(), m["wval"].copy()
    T = m["T"].astype(np.int64).copy()
    SMP = m["SMP"].astype(np.int64)
    BS = m["bs_deltas"].copy()
    BN = [str(x) for x in m["bone_names"]]
    BSN = [str(x) for x in m["bs_names"]]
    nS, nC, nD = int(m["nS"]), int(m["nC"]), int(m["nD"])
    nRT, nCT, nBT = int(m["n_src_tris"]), int(m["n_cap_tris"]), int(m["n_band_tris"])
    rim_idx = m["rim_idx"].astype(np.int64)
    ring_idx0 = m["ring_idx"].astype(np.int64)
    NV = len(pos)
    print("input v1: %d v / %d tri (src %d, cap %d, band %d) ; 53 ch %s" % (
        NV, len(T), nRT, nCT, nBT, BS.shape))

    capT = T[nRT:nRT + nCT] - nS
    R = pos[rim_idx]
    uR, rlen = uparam(R)
    skin = np.isin(SMP[:nRT], [1, 3, 4, 5, 6, 7])
    sheetT = T[:nRT][skin]
    Nsh, _ = area_normals(pos, sheetT)

    # ---- 1. correspondence on the *unscaled* ring
    Q0 = pos[nS + ring_idx0]
    ro, rk, proj, jj, frac, dist, rimo, rp = correspondence(Q0, R, uR)
    print("[1] correspondence: %d ring verts ; proj dist p50 %.2f p95 %.2f max %.2f mm ; "
          "ring reversed=%s ; param monotone=%s" % (
              len(ro), np.median(dist), np.percentile(dist, 95), dist.max(),
              bool(not np.all(np.diff(ro) > 0)), bool(np.all(np.diff(rk) > -1e-9))))
    ring = ring_idx0[ro]                      # cap-local ids in pairing order

    # ---- 2. global scale about the skull centre
    sc = SCALE
    pos[nS:nS + nC] = CENTER + sc * (pos[nS:nS + nC] - CENTER)
    ro, rk, proj, jj, frac, dist, rimo, rp = correspondence(pos[nS + ring], R, uR)
    ring = ring[ro]
    Q1 = pos[nS + ring]
    print("[2] scale s=%.3f about %s -> ring<->rim curve p50 %.2f p95 %.2f max %.2f mm" % (
        sc, CENTER.tolist(), np.median(dist), np.percentile(dist, 95), dist.max()))

    # ---- 3. harmonic warp: snap the ring onto its own nearest rim point (inset along the normal)
    vtri = [[] for _ in range(nC)]
    for ti, tri in enumerate(capT):
        for v in tri:
            vtri[v].append(ti)
    depth = np.full(nC, 999, np.int64)
    frontier = [int(v) for v in ring]
    for v in frontier:
        depth[v] = 0
    dep = 0
    while frontier and dep < 60:
        nxt = []
        for v in frontier:
            for ti in vtri[v]:
                for w in capT[ti]:
                    if depth[w] > dep + 1:
                        depth[w] = dep + 1
                        nxt.append(int(w))
        frontier = nxt
        dep += 1
    dmax = int(depth.max())
    nv = Nsh[rim_idx[jj]] * (1.0 - frac)[:, None] + Nsh[rim_idx[(jj + 1) % len(R)]] * frac[:, None]
    nv /= np.maximum(np.linalg.norm(nv, axis=1), 1e-12)[:, None]
    target = proj - INSET * nv
    delta_ring = target - Q1
    far = np.where(depth > FADE_K)[0]
    delta, nunk = harmonic_warp(capT, list(ring), far, delta_ring)
    pos[nS:nS + nC] += delta
    print("[3] warp: ring depth max %d (hist %s) ; %d unknowns ; ring |d| p50 %.2f max %.2f mm" % (
        dmax, np.bincount(np.minimum(depth, 12)).tolist(), nunk,
        np.median(np.linalg.norm(delta_ring, axis=1)), np.linalg.norm(delta_ring, axis=1).max()))
    Q2 = pos[nS + ring]
    p2, d2, _ = proj_poly(Q2, R)
    print("    seam after warp: ring->rim curve p50 %.2f p95 %.2f max %.2f mm" % (
        np.median(d2), np.percentile(d2, 95), d2.max()))

    # cap normals from the final geometry
    Ncap, _ = area_normals(pos[nS:nS + nC], capT)
    dl = {}
    for tri in capT:
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            dl.setdefault(int(a), set()).add(int(b))
            dl.setdefault(int(b), set()).add(int(a))
    for _ in range(2):
        Nn = Ncap.copy()
        for v, ns in dl.items():
            acc = Ncap[list(ns)].sum(0)
            ln = np.linalg.norm(acc)
            if ln > 1e-9:
                Nn[v] = acc / ln
        Ncap = Nn
    flip = (Ncap * nrm[nS:nS + nC]).sum(1) < 0
    Ncap[flip] *= -1
    nrm[nS:nS + nC] = Ncap / np.maximum(np.linalg.norm(Ncap, axis=1), 1e-12)[:, None]

    # ---- 4. band (untwisted, never samples the face island)
    # put the band-inner copies into the paired rim order so vertex i copies rim vertex rim_idx[rimo[i]]
    blk = np.arange(nS + nC, NV)
    pos[blk] = pos[blk][rimo]
    nrm[blk] = nrm[blk][rimo]
    uv[blk] = uv[blk][rimo]
    tan[blk] = tan[blk][rimo]
    widx[blk] = widx[blk][rimo]
    wval[blk] = wval[blk][rimo]
    BS[:, blk, :] = BS[:, blk, :][:, rimo, :]
    rim_paired = rim_idx[rimo]
    band = zipper(list(blk), [nS + int(x) for x in ring], rp, rk)
    Cen = CENTER

    def score(tris):
        a = pos[tris[:, 0]]
        fn = np.cross(pos[tris[:, 1]] - a, pos[tris[:, 2]] - a)
        ln = np.linalg.norm(fn, axis=1)
        fn = fn / np.maximum(ln, 1e-12)[:, None]
        mid = (a + pos[tris[:, 1]] + pos[tris[:, 2]]) / 3.0
        rad = (mid - Cen) / np.maximum(np.linalg.norm(mid - Cen, axis=1), 1e-9)[:, None]
        return float((fn * rad).sum(1).sum())

    sb = score(band)
    if sb < 0:
        band = band[:, [0, 2, 1]]
        sb = score(band)
    T = np.vstack([T[:nRT + nCT], band])
    nBT = len(band)
    E = np.vstack([band[:, [0, 1]], band[:, [1, 2]], band[:, [2, 0]]])
    Lb = np.linalg.norm(pos[E[:, 0]] - pos[E[:, 1]], axis=1)
    bandA_pts = np.arange(nS + nC, NV)
    bandB_pts = nS + ring
    ar = np.linalg.norm(np.cross(pos[band[:, 1]] - pos[band[:, 0]],
                                 pos[band[:, 2]] - pos[band[:, 0]]), axis=1) / 2
    print("[4] band: %d tris ; edge p50 %.2f max %.2f mm ; area total %.0f mm2 (min %.3f) ; "
          "outward %.1f ; ring->rim polyline p50 %.2f max %.2f mm ; rp/rk end %.3f/%.3f" % (
              nBT, np.median(Lb), Lb.max(), ar.sum(), ar.min(), sb,
              np.median(d2), d2.max(), rp[-1], rk[-1]))

    # ---- 5. reweight the whole cap onto cf_s_Facescale
    iFS = BN.index("cf_s_Facescale")
    u = np.clip(depth.astype(float) / max(dmax, 1), 0.0, 1.0)
    alpha = 1.0 - 0.20 * (u ** 0.6)
    nchanged = 0
    for v in range(nC):
        a = float(alpha[v])
        w = np.zeros(len(BN))
        np.add.at(w, widx[nS + v], wval[nS + v])
        w = (1.0 - a) * w
        w[iFS] += a
        top = np.argsort(-w)[:4]
        wv = w[top] / w[top].sum()
        if not np.array_equal(top, widx[nS + v]):
            nchanged += 1
        widx[nS + v] = top
        wval[nS + v] = wv
    wval = np.maximum(wval, 0.0)
    wval = wval / wval.sum(1, keepdims=True)
    dom = widx[np.arange(NV), wval.argmax(1)]
    resid = np.array([float(np.sum(wval[nS + v][widx[nS + v] != iFS])) for v in range(nC)])
    print("[5] Facescale: %d/%d cap verts changed ; dominant Facescale cap %d/%d band %d/%d ; "
          "FaceUp_ty left mean %.3f max %.3f ; wsum %.6f..%.6f ; bone idx max %d/42" % (
              nchanged, nC, int((dom[nS:nS + nC] == iFS).sum()), nC,
              int((dom[nS + nC:] == iFS).sum()), nD, resid.mean(), resid.max(),
              wval.sum(1).min(), wval.sum(1).max(), widx.max()))

    # ---- 6. seam normal smoothing
    Nall, _ = area_normals(pos, T)
    Eb = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    nb = {}
    for a, b in Eb:
        nb.setdefault(int(a), set()).add(int(b))
        nb.setdefault(int(b), set()).add(int(a))
    Nsm = Nall.copy()
    for _ in range(2):
        Nn = Nsm.copy()
        for v, ns in nb.items():
            acc = Nsm[list(ns)].sum(0)
            ln = np.linalg.norm(acc)
            if ln > 1e-9:
                Nn[v] = acc / ln
        Nsm = Nn
    seam0 = np.unique(np.concatenate([rim_idx, ring + nS, np.arange(nS + nC, NV)]))
    dep2 = np.full(NV, 999, np.int64)
    for v in seam0:
        dep2[v] = 0
    frontier = [int(v) for v in seam0]
    dd = 0
    while frontier and dd < 4:
        nxt = []
        for v in frontier:
            for w in nb.get(v, ()):
                if dep2[w] > dd + 1:
                    dep2[w] = dd + 1
                    nxt.append(w)
        frontier = nxt
        dd += 1
    wsel = {0: 1.0, 1: 0.65, 2: 0.32, 3: 0.12}
    wsel_src = {0: 0.55, 1: 0.35, 2: 0.20, 3: 0.08}
    issrc = np.zeros(NV, bool)
    issrc[:nS] = True
    used = 0
    for v in range(NV):
        w = (wsel_src if issrc[v] else wsel).get(int(dep2[v]), 0.0)
        if w <= 0:
            continue
        nvv = (1 - w) * nrm[v] + w * Nsm[v]
        ln = np.linalg.norm(nvv)
        if ln > 1e-9:
            nrm[v] = nvv / ln
            used += 1
    nrm[nS + nC:] = nrm[rim_paired]
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1), 1e-12)[:, None]
    ang = np.degrees(np.arccos(np.clip((nrm[seam0] * nrm_auth[seam0]).sum(1), -1, 1)))
    sel = np.concatenate([rim_idx, ring + nS])
    angcap = np.degrees(np.arccos(np.clip((nrm[sel] * nrm_auth[sel]).sum(1), -1, 1)))
    print("[6] normals: %d blended ; |n|-1 %.1e ; band-inner==rim %.1e ; turn(seam ring) "
          "p50 %.1f p95 %.1f max %.1f deg" % (
              used, np.abs(np.linalg.norm(nrm, axis=1) - 1).max(),
              np.abs(nrm[nS + nC:] - nrm[rim_paired]).max(),
              np.median(angcap), np.percentile(angcap, 95), angcap.max()))

    # ---- 7. crown flushness / protrusion
    def sheet_off(P):
        q, d, tb = S6.nearest_on_mesh(P, pos[:nS], sheetT, k=10)
        fn2 = np.cross(pos[sheetT[:, 1]] - pos[sheetT[:, 0]], pos[sheetT[:, 2]] - pos[sheetT[:, 0]])
        fn2 /= np.maximum(np.linalg.norm(fn2, axis=1), 1e-12)[:, None]
        return ((P - q) * fn2[tb]).sum(1), d

    newP = pos[nS:NV]
    sd, dsq = sheet_off(newP)
    cr = (newP[:, 1] > 150) & (dsq < 40)
    print("[7] cap+band vs source sheet: crown(y>150,d<40) n=%d signed p50 %+.2f p95 %+.2f "
          "max %+.2f mm ( + = outside ) ; any protrusion > 3mm: %d verts" % (
              int(cr.sum()), np.median(sd[cr]), np.percentile(sd[cr], 95), sd[cr].max(),
              int((sd > 3.0).sum())))
    sd_cap, _ = sheet_off(pos[nS:nS + nC])
    cap_cr = (pos[nS:nS + nC][:, 1] > 150)
    print("    cap only, crown: p50 %+.2f p95 %+.2f max %+.2f" % (
        np.median(sd_cap[cap_cr]), np.percentile(sd_cap[cap_cr], 95), sd_cap[cap_cr].max()))
    bad = np.where((sd > 3.0) & (dsq < 40))[0]
    if len(bad):
        print("    >3mm outside at (x,y,z): %s" % np.round(newP[bad][:8], 1).tolist())

    # ---- 8. retarget the cap/band UVs onto atlas texels that match the rim's skin colour
    texobj = None
    for o in UnityPy.load(os.path.join(
            ROOT, "dist/Sparkle_Head/abdata/chara/MOD/hanabi/hanabi_head01.unity3d")).objects:
        if o.type.name == "Texture2D" and o.read_typetree().get("m_Name") == "cf_t_head":
            texobj = o
            break
    tex = np.asarray(texobj.read().image.convert("RGB"), dtype=np.float64) / 255.0
    H, W = tex.shape[:2]

    def uv_mask(tris, uvarr, dil=3):
        msk = np.zeros((H, W), bool)
        for tri in tris:
            u = uvarr[tri, 0] * (W - 1)
            v = (1.0 - uvarr[tri, 1]) * (H - 1)
            x0, x1 = int(np.floor(u.min())), int(np.ceil(u.max()))
            y0, y1 = int(np.floor(v.min())), int(np.ceil(v.max()))
            x0, y0 = max(x0, 0), max(y0, 0)
            x1, y1 = min(x1, W - 1), min(y1, H - 1)
            if x1 < x0 or y1 < y0:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
            d = (u[1] - u[0]) * (v[2] - v[0]) - (u[2] - u[0]) * (v[1] - v[0])
            if abs(d) < 1e-9:
                continue
            w1 = ((gx - u[0]) * (v[2] - v[0]) - (u[2] - u[0]) * (gy - v[0])) / d
            w2 = ((u[1] - u[0]) * (gy - v[0]) - (gx - u[0]) * (v[1] - v[0])) / d
            ins = (w1 >= 0) & (w2 >= 0) & (1 - w1 - w2 >= 0)
            if ins.any():
                msk[gy[ins], gx[ins]] = True
        for _ in range(dil):
            m = msk.copy()
            m[1:] |= msk[:-1]
            m[:-1] |= msk[1:]
            m[:, 1:] |= msk[:, :-1]
            m[:, :-1] |= msk[:, 1:]
            msk = m
        return msk

    faceT = T[:nRT]
    rimadj = faceT[np.isin(faceT, rim_idx).any(1)]
    near_mask = uv_mask(rimadj, uv)
    tex_near = tex[near_mask]
    C_rim = tex_near.mean(0)
    print("[8] atlas colour under the rim-adjacent face triangles: mean %s std %s ; v1 patch %s" % (
        np.round(C_rim * 255, 1), np.round(tex_near.std(0) * 255, 1),
        np.round(m["patch_rgb"], 1)))
    free = ~uv_mask(faceT, uv)
    BSZ = 12
    best = None
    for y0 in range(0, H - BSZ, 2):
        for x0 in range(0, W - BSZ, 2):
            if not free[y0:y0 + BSZ, x0:x0 + BSZ].all():
                continue
            blk = tex[y0:y0 + BSZ, x0:x0 + BSZ]
            dcol = np.abs(blk.mean((0, 1)) - C_rim).sum()
            sco = dcol + blk.std((0, 1)).sum() * 2.0
            if best is None or sco < best[0]:
                best = (sco, x0, y0, blk.mean((0, 1)), blk.std((0, 1)))
    _, x0, y0, cblk, sblk = best
    print("    best free %dx%d atlas block at (%d,%d): rgb %s std %s" % (
        BSZ, BSZ, x0, y0, np.round(cblk * 255, 1), np.round(sblk * 255, 1)))
    mg = 1.0
    xr = (newP[:, 0] - newP[:, 0].min()) / np.ptp(newP[:, 0])
    yr = (newP[:, 1] - newP[:, 1].min()) / np.ptp(newP[:, 1])
    cu0 = (x0 + mg) / (W - 1.0)
    cu1 = (x0 + BSZ - 1 - mg) / (W - 1.0)
    cv1 = 1.0 - (y0 + mg) / (H - 1.0)
    cv0 = 1.0 - (y0 + BSZ - 1 - mg) / (H - 1.0)
    uv[nS:NV, 0] = cu0 + xr * (cu1 - cu0)
    uv[nS:NV, 1] = cv0 + yr * (cv1 - cv0)
    assert uv[nS:NV, 0].min() >= cu0 - 1e-9 and uv[nS:NV, 0].max() <= cu1 + 1e-9
    assert uv[nS:NV, 1].min() >= cv0 - 1e-9 and uv[nS:NV, 1].max() <= cv1 + 1e-9
    print("    cap+band uv u[%.4f,%.4f] v[%.4f,%.4f] ; block u[%.4f,%.4f] v[%.4f,%.4f]" % (
        uv[nS:NV, 0].min(), uv[nS:NV, 0].max(), uv[nS:NV, 1].min(), uv[nS:NV, 1].max(),
        cu0, cu1, cv0, cv1))

    np.savez(os.path.join(SK, "merged2.npz"),
             pos=pos, nrm=nrm, tan=tan, uv=uv, widx=widx, wval=wval, T=T,
             SMP=np.concatenate([SMP[:nRT + nCT], np.full(nBT, 1)]),
             bs_deltas=BS, bone_names=np.array(BN, dtype=object),
             bs_names=np.array(BSN, dtype=object),
             nS=nS, nC=nC, nD=nD, rim_idx=rim_idx, ring_idx=ring, rim_paired=rim_paired,
             n_cap_tris=nCT, n_band_tris=nBT, n_src_tris=nRT,
             newmap=m["newmap"], patch=np.array([cu0, cu1, cv0, cv1]),
             patch_px=np.array([x0, y0, BSZ]), patch_rgb=cblk * 255.0, depth=depth,
             sim=np.array([sc]), sim_center=CENTER, inset=np.array([INSET])),
    json.dump(dict(scale=dict(s=float(sc), center=CENTER.tolist(), mode="uniform about skull centre"),
                   warp=dict(inset=INSET, fade_depth=FADE_K, unknowns=int(nunk),
                             ring_delta_p50=float(np.median(np.linalg.norm(delta_ring, axis=1))),
                             ring_delta_max=float(np.linalg.norm(delta_ring, axis=1).max())),
                   seam=dict(ring_to_rim_p50=float(np.median(d2)), p95=float(np.percentile(d2, 95)),
                             max=float(d2.max())),
                   band=dict(tris=int(nBT), edge_p50=float(np.median(Lb)), edge_max=float(Lb.max()),
                             area_total=float(ar.sum()), area_min=float(ar.min())),
                   reweight=dict(n=nC, changed=int(nchanged),
                                 cap_dom_facescale=int((dom[nS:nS + nC] == iFS).sum()),
                                 band_dom_facescale=int((dom[nS + nC:] == iFS).sum()),
                                 faceup_resid_mean=float(resid.mean()),
                                 faceup_resid_max=float(resid.max()),
                                 wsum=[float(wval.sum(1).min()), float(wval.sum(1).max())]),
                   normals=dict(blended=int(used), turn_p50=float(np.median(ang)),
                                turn_max=float(ang.max())),
                   uv=dict(patch_uv=[float(cu0), float(cu1), float(cv0), float(cv1)],
                           block_px=[int(x0), int(y0), int(BSZ)],
                           block_rgb=(cblk * 255.0).tolist(),
                           block_std=(sblk * 255.0).tolist(),
                           rim_colour=(C_rim * 255.0).tolist(),
                           colour_gap_l1=float(np.abs(cblk - C_rim).sum() * 255.0)),
                   crown=dict(n=int(cr.sum()), signed_p50=float(np.median(sd[cr])),
                              signed_p95=float(np.percentile(sd[cr], 95)),
                              signed_max=float(sd[cr].max()),
                              outside_gt3mm=int((sd > 3.0).sum())),
                   total=dict(verts=int(NV), tris=int(len(T)))),
              open(os.path.join(SK, "s25_fix.json"), "w", encoding="utf-8"), indent=1,
              ensure_ascii=False)
    print("\nsaved merged2.npz + s25_fix.json ; %d v / %d tri" % (NV, len(T)))


if __name__ == "__main__":
    main()