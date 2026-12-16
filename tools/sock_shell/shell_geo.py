# -*- coding: utf-8 -*-
"""袜子脚部壳几何（续接重建）：upper 适配推出 + 踝下新壳（素体脚表+鞋腔 offset+趾帽）+ zip 带。

输出 out/scratch/sock_foot/GEO.npz、GEO_rings.json。前置：tools/sock_foot_new.py 的 f1/f2 产物。
"""
import os, sys, json, argparse
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import sock_foot_new as sfn
import sock_toe as st
import sock_foot as sf
from mw.core import mesh as hm

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out/scratch/sock_foot')

TARGET_CLEAR = 1.0e-3
FACE_CLEAR = 0.25e-3      # 面内（重心采样）最小净空目标：弦切不得穿素体
REFINE_MIN = 6.0e-3       # 只切长于此的边（更短的边细分也不会更贴体）


def face_sd_min(P, T, sq, n=10):
    """面内 N=10 重心采样最小有符号距离（m），每三角一值。"""
    bc = [(i / n, j / n, 1 - i / n - j / n) for i in range(n + 1) for j in range(n + 1 - i)]
    bc = np.asarray(bc, np.float64)
    pts = np.einsum('kb,tbc->tkc', bc, P[T]).reshape(-1, 3)
    sd = sq.signed(pts)[0].reshape(len(T), len(bc))
    return sd.min(1), sd.mean(1)


def refine_poke(P, T, UV, bad, min_len=REFINE_MIN):
    """把穿体三角（bad）上长于 min_len 的边切开：红绿细分，保持共形（无 T 接缝）。"""
    marked = set()
    for t in T[bad]:
        v0, v1, v2 = int(t[0]), int(t[1]), int(t[2])
        for a, b in ((v0, v1), (v1, v2), (v2, v0)):
            k = (a, b) if a < b else (b, a)
            if np.linalg.norm(P[k[0]] - P[k[1]]) > min_len:
                marked.add(k)
    if not marked:
        return P, T, UV, 0
    np_pos = []
    np_uv = []
    newv = {}

    def mid(a, b):
        k = (a, b) if a < b else (b, a)
        j = newv.get(k)
        if j is None:
            j = len(P) + len(np_pos)
            newv[k] = j
            np_pos.append(0.5 * (P[a] + P[b]))
            np_uv.append(0.5 * (UV[a] + UV[b]))
        return j

    Tn = []
    for t in T:
        v0, v1, v2 = int(t[0]), int(t[1]), int(t[2])
        k0 = (min(v0, v1), max(v0, v1))
        k1 = (min(v1, v2), max(v1, v2))
        k2 = (min(v2, v0), max(v2, v0))
        m0, m1, m2 = k0 in marked, k1 in marked, k2 in marked
        cnt = m0 + m1 + m2
        if cnt == 0:
            Tn.append((v0, v1, v2))
        elif cnt == 1:
            if m0:
                a = mid(v0, v1); Tn += [(v0, a, v2), (a, v1, v2)]
            elif m1:
                a = mid(v1, v2); Tn += [(v1, a, v0), (a, v2, v0)]
            else:
                a = mid(v2, v0); Tn += [(v2, a, v1), (a, v0, v1)]
        elif cnt == 2:
            if not m2:
                a = mid(v0, v1); b = mid(v1, v2)
                Tn += [(a, v1, b), (v0, a, v2), (a, b, v2)]
            elif not m0:
                a = mid(v1, v2); b = mid(v2, v0)
                Tn += [(a, v2, b), (v1, a, v0), (a, b, v0)]
            else:
                a = mid(v0, v1); b = mid(v2, v0)
                Tn += [(v0, a, b), (a, v1, v2), (a, v2, b)]
        else:
            a = mid(v0, v1); b = mid(v1, v2); c = mid(v2, v0)
            Tn += [(v0, a, c), (a, v1, b), (c, b, v2), (a, b, c)]
    T2 = np.array(Tn, np.int64)
    P2 = np.vstack([P, np.array(np_pos, float)]) if np_pos else P
    UV2 = np.vstack([UV, np.array(np_uv, float)]) if np_uv else UV
    return P2, T2, UV2, len(newv)


def adapt_shell_faces(P, T, sq, clear=FACE_CLEAR, push=0.7e-3, min_len=REFINE_MIN, rounds=6):
    """新壳面内弦切修复：穿体面的顶点沿体表法向推到 clear+push，仍不够就细分长边后再推。"""
    UVd = np.zeros((len(P), 2))
    for it in range(rounds):
        fmn, _ = face_sd_min(P, T, sq)
        bad = fmn < clear
        if not bad.any():
            break
        vb = np.unique(T[bad])
        sd, cp, nrm, _ = sq.signed(P[vb])
        need = np.maximum(0.0, (clear + push) - sd)
        P[vb] += nrm * need[:, None]
        print('S> face-fix %d: %d bad faces, push %d verts (max %.3f mm)' % (
            it + 1, int(bad.sum()), len(vb), float(need.max()) * 1000))
        fmn, _ = face_sd_min(P, T, sq)
        bad = fmn < clear
        if not bad.any():
            break
        P, T, UVd, nnew = refine_poke(P, T, UVd, bad, min_len=min_len)
        if nnew == 0:
            break
    fmn, _ = face_sd_min(P, T, sq)
    print('S> shell face sd min %.3f mm (inside %d)' % (float(fmn.min()) * 1000, int((fmn < 0).sum())))
    return P, T


def adapt_upper_faces(P, T, UV, sq):
    """顶点推出 + 面内弦切检查：仍有面心穿体的三角切长边后重推，直到面内净空达标。"""
    P, sd, disp = adapt_upper(P, sq)
    for it in range(8):
        fmn, favg = face_sd_min(P, T, sq)
        bad = fmn < FACE_CLEAR
        if not bad.any():
            break
        P2, T2, UV2, nnew = refine_poke(P, T, UV, bad)
        if nnew == 0:
            break
        P, T, UV = P2, T2, UV2
        P, sd, disp = adapt_upper(P, sq)
        print('A> refine %d: +%d v -> %dv %dt; 面内 sd min %.2f mm' % (
            it + 1, nnew, len(P), len(T), float(face_sd_min(P, T, sq)[0].min()) * 1000))
    return P, T, UV, sd, disp


def adapt_upper(P, sq, target=TARGET_CLEAR):
    """源壳推至素体表面外 target：法向位移场 + 邻域松弛 + 迭代压回。"""
    sd, cp, nrm, _ = sq.signed(P)
    d0 = np.maximum(0.0, target - sd)
    disp = nrm * d0[:, None]
    from scipy.spatial import cKDTree
    kd = cKDTree(P)
    pairs = kd.query_pairs(0.010, output_type='ndarray')
    if len(pairs):
        n = len(P)
        for _ in range(3):
            num = np.zeros((n, 3)); den = np.zeros(n)
            np.add.at(num, pairs[:, 0], disp[pairs[:, 1]]); np.add.at(den, pairs[:, 0], 1)
            np.add.at(num, pairs[:, 1], disp[pairs[:, 0]]); np.add.at(den, pairs[:, 1], 1)
            S = num / np.maximum(den, 1)[:, None]
            disp = 0.5 * disp + 0.5 * S
    P1 = P + disp
    for _ in range(3):
        sd, cp, nrm, _ = sq.signed(P1)
        P1 = P1 + nrm * np.maximum(0.0, target - sd)[:, None]
    sd, cp, nrm, _ = sq.signed(P1)
    return P1, sd, disp


def merge_close_ring(P, T, idx, tol=1.2e-3):
    """合并环上过近顶点（相邻距离 < tol），重映射三角、丢弃退化三角、删除未用顶点。"""
    n = len(P)
    parent = np.arange(n)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    m = len(idx)
    idx = np.asarray(idx, np.int64)
    for _ in range(2):
        for k in range(m):
            a = find(int(idx[k])); b2 = find(int(idx[(k + 1) % m]))
            if a != b2 and np.linalg.norm(P[a] - P[b2]) < (tol if _ == 0 else tol * 2):
                parent[b2] = a
    for i in range(n):
        parent[i] = find(i)
    if np.array_equal(parent, np.arange(n)):
        return P, T, idx, 0
    T2 = parent[T]
    ok = (T2[:, 0] != T2[:, 1]) & (T2[:, 1] != T2[:, 2]) & (T2[:, 2] != T2[:, 0])
    T2 = T2[ok]
    idx2 = []
    for k in idx:
        r = int(parent[int(k)])
        if not idx2 or idx2[-1] != r:
            idx2.append(r)
    if len(idx2) > 1 and idx2[0] == idx2[-1]:
        idx2.pop()
    idx2 = np.array(idx2, np.int64)
    used = np.unique(np.concatenate([T2.ravel(), idx2]))
    remap = -np.ones(n, np.int64); remap[used] = np.arange(len(used))
    return P[used], remap[T2], remap[idx2], int(n - len(used))


def body_shell(sgn, yc, BP, BT, HP, HN, SP, ST, sq):
    """踝下新脚壳（f2 已验证部件）：素体脚表焊接+offset+切踝+趾帽+焊合。"""
    sel = (np.sign(BP[:, 0]) == sgn) & (BP[:, 1] < yc + 0.08)
    vsel = np.where(sel)[0]
    loc = -np.ones(len(BP), np.int64); loc[vsel] = np.arange(len(vsel))
    tri = BT[sel[BT].all(1)]; Tl = loc[tri]
    inv, _ = sfn.pos_groups(BP[vsel])
    ng = int(inv.max()) + 1
    cnt = np.bincount(inv, minlength=ng)
    Pw = np.zeros((ng, 3)); np.add.at(Pw, inv, BP[vsel]); Pw /= cnt[:, None]
    Tw = inv[Tl]
    Tw = Tw[(Tw[:, 0] != Tw[:, 1]) & (Tw[:, 1] != Tw[:, 2]) & (Tw[:, 2] != Tw[:, 0])]
    Nw = hm.vertex_normals(Pw, Tw)
    HPw = np.zeros((ng, 3)); np.add.at(HPw, inv, HP[vsel]); HPw /= cnt[:, None]
    HNw = np.zeros((ng, 3)); np.add.at(HNw, inv, HN[vsel]); HNw /= cnt[:, None]
    HNw /= np.maximum(np.linalg.norm(HNw, axis=1, keepdims=True), 1e-12)
    t = sfn.ray_first_hit(HPw + 1e-5 * HNw, HNw, SP, ST)
    clear = np.where(np.isfinite(t), t, 1.2e-3)
    off = np.clip(np.minimum(1.2e-3, clear - 0.3e-3), 0.3e-3, 1.2e-3)
    Pout = Pw + off[:, None] * Nw
    P2, T2, _ = sfn.clip_plane(Pout, Tw, 1, yc, keep_below=True)
    cyc = sfn.boundary_cycles(P2, T2)
    cand = [lp for lp in cyc if abs(lp[0][:, 1].mean() - yc) < 1e-9 and abs(lp[0][:, 1].max() - yc) < 1e-9]
    if not cand:
        raise SystemExit('body_shell: no ankle ring at yc')
    ring_new = max(cand, key=lambda q: len(q[0]))
    env = sf.build(BP, BT, float(sgn), 0.030, 0.130, y_max=min(0.11, yc))
    zc = sfn.TOE_ZC
    toe_band = (Pw[:, 2] > zc - 0.03)
    off_cap = float(np.median(off[toe_band])) if toe_band.any() else float(np.median(off))
    P3, T3, par, used, info = st.cut_and_cap(P2, T2, zc, env, off_cap, nring=9)
    fixed = st.repair_cap(P3, info['ring_start'], sq, 0.0009)
    P3, T3 = adapt_shell_faces(P3, T3, sq)
    P3, T3, _ = sfn.weld(P3, T3)
    cyc3 = sfn.boundary_cycles(P3, T3)
    cand3 = [lp for lp in cyc3 if len(lp[0]) >= 4 and abs(lp[0][:, 1].mean() - yc) < 0.008]
    if not cand3:
        raise SystemExit('body_shell: no top ring after toe weld')
    ring0 = max(cand3, key=lambda q: len(q[0]))
    if os.environ.get('DBG_RING'):
        q = P3[ring0[1]]
        dd = np.linalg.norm(q - np.roll(q, -1, axis=0), axis=1) * 1000
        print(' ring0 n=%d edge mm min %.3f p10 %.3f p50 %.3f; tiny<0.3mm: %s' % (
            len(q), dd.min(), np.percentile(dd, 10), np.median(dd), np.round(np.sort(dd)[:8], 3).tolist()))
    P3, T3, ridx, nmerged = merge_close_ring(P3, T3, ring0[1], 1.5e-4)
    ring_idx = ridx
    stats = dict(off_mm=dict(p05=sfn.r(np.percentile(off, 5) * 1000, 3), p50=sfn.r(np.percentile(off, 50) * 1000, 3),
                             p95=sfn.r(np.percentile(off, 95) * 1000, 3), cap=sfn.r(off_cap * 1000, 3)),
                 shell=dict(v=int(len(P3)), t=int(len(T3)), ring=int(len(ring_idx)), merged=nmerged,
                            ring_n0=int(len(ring0[1]))),
                 toe=dict(z_cut=zc, z_apex=sfn.r(info['z_apex'], 5), body_tip=sfn.r(float(env.z[-1]), 5), repaired=fixed))
    return P3, T3, ring_idx, stats


def order_ring(P, idx, center=None):
    """按统一中心（绕 y 轴）角升序排环顶点，返回 (idx_sorted, ang_sorted)。"""
    q = P[idx]
    if center is None:
        cx, cz = q[:, 0].mean(), q[:, 2].mean()
    else:
        cx, cz = center[0], center[2]
    ang = np.arctan2(q[:, 2] - cz, q[:, 0] - cx) % (2 * np.pi)
    o = np.argsort(ang)
    return idx[o], ang[o]


def zip_band(PA, angA, PB, angB):
    """角度归并 zip 两个环（A=upper, B=new shell）→ 三角列表（引用局部索引 0..nA-1 / nA..nA+nB-1）。"""
    nA, nB = len(PA), len(PB)
    extA = np.concatenate([angA, [2 * np.pi]])
    extB = np.concatenate([angB, [2 * np.pi]])
    tris = []
    ia = ib = 0
    while ia < nA or ib < nB:
        if ia >= nA:
            tris.append((ia % nA, nA + ib, nA + (ib + 1) % nB)); ib += 1
        elif ib >= nB:
            tris.append((ia, nA + ib % nB, (ia + 1) % nA)); ia += 1
        elif extA[ia + 1] <= extB[ib + 1]:
            tris.append((ia, nA + ib, (ia + 1) % nA)); ia += 1
        else:
            tris.append((ia, nA + ib, nA + (ib + 1) % nB)); ib += 1
    return np.array(tris, np.int64)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=OUT)
    a = ap.parse_args()
    out = a.out

    f1 = np.load(os.path.join(out, 'f1_keep.npz'))
    P = np.asarray(f1['pos'], np.float64).copy()
    T = np.asarray(f1['tri'], np.int64).reshape(-1, 3)
    UV = np.asarray(f1['uv'], np.float64)
    ndeg = int(((T[:, 0] == T[:, 1]) | (T[:, 1] == T[:, 2]) | (T[:, 2] == T[:, 0])).sum())
    if ndeg:
        T = T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 2] != T[:, 0])]
        print('drop degenerate upper tris (repeated index):', ndeg)
    F1 = json.load(open(os.path.join(out, 'F1.json'), encoding='utf-8'))
    ankle_y = F1['ankle_y']

    bd = np.load(sfn.BODY_NPZ)
    BP = np.asarray(bd['positions'], np.float64); BT = np.asarray(bd['triangles'], np.int64).reshape(-1, 3)
    hb = np.load(sfn.BODY_HEEL)
    HP = np.asarray(hb['positions'], np.float64); HN = np.asarray(hb['normals'], np.float64)
    sh = np.load(sfn.SHOE_HEEL)
    SP = np.asarray(sh['positions'], np.float64); ST = np.asarray(sh['triangles'], np.int64).reshape(-1, 3)
    sq = hm.SurfaceQuery(BP, BT)

    # -- A. upper 适配（顶点推出 → 面内弦切不穿体）
    P, T, UV, sd, disp = adapt_upper_faces(P, T, UV, sq)
    print('A> upper adapted: %dv %dt; sd mm min %.3f p50 %.3f max %.3f; disp max %.1fmm' % (
        len(P), len(T), sd.min() * 1000, np.median(sd) * 1000, sd.max() * 1000, np.linalg.norm(disp, axis=1).max() * 1000))

    # -- upper 边界环（适配后）
    uloops = sfn.boundary_loops(P, T)
    print('A> upper boundary loops:', [(len(lp[1]), np.round(lp[0].mean(0) * 1000, 0).tolist()) for lp in uloops])

    pos_all = [P]; tri_all = [T]; uv_all = [UV]; newv_all = [np.zeros(len(P), bool)]
    base = len(P)
    rep = dict(sides={})
    ring_rec = {}
    bands = []
    for side, sgn in (('L', -1), ('R', 1)):
        yc = ankle_y[side]
        # 找 upper 踝口环：落在切平面 y=yc、在这一侧的边界环
        n_exp = F1['cut']['ring'][side]['n'] if 'cut' in F1 else (30 if side == 'L' else 29)
        candA = [(i, lp) for i, lp in enumerate(uloops)
                 if abs(lp[0][:, 1].mean() - yc) < 8e-3 and np.sign(lp[0][:, 0].mean()) == sgn]
        if not candA:
            raise SystemExit('A> %s: no upper ring at y=%.3f' % (side, yc))
        candA.sort(key=lambda q: -len(q[1][1]))
        if len(candA[0][1][1]) != n_exp:
            print('A> %s ring n %d ~ %d (源切环 %d)' % (side, len(candA[0][1][1]), n_exp, n_exp))
        idxA = candA[0][1][1]
        PA = P[idxA]
        print('A> %s ring: n=%d y[%.3f..%.3f] perim %.1fmm' % (side, len(idxA), PA[:, 1].min(), PA[:, 1].max(), sfn.loop_length(PA) * 1000))

        # -- B. 新外壳
        P3, T3, idxB, stats = body_shell(sgn, yc, BP, BT, HP, HN, SP, ST, sq)
        print('B> %s shell %dv/%dt ring%d' % (side, len(P3), len(T3), len(idxB)))
        PB = P3[idxB]

        # -- C. 环按角排序并 zip（共享同一中心，角度可比）
        ctr = PA.mean(0) * 0.5 + PB.mean(0) * 0.5
        idxA_s, angA = order_ring(P, idxA, ctr)
        idxB_s, angB = order_ring(P3, idxB, ctr)
        def dedup(idx, ang):
            m0 = len(idx)
            ks = [k for k in range(m0) if idx[k] != idx[(k + 1) % m0]]
            if len(ks) < m0:
                print(' ring dedup: %d -> %d（重合双顶点重复条目）' % (m0, len(ks)))
            ks = np.array(ks, np.int64)
            return idx[ks], ang[ks]
        idxA_s, angA = dedup(idxA_s, angA)
        idxB_s, angB = dedup(idxB_s, angB)
        band = zip_band(P[idxA_s], angA, P3[idxB_s], angB)
        nA, nB = len(idxA_s), len(idxB_s)
        # 局部 band 三角 → 全局索引（A=upper 环，B=新壳环+base）
        def m(x):
            return np.where(x < nA, idxA_s[np.clip(x, 0, nA - 1)], idxB_s[np.clip(x - nA, 0, nB - 1)] + base)
        bt_g = np.stack([m(band[:, 0]), m(band[:, 1]), m(band[:, 2])], 1)
        # 去零面积（UV 缝重复顶点处）
        P_glob = np.vstack(pos_all + [P3])
        ar = tri_area(P_glob, bt_g)
        keep = ar > 1e-14
        n_drop = int((~keep).sum())
        if n_drop and os.environ.get('DBG_RING'):
            for t_d in bt_g[~keep]:
                print(' dropped band tri', t_d.tolist(), 'area mm2', float(tri_area(P_glob, t_d[None])[0] * 1e6),
                      'pts', np.round(P_glob[t_d] * 1000, 2).tolist())
        bt_g = bt_g[keep]

        # 累积
        pos_all.append(P3); tri_all.append(T3 + base); uv_all.append(np.full((len(P3), 2), np.nan))
        mv = np.ones(len(P3), bool); newv_all.append(mv)
        bands.append((side, bt_g))
        ring_rec[side] = dict(a=[int(x) for x in idxA_s], b=[int(x) for x in idxB_s], base=base)
        rep['sides'][side] = stats
        rep['sides'][side]['upper_ring'] = dict(n=len(idxA_s), perim_mm=sfn.r(sfn.loop_length(P[idxA_s]) * 1000, 2),
                                                y_span_mm=sfn.r((PA[:, 1].max() - PA[:, 1].min()) * 1000, 3))
        rep['sides'][side]['band'] = dict(tris=int(len(bt_g)), dropped_zero=n_drop,
                                          area_mm2=sfn.r(float(ar[keep].sum()) * 1e6, 2))
        print('C> %s band %d tris (drop %d) area %.1f mm2' % (side, len(bt_g), n_drop, float(ar[keep].sum()) * 1e6))
        base += len(P3)

    P_all = np.vstack(pos_all); T_all = np.vstack(tri_all); UV_all = np.vstack(uv_all)
    NEWV = np.concatenate(newv_all)
    # 带绕向：整体法线朝外（radial）
    band_tris = []
    for side, bt in bands:
        fn = np.cross(P_all[bt[:, 1]] - P_all[bt[:, 0]], P_all[bt[:, 2]] - P_all[bt[:, 0]])
        mid = P_all[bt].mean(1)
        cc = P_all[bt].reshape(-1, 3).mean(0)
        rad = mid - cc
        if float(np.einsum('ij,ij->i', fn, rad).sum()) < 0:
            bt = bt[:, [0, 2, 1]]
        band_tris.append(bt)
    T_all = np.vstack([T_all] + band_tris)
    # 退化/质量检查
    e = np.concatenate([T_all[:, [0, 1]], T_all[:, [1, 2]], T_all[:, [2, 0]]])
    L = np.linalg.norm(P_all[e[:, 0]] - P_all[e[:, 1]], axis=1) * 1000
    print('mesh: %dv %dt edges mm min %.3f p05 %.3f p50 %.3f; degenerate(<0.05mm) %d' % (
        len(P_all), len(T_all), L.min(), np.percentile(L, 5), np.median(L), int((L < 0.05).sum())))
    sd2, _, _, _ = sq.signed(P_all)
    print('sd after: min %.3f p05 %.3f p50 %.3f  sink(<0) %d' % (
        sd2.min() * 1000, np.percentile(sd2, 5) * 1000, np.median(sd2) * 1000, int((sd2 < 0).sum())))
    # manifold boundary cycles 数（应=袜口+其它附件边界）
    cyc = sfn.boundary_cycles(P_all, T_all)
    print('boundary cycles:', [(len(c[0]), np.round(c[0].mean(0) * 1000).tolist()) for c in cyc][:12], 'total', len(cyc))

    np.savez(os.path.join(out, 'GEO.npz'), pos=P_all, tri=T_all, uv=UV_all, is_new_v=NEWV)
    with open(os.path.join(out, 'GEO_rings.json'), 'w', encoding='utf-8') as f:
        json.dump(ring_rec, f)
    with open(os.path.join(out, 'GEO.json'), 'w', encoding='utf-8') as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)

    Nn = hm.vertex_normals(P_all, T_all)
    for cam in ('legs', 'ankleL', 'footS', 'sole', 'footF'):
        sfn.render([(P_all, T_all, None, np.array([200, 200, 200], float), Nn)], cam,
                   os.path.join(out, 'GEO_%s.png' % cam))


def tri_area(P, T):
    return np.linalg.norm(np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]), axis=1) * 0.5


def fg_area(P, T):
    return float(tri_area(P, T).sum())


if __name__ == '__main__':
    main()
