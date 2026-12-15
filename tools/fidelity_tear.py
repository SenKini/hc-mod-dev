# -*- coding: utf-8 -*-
"""fidelity_tear.py -- 断裂四层里缺的两层 + 折痕长度（独立模块）。

**独立模块**：不 import orig_fidelity（该文件另一路正在改），反过来 orig_fidelity 可以
`import fidelity_tear as ft` 后调用 `ft.run(...)` 把 M12/M13/G3 并进门禁。

三层读数
--------
M12 可见裂痕（渲染层）  对 `源 solo` 与 `产物 solo` 同机位各渲 **flat（几何色块）** 与
    **texture（贴图）** 两版，各算
      px_thin / n_comp_thin / len_thin_px   ← cloth_crack_view.thin_mask（暗细长线）
      px_block / n_comp_block / block_largest ← cloth_crack_view.dark_blocks（暗块）
      flat 版另算 bg_thin_px / n_comp_bg / len_bg_px / hole_px ← thin_bg + interior_bg
        （背景纯色时这才是"裂缝"的正确判据，见 cloth_crack_view.crack_mask(mode="flat")）
    报 **产物 − 源 的增量**：源自身就有的暗图案不算缺陷（同 §20.8 内容下限哲学）。
    分流：flat 增量≈0 而 texture 增量>0 ⇒ 贴图层；flat 也有增量 ⇒ 几何层。
    两态：高跟态需产物 weights + 素体高跟真值；源件无 weights ⇒ 高跟通道 UNVERIFIABLE，只出 tpose。

M13 连通件分裂        源/产物各按位置焊接（tol 1e-6）求连通件，用 UV 键把源顶点映到产物，
    统计 **源一件 → 产物几件**（>1 = 分裂）与 **源多件 → 产物一件**（>1 = 误焊），
    并给断口 = 相邻两产物件之间的最近点对（世界坐标 + 距离 mm）。

G3 折痕链             产物每条内部边（两三角共享）算两侧法向夹角，源同对应边同口径，
    `crease_delta = 产物 − 源`，超阈值的边按共顶点连成 **折痕链**，报链长 mm / 位置 / 最大夹角。
    这直接量化「折得有多长」，是 M9「几对自交 / 几个翻面」缺掉的量。

门禁（TH_TEAR，全部注入标定，出处见 TH_SRC_TEAR / tear.json:calib）
    tear_thin_delta_px / tear_block_delta_px / tear_flat_delta_px   M12（像素，产物−源）
    component_split (HARD if >0) / component_merge (REVIEW if >0)    M13（计数）
    crease_new_length_mm / crease_deg                               G3（mm / 度）

用法
----
    python tools/fidelity_tear.py --name top \
        --src-npz out/scratch/orig_diff/top/top_src.npz \
        --src-tex out/scratch/sock_fresh/tex/mat_衣服.png \
        --prod-bundle dist/.../hanabi_top.unity3d --prod-tex-name t_cf_top_parker01a \
        --out out/scratch/fid_tear/top
    python tools/fidelity_tear.py ... --selftest        # 三组注入自测
    python tools/fidelity_tear.py ... --calib-only      # 只跑注入标定
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict, deque

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, REPO)

import cloth_crack_view as ccv          # noqa: E402  裂痕判据（import 复用，不重写）
import cloth_orig_diff as cod           # noqa: E402  产物回读 / 相似配准 / 部位分类
import fidelity_geom as fg              # noqa: E402  链化 / 法向 / 面积
import tex_render as tr                 # noqa: E402  同一套透视 + z-buffer + UV 光栅器
from mw.core import mesh as hm          # noqa: E402

WELD_TOL = 1.0e-6

CAMERAS = {
    "sock": {
        "legs": ((0.0, 0.45, 0.95), (0.0, 0.28, 0.0), 30.0),
        "footF": ((0.10, 0.13, 0.55), (0.09, 0.05, 0.03), 26.0),
        "ankleL": ((-0.42, 0.42, 0.52), (-0.085, 0.17, 0.0), 26.0),
        "footFL": ((-0.10, 0.13, 0.55), (-0.09, 0.05, 0.03), 26.0),
        "legL": ((-0.95, 0.62, 0.55), (-0.06, 0.45, 0.0), 30.0),
    },
    "top": {
        "torsoF": ((0.0, 1.15, 1.55), (0.0, 1.02, 0.0), 26.0),
        "torso3Q": ((0.85, 1.20, 1.30), (0.0, 1.05, 0.0), 26.0),
        "torsoL": ((-0.90, 1.10, 0.55), (-0.05, 1.05, 0.0), 26.0),
        "hipF": ((0.0, 0.90, 1.05), (0.0, 0.86, 0.0), 26.0),
    },
}


# ================================================================ 基础
def r(x, nd=4):
    try:
        return round(float(x), nd)
    except (TypeError, ValueError):
        return None


def load_mesh(path):
    d = np.load(path, allow_pickle=True)
    pos = np.asarray(d["positions"] if "positions" in d.files else d["pos"], np.float64)
    uv = np.asarray(d["uv0"] if "uv0" in d.files else d["uv"], np.float64)
    t = np.asarray(d["triangles"] if "triangles" in d.files else d["tri"], np.int64)
    tex = np.asarray(d["tex"], np.uint8) if "tex" in d.files else None
    return dict(pos=pos, uv=uv, tri=t.reshape(-1, 3), tex=tex)


def rv(v, nd=5):
    """向量 → 可 JSON 化的圆整列表（r() 只吃标量）。"""
    try:
        return [round(float(x), nd) for x in np.asarray(v).reshape(-1)]
    except (TypeError, ValueError):
        return None


def weld(pos, tol=WELD_TOL):
    """按位置焊接（真正的距离聚类，不是取整分桶）：返回 (gid[每顶点], centers[每组])."""
    from scipy.spatial import cKDTree
    pos = np.asarray(pos, np.float64)
    n = len(pos)
    par = np.arange(n)

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    if n > 1:
        pr = cKDTree(pos).query_pairs(r=float(tol), output_type="ndarray")
        for a, b in pr:
            ra, rb = find(int(a)), find(int(b))
            if ra != rb:
                par[ra] = rb
    root = np.array([find(i) for i in range(n)], np.int64)
    _u, gid = np.unique(root, return_inverse=True)
    gid = gid.reshape(-1).astype(np.int64)
    ng = int(gid.max()) + 1 if n else 0
    centers = np.zeros((ng, 3))
    cnt = np.bincount(gid, minlength=ng)
    np.add.at(centers, gid, pos)
    centers /= np.maximum(cnt, 1)[:, None]
    return gid, centers


def uv_keys(uv, digits=4):
    q = np.round(uv * (10 ** digits)).astype(np.int64)
    return [tuple(int(v) for v in row) for row in q]


def uv_pairs(S_uv, P_uv, digits=4):
    """UV 键 1:1 配对（同键多顶点时取全组合，交由调用方按组投票）。"""
    ks, kp = uv_keys(S_uv, digits), uv_keys(P_uv, digits)
    ms, mp = defaultdict(list), defaultdict(list)
    for i, k in enumerate(ks):
        ms[k].append(i)
    for i, k in enumerate(kp):
        mp[k].append(i)
    si, pi = [], []
    for k, a in ms.items():
        b = mp.get(k)
        if not b:
            continue
        for x in a:
            for y in b:
                si.append(x)
                pi.append(y)
    return np.asarray(si, np.int64), np.asarray(pi, np.int64)


def tri_components(nv, T):
    """按共享顶点求连通件（T 已是 gid 归一化后、已剔除退化三角）。
    只统计**被三角引用**的顶点（孤立顶点不算连通件）。"""
    par = np.arange(nv, dtype=np.int64)

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            par[rb] = ra

    for t in T:
        union(int(t[0]), int(t[1]))
        union(int(t[1]), int(t[2]))
    used = np.unique(T) if len(T) else np.zeros(0, np.int64)
    if len(used) == 0:
        return [], np.full(nv, -1, np.int64)
    comp = np.array([find(i) for i in range(nv)], np.int64)
    roots, lab = np.unique(comp[used], return_inverse=True)
    lab_full = np.full(nv, -1, np.int64)
    lab_full[used] = lab
    out = []
    for cid in range(len(roots)):
        vs = used[lab == cid]
        tris = np.where(lab_full[T[:, 0]] == cid)[0]
        out.append(dict(id=cid, verts=vs, tris=tris))
    out.sort(key=lambda c: -len(c["verts"]))
    for i, c in enumerate(out):
        c["rank"] = i
    return out, lab_full


def mesh_components(pos, tri):
    """← 焊接 + 连通件（返回 group 级连通件与 顶点→group 映射）。"""
    gid, ctr = weld(pos, WELD_TOL)
    Tg = gid[tri]
    ok = (Tg[:, 0] != Tg[:, 1]) & (Tg[:, 1] != Tg[:, 2]) & (Tg[:, 2] != Tg[:, 0])
    Tg = Tg[ok]
    comps, lab = tri_components(len(ctr), Tg)
    for c in comps:
        c["pos"] = ctr[c["verts"]]
    # cid2comp：lab（= tri_components 的 cid）与 comps（= 按顶点数排序后的 rank 序）不是同一个编号，
    # 任何「用 lab 取 comps」的地方都必须走这张表，否则取到的是别的件（仪器 bug，本轮修）。
    cid2comp = {int(c["id"]): c for c in comps}
    return dict(gid=gid, ctr=ctr, Tg=Tg, comps=comps, cid2comp=cid2comp, lab=lab, tri=tri,
                pos=pos)


def spatial_group_map(Sg_ctr, P_ctr, tol=0.003):
    """源 group → 产物 group：已配准空间下的**唯一最近邻**映射（比 UV 键稳）。
    UV 键在产物里往往一键多顶点（6209 配对 / 2781 顶点），投票会造出假分裂。"""
    from scipy.spatial import cKDTree
    if len(Sg_ctr) == 0 or len(P_ctr) == 0:
        return {}, np.zeros(0)
    dd, ii = cKDTree(P_ctr).query(Sg_ctr, k=1)
    ok = dd <= tol
    m = {int(k): int(v) for k, v, o in zip(range(len(Sg_ctr)), ii, ok) if o}
    return m, dd


def group_vote(si, pi, gidS, gidP):
    """源 group → 产物 group 投票表（注入自测用；真实跑用 group_map_uv_spatial）。"""
    vote = defaultdict(Counter)
    for a, b in zip(si, pi):
        vote[int(gidS[a])][int(gidP[b])] += 1
    return {k: v.most_common(1)[0][0] for k, v in vote.items()}


def group_map_uv_spatial(si, pi, gidS, gidP, Sg_ctr, P_ctr):
    cand = defaultdict(set)
    for a, b in zip(si, pi):
        cand[int(gidS[a])].add(int(gidP[b]))
    out = {}
    for g, cs in cand.items():
        if len(cs) == 1:
            out[int(g)] = int(next(iter(cs)))
            continue
        d = [np.linalg.norm(Sg_ctr[g] - P_ctr[c]) for c in cs]
        out[int(g)] = int(list(cs)[int(np.argmin(d))])
    return out


def group_vote_majority(si, pi, gidS, gidP):
    """源 group → 产物 group 投票表。"""
    vote = defaultdict(Counter)
    for a, b in zip(si, pi):
        vote[int(gidS[a])][int(gidP[b])] += 1
    return {k: v.most_common(1)[0][0] for k, v in vote.items()}


def register(S_pos, P_pos, si, pi):
    s, R, t, mask = cod.fit_similarity(S_pos[si], P_pos[pi])
    Sg = (s * (R @ S_pos.T)).T + t
    return dict(s=float(s), R=R, t=t, Sg=Sg, fit_inliers=int(mask.sum()), fit_n=int(len(si)))


def vertex_corr(S_pos, S_uv, P_pos, P_uv, digits=4, uv_tol=1.0e-3, weld_tol=WELD_TOL,
                icp_iter=3):
    """源↔产物 **逐顶点**对应（H3 口径：焊接组塌缩 + UV 键两段 + 空间就近）。

    与 orig_fidelity.build_correspondence 同族，但只服务 M12/M13/G3：
      1) 严格 UV 键相等（源侧按**焊接组代表**塌缩，同一位置的多份 UV 缝顶点只留一个候选）；
      2) 多候选键：用**已配准**空间（s/R/t）挑最近的候选；
      3) 键没命中的产物顶点：UV 最近邻（≤ uv_tol）补配，候选同样按焊接组去重。
    不做「歧义弃配」（那套口径属于逐点距离量；这层只要拓扑对应）。

    配准初值取严格 1:1 键；1:1 键不足 3 对时先做 icp_iter 轮最近邻 ICP 只为求 s/R/t。
    返回 pp2s（每产物顶点 → 源顶点，−1 = 没配上）、ps2p、Sg（源配准后坐标）与计数。
    """
    from scipy.spatial import cKDTree
    S_pos = np.asarray(S_pos, np.float64)
    P_pos = np.asarray(P_pos, np.float64)
    S_uv = np.asarray(S_uv, np.float64)
    P_uv = np.asarray(P_uv, np.float64)
    ks = np.round(S_uv, digits)
    kp = np.round(P_uv, digits)
    gid_s, _ctr = weld(S_pos, weld_tol)
    rep_s = np.full(len(S_pos), -1, np.int64)
    _first = {}
    for i, g in enumerate(gid_s.tolist()):
        if g not in _first:
            _first[g] = i
        rep_s[i] = _first[g]
    ds, dp = defaultdict(set), defaultdict(list)
    for i in range(len(ks)):
        ds[tuple(ks[i])].add(int(rep_s[i]))
    for i in range(len(kp)):
        dp[tuple(kp[i])].append(i)
    one, multi, miss = [], [], []
    for k, pl in dp.items():
        sl = ds.get(k)
        if not sl:
            miss.extend(pl)
            continue
        sl = sorted(sl)
        if len(pl) == 1 and len(sl) == 1:
            one.append((int(pl[0]), int(sl[0])))
        else:
            multi.append((pl, sl))

    if len(one) >= 3:
        _A = S_pos[[x[1] for x in one]]
        _B = P_pos[[x[0] for x in one]]
        s, R, t, _m = cod.fit_similarity(_A, _B)
        AS = (s * (R @ S_pos.T)).T + t
    else:
        s, R, t = 1.0, np.eye(3), np.zeros(3)
        AS = S_pos.copy()
        for _ in range(int(icp_iter)):
            _d, _i = cKDTree(AS).query(P_pos, k=1)
            s, R, t, _m = cod.fit_similarity(S_pos[np.asarray(_i, np.int64)], P_pos)
            AS = (s * (R @ S_pos.T)).T + t

    pairs = list(one)
    n_multi = 0
    for pl, sl in multi:
        sl_a = np.asarray(sl, np.int64)
        for p in pl:
            d = np.linalg.norm(AS[sl_a] - P_pos[int(p)], axis=1)
            pairs.append((int(p), int(sl_a[int(np.argmin(d))])))
            n_multi += 1
    n_near = 0
    if miss:
        kk = min(32, len(ks))
        stree = cKDTree(ks)
        d_uv, idx_uv = stree.query(P_uv[np.asarray(miss, np.int64)], k=kk)
        d_uv = np.asarray(d_uv, np.float64).reshape(len(miss), kk)
        idx_uv = np.asarray(idx_uv, np.int64).reshape(len(miss), kk)
        for row, p in enumerate(miss):
            best = {}
            for j in range(kk):
                du = float(d_uv[row, j])
                if du > uv_tol:
                    continue
                r0 = int(rep_s[int(idx_uv[row, j])])
                if r0 not in best or du < best[r0]:
                    best[r0] = du
            if not best:
                continue
            r0 = min(best, key=lambda k2: best[k2])
            pairs.append((int(p), int(r0)))
            n_near += 1

    pp2s = np.full(len(P_pos), -1, np.int64)
    ps2p = np.full(len(S_pos), -1, np.int64)
    for p, sv in pairs:
        if pp2s[p] >= 0:
            continue
        pp2s[p] = sv
        if ps2p[sv] < 0:
            ps2p[sv] = p
    m = pp2s >= 0
    if m.sum() >= 3:
        s, R, t, _mk = cod.fit_similarity(S_pos[pp2s[m]], P_pos[m])
    Sg = (s * (R @ S_pos.T)).T + t
    return dict(pp2s=pp2s, ps2p=ps2p, s=float(s), R=R, t=t, Sg=Sg,
                n_exact=len(one), n_multi=int(n_multi), n_near=int(n_near),
                fit_n=int(len(pairs)), pair_prod=int(m.sum()),
                pair_src=int((ps2p >= 0).sum()),
                prod_cover=float(m.sum()) / max(len(P_pos), 1),
                src_cover=float((ps2p >= 0).sum()) / max(len(S_pos), 1),
                uv_tol=uv_tol, digits=digits, weld_tol=weld_tol)


def _group_member_counts(gid, ng):
    return np.bincount(np.asarray(gid, np.int64), minlength=ng)


def _uv_sets(gid, uv, ng, digits=4):
    """每焊接组的 UV 键集合（组签名用）。"""
    out = [set() for _ in range(ng)]
    q = np.round(np.asarray(uv, np.float64), digits)
    for i in range(len(q)):
        out[int(gid[i])].add((float(q[i, 0]), float(q[i, 1])))
    return out


def group_maps(SM, PM, pp2s, S_uv, P_uv, Sg_ctr, digits=4, tol_fb_mm=8.0,
               tol_rev_mm=8.0):
    """**焊接组级映射**（H3）。

    主路：逐顶点对应聚合到组 → 源组 gs 的产物组集合 s2p[gs]（>1 = 分裂候选），
          产物组 gp 的源组集合 p2s[gp]（>1 = 误焊候选）；各自取票数最多者为「主映射」。
    回退：顶点对应没覆盖到的组，用**组签名**（已配准质心距离 + 组内顶点数 + UV 集合 Jaccard）
          在 tol_fb_mm 内挑最近且顶点数相近的组，单列 `fallback` 计数（不参与分裂判决）。

    返回 dict(s2p, s2p_primary, p2s, p2s_primary, fallback_s2p, fallback_p2s, coverage, unmapped)
    """
    from scipy.spatial import cKDTree
    SMg, PMg = int(len(SM["ctr"])), int(len(PM["ctr"]))
    cnt_s = _group_member_counts(SM["gid"], SMg)
    cnt_p = _group_member_counts(PM["gid"], PMg)
    s2p, s2p_cnt, p2s_cnt = defaultdict(set), defaultdict(Counter), defaultdict(Counter)
    for p, s in enumerate(np.asarray(pp2s).tolist()):
        if s < 0:
            continue
        gs, gp = int(SM["gid"][s]), int(PM["gid"][p])
        if SM["lab"][gs] < 0 or PM["lab"][gp] < 0:
            continue
        s2p[gs].add(gp)
        s2p_cnt[gs][gp] += 1
        p2s_cnt[gp][gs] += 1

    def _primary(cnt, ctr_self, ctr_other):
        out = {}
        for g, c in cnt.items():
            top = max(c.values())
            cands = [k for k, v in c.items() if v == top]
            if len(cands) == 1:
                out[int(g)] = int(cands[0])
            else:
                out[int(g)] = int(min(cands, key=lambda k: float(
                    np.linalg.norm(ctr_self[g] - ctr_other[k]))))
        return out

    s2p_primary = _primary(s2p_cnt, Sg_ctr, PM["ctr"])
    p2s_primary = _primary(p2s_cnt, PM["ctr"], Sg_ctr)

    src_live = [g for g in range(SMg) if SM["lab"][g] >= 0]
    prod_live = [g for g in range(PMg) if PM["lab"][g] >= 0]
    unmapped_s = [g for g in src_live if g not in s2p]
    unmapped_p = [g for g in prod_live if g not in p2s_cnt]
    uv_s = _uv_sets(SM["gid"], S_uv, SMg, digits) if unmapped_s else None
    uv_p = _uv_sets(PM["gid"], P_uv, PMg, digits) if unmapped_p else None

    def _fb(gs_list, tree_ctr, ctr_self, ctr_other, cnt_self, cnt_other, uvs, uvo, tol_mm):
        out = {}
        if not gs_list or not len(ctr_other):
            return out
        kq = int(min(8, len(ctr_other)))
        dd, ii = tree_ctr.query(ctr_self[np.asarray(gs_list, np.int64)], k=kq)
        dd = np.asarray(dd, np.float64).reshape(len(gs_list), kq)
        ii = np.asarray(ii, np.int64).reshape(len(gs_list), kq)
        for row, g in enumerate(gs_list):
            best = None
            for j in range(kq):
                gp = int(ii[row, j])
                d = float(dd[row, j])
                if d * 1000.0 > tol_mm:
                    continue
                ns, npp = int(cnt_self[g]), int(cnt_other[gp])
                if abs(ns - npp) > max(1, int(0.3 * ns)):
                    continue
                a, b = uvs[g], uvo[gp]
                jac = (len(a & b) / float(len(a | b))) if (a or b) else 0.0
                score = (d * 1000.0) / max(tol_mm, 1e-9) + (1.0 - jac)
                if best is None or score < best[0]:
                    best = (score, gp, d, jac)
            if best is not None:
                out[int(g)] = dict(prod_group=int(best[1]), dist_mm=round(best[2] * 1000, 3),
                                   uv_jaccard=round(best[3], 4))
        return out

    fb_s = _fb(unmapped_s, cKDTree(PM["ctr"]), Sg_ctr, PM["ctr"], cnt_s, cnt_p,
               uv_s, uv_p if uv_p is not None else _uv_sets(PM["gid"], P_uv, PMg, digits),
               tol_fb_mm)
    fb_p = _fb(unmapped_p, cKDTree(Sg_ctr), PM["ctr"], Sg_ctr, cnt_p, cnt_s,
               uv_p, uv_s if uv_s is not None else _uv_sets(SM["gid"], S_uv, SMg, digits),
               tol_rev_mm)
    still = [g for g in src_live if g not in s2p and g not in fb_s]
    unmapped = []
    for g in still[:64]:
        unmapped.append(dict(src_group=int(g), verts=int(cnt_s[g]),
                             comp=int(SM["lab"][g]),
                             centroid=[round(float(x), 4) for x in Sg_ctr[g]],
                             reason="顶点对应与组签名回退都未命中（UV 键无候选 / 质心 8 mm 内无同规模组）"))
    cov = dict(
        method="焊接组级：逐顶点 UV 键对应聚合到组（主）+ 组签名回退（质心 + 顶点数 + UV 集合 Jaccard）",
        src_groups_total=len(src_live), src_groups_vertex=int(len(s2p)),
        src_groups_fallback=int(len(fb_s)),
        src_groups_unmapped=int(len(still)),
        coverage_vertex=round(float(len(s2p)) / max(len(src_live), 1), 6),
        coverage=round(float(len(s2p) + len(fb_s)) / max(len(src_live), 1), 6),
        prod_groups_total=len(prod_live), prod_groups_vertex=int(len(p2s_cnt)),
        prod_groups_fallback=int(len(fb_p)),
        prod_coverage=round(float(len(p2s_cnt) + len(fb_p)) / max(len(prod_live), 1), 6),
        tol_fb_mm=tol_fb_mm, tol_rev_mm=tol_rev_mm,
        unmapped_components=unmapped,
        unmapped_note="unmapped 组不参与分裂/误焊判决（不知对应 → 不判），逐个列出原因")
    return dict(s2p=dict(s2p), s2p_primary=s2p_primary, p2s=dict(p2s_cnt),
                p2s_primary=p2s_primary, fallback_s2p=fb_s, fallback_p2s=fb_p,
                coverage=cov, unmapped=unmapped)


# ================================================================ M13 连通件分裂
def _min_pair_gap(poslist):
    """多块之间的最小点对距离（真断口宽度）：返回 (d_m, (pA, pB), piece_i, piece_j)."""
    from scipy.spatial import cKDTree
    best = None
    for i in range(len(poslist)):
        A = poslist[i]
        if len(A) == 0:
            continue
        tt = cKDTree(A)
        for j in range(len(poslist)):
            if i == j or len(poslist[j]) == 0:
                continue
            B = poslist[j]
            dd, ii = tt.query(B, k=1)
            k = int(np.argmin(dd))
            if best is None or dd[k] < best[0]:
                best = (float(dd[k]), (B[k], A[ii[k]]), i, j)
    return best


def component_map(SM, PM, gmap, gap_tol_mm=0.5, gmap_sets=None):
    """源件 → 产物件（>1 件 = 分裂）；反向 >1 源件 = 误焊。

    gmap_sets：源焊接组 → 产物焊接组**集合**（H3 主力口径；一个源组对应多个产物组 = 该处被拉开）。
    gmap：源组 → 产物组主映射（反向误焊用；gmap_sets 缺省时也当单元素集合用）。
    件编号一律走 cid2comp 查表（lab 是 cid，comps 是 rank 序，不能直接下标）。
    """
    if gmap_sets is None:
        gmap_sets = {int(k): {int(v)} for k, v in gmap.items()}
    pc_of_src = defaultdict(set)
    src_of_pc = defaultdict(set)
    for gs, gps in gmap_sets.items():
        gs = int(gs)
        if SM["lab"][gs] < 0:
            continue
        sc = int(SM["lab"][gs])
        for gp in gps:
            pc = int(PM["lab"][int(gp)])
            if pc < 0:
                continue
            pc_of_src[sc].add(pc)
            src_of_pc[pc].add(sc)
    for gs, gp in gmap.items():
        gs, gp = int(gs), int(gp)
        if SM["lab"][gs] < 0 or PM["lab"][gp] < 0:
            continue
        src_of_pc[int(PM["lab"][gp])].add(int(SM["lab"][gs]))

    def _comp(M, cid):
        c = M.get("cid2comp", {}).get(int(cid))
        return c if c is not None else dict(verts=np.zeros(0, np.int64), pos=np.zeros((0, 3)))

    splits, merges = [], []
    for sc, pcs in sorted(pc_of_src.items()):
        if len(pcs) > 1:
            pcs_sorted = sorted(pcs, key=lambda c: -len(_comp(PM, c)["verts"]))
            poslist = [_comp(PM, c)["pos"] for c in pcs_sorted]
            b = _min_pair_gap(poslist)
            gap = None
            if b is not None:
                gap = dict(d_mm=r(b[0] * 1000, 3), at_prod=rv(b[1][0]), at_other=rv(b[1][1]),
                           pair=[int(pcs_sorted[b[2]]), int(pcs_sorted[b[3]])])
            sc_c = _comp(SM, sc)
            splits.append(dict(src_piece=int(_comp(SM, sc).get("rank", sc)),
                               src_cid=int(sc),
                               src_verts=int(len(sc_c["verts"])),
                               prod_pieces=[int(x) for x in pcs_sorted],
                               prod_piece_verts=[int(len(_comp(PM, x)["verts"]))
                                                 for x in pcs_sorted],
                               gap=gap))
    for pc, scs in sorted(src_of_pc.items()):
        if len(scs) > 1:
            scs_sorted = sorted(scs, key=lambda c: -len(_comp(SM, c)["verts"]))
            poslist = [_comp(SM, c)["pos"] for c in scs_sorted]
            b = _min_pair_gap(poslist)
            gap = None
            if b is not None:
                gap = dict(d_mm=r(b[0] * 1000, 3), at_src=rv(b[1][0]), at_other=rv(b[1][1]),
                           pair=[int(scs_sorted[b[2]]), int(scs_sorted[b[3]])])
            merges.append(dict(prod_piece=int(_comp(PM, pc).get("rank", pc)), prod_cid=int(pc),
                               prod_verts=int(len(_comp(PM, pc)["verts"])),
                               src_pieces=[int(x) for x in scs_sorted],
                               src_piece_verts=[int(len(_comp(SM, x)["verts"]))
                                                for x in scs_sorted],
                               gap=gap))
    return dict(
        src_pieces=int(len(SM["comps"])), prod_pieces=int(len(PM["comps"])),
        src_group_matched=int(len(gmap_sets)), src_group_total=int(len(SM["ctr"])),
        prod_group_total=int(len(PM["ctr"])),
        gap_tol_mm=gap_tol_mm,
        split=[s for s in splits if s["src_verts"] >= 8
               and s["gap"] and s["gap"]["d_mm"] >= gap_tol_mm],
        split_subtol=[s for s in splits if s["src_verts"] >= 8
                      and (s["gap"] is None or s["gap"]["d_mm"] < gap_tol_mm)],
        split_all_count=len(splits),
        merge=[m for m in merges if m["prod_verts"] >= 8
               and m["gap"] and m["gap"]["d_mm"] >= gap_tol_mm],
        merge_subtol=[m for m in merges if m["prod_verts"] >= 8
                      and (m["gap"] is None or m["gap"]["d_mm"] < gap_tol_mm)],
        merge_all_count=len(merges),
    )


# ================================================================ G3 折痕链
def edge_map(T):
    d = defaultdict(list)
    for ti, t in enumerate(T):
        a, b, c = int(t[0]), int(t[1]), int(t[2])
        for u, v in ((a, b), (b, c), (c, a)):
            d[(min(u, v), max(u, v))].append(ti)
    return d


def edge_angles(Vg, Tg, em, min_len=0.0):
    """Vg = **按 group 索引**的顶点坐标（焊接质心），Tg = group 级三角。"""
    n = fg.tri_normals(Vg, Tg)
    out = {}
    for (a, b), ts in em.items():
        if len(ts) != 2:
            continue
        nn = n[ts[0]] @ n[ts[1]]
        ang = float(np.degrees(np.arccos(np.clip(nn, -1.0, 1.0))))
        L = float(np.linalg.norm(Vg[b] - Vg[a]))
        if L < min_len:
            continue
        out[(a, b)] = (ang, L)
    return out


def crease_report(SM, Vsg, PM, Vpg, smap_p2s, deg=60.0, min_chain_mm=1.0):
    """产物内部边夹角 − 源同边夹角 → 折痕链。Vsg/Vpg 为 group 级坐标。"""
    emP = edge_map(PM["Tg"])
    angP = edge_angles(Vpg, PM["Tg"], emP)
    emS = edge_map(SM["Tg"])
    angS = edge_angles(Vsg, SM["Tg"], emS)
    rows = []
    for (a, b), (ap, L) in angP.items():
        # 产物 group 顶点 → 源 group（smap_p2s: prod group -> src group）
        sa = smap_p2s.get(int(a))
        sb = smap_p2s.get(int(b))
        if sa is None or sb is None:
            continue
        key = (min(int(sa), int(sb)), max(int(sa), int(sb)))
        got = angS.get(key)
        if got is None:
            continue
        rows.append(((a, b), ap, got[0], ap - got[0], L))
    rows.sort(key=lambda x: -x[3])
    sel = [x for x in rows if x[3] > deg]
    # 链化：按共顶点连成折痕链
    chains = []
    if sel:
        adj = defaultdict(list)
        idx = {}
        for i, (e, ap, asg, dl, L) in enumerate(sel):
            idx[e] = i
            adj[e[0]].append(e)
            adj[e[1]].append(e)
        seen = set()
        for e in idx:
            if e in seen:
                continue
            stack = [e]
            comp = []
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                comp.append(cur)
                for v in cur:
                    for nx in adj[v]:
                        if nx not in seen:
                            stack.append(nx)
            L = sum(x[4] for x in sel if x[0] in comp)
            at = np.mean([Vpg[list(c)].mean(0) for c in comp], axis=0)
            mx = max([x[3] for x in sel if x[0] in comp])
            chains.append(dict(edges=int(len(comp)), length_mm=r(L * 1000, 3),
                               max_delta_deg=r(mx, 2), at=rv(at),
                               region=cod.region_of(at)))
        chains.sort(key=lambda c: -c["length_mm"])
    keep = [c for c in chains if c["length_mm"] >= min_chain_mm]
    def _at(x):
        return Vpg[list(x[0])].mean(0)
    return dict(deg_thr=deg, edges_over=int(len(sel)),
                chain_count=int(len(keep)),
                total_length_mm=r(sum(c["length_mm"] for c in keep), 3),
                longest=keep[:8],
                top_edges=[dict(edge=[int(x[0][0]), int(x[0][1])], prod_deg=r(x[1], 2),
                                src_deg=r(x[2], 2), delta_deg=r(x[3], 2),
                                len_mm=r(x[4] * 1000, 3),
                                at=rv(_at(x)), region=cod.region_of(_at(x)))
                           for x in rows[:10]])


# ================================================================ M12 可见裂痕
def _comp_sum(mask, maxw=None, min_area=6):
    comps, _lab = ccv.components(mask)
    return [c for c in comps if c["area"] >= min_area and (maxw is None or c["minor"] <= maxw)]


def crack_metrics(im, flat=False, excl_rim=2):
    """裂痕读数。im = (H,W,3) ndarray（cloth_crack_view 吃 ndarray，不吃 PIL）。

    三个口径都存：
      raw  = 原判据直出（含轮廓 1–2 px 的亮边/暗边，会被轮廓差异污染）
      c_*  = thin_mask / dark_blocks 只在**衣身内部**计数
      bg_* = thin_bg（背景色判据）同样只在内部计数；hole_* = 内部背景洞
    （轮廓暗边会被 thin_mask 当成暗细线，所以门禁只用内部口径）
    """
    im = np.asarray(im)
    holes, garment, _bg = ccv.interior_bg(im, tol=12.0)
    core = ccv.erode(garment, excl_rim) if excl_rim > 0 else garment
    out = {}
    m_thin, _c, thin = ccv.thin_mask(im)
    _mb, _cb, big = ccv.dark_blocks(im)
    out["px_thin"] = int(sum(c["area"] for c in thin))
    out["n_comp_thin"] = int(len(thin))
    out["len_thin_px"] = int(sum(c["longest"] for c in thin))
    out["px_block"] = int(sum(c["area"] for c in big))
    out["n_comp_block"] = int(len(big))
    out["block_largest"] = int(max([c["area"] for c in big], default=0))
    ct = _comp_sum(m_thin & core, maxw=3.0)
    cb = _comp_sum(_mb & core, maxw=None)
    out["c_px_thin"] = int(sum(c["area"] for c in ct))
    out["c_n_comp_thin"] = int(len(ct))
    out["c_len_thin_px"] = int(sum(c["longest"] for c in ct))
    out["c_px_block"] = int(sum(c["area"] for c in cb))
    out["c_block_largest"] = int(max([c["area"] for c in cb], default=0))
    raw = ccv.thin_bg(im, tol=12.0, k=2)
    thinb = _comp_sum(raw & core, maxw=3.0)
    out["bg_thin_px"] = int(sum(c["area"] for c in thinb))
    out["n_comp_bg"] = int(len(thinb))
    out["len_bg_px"] = int(sum(c["longest"] for c in thinb))
    if flat:
        out["hole_px"] = int((holes & core).sum())
        out["hole_px_raw"] = int(holes.sum())
    return out


def render_mesh(V, T, UV, atlas, cam, size, col=(190, 190, 190)):
    eye, target, fov = cam
    piece = [(V, T, (UV if atlas is not None else None),
              (np.array(col, float) if atlas is None else None), None)]
    return np.ascontiguousarray(
        tr.render(piece, np.asarray(eye, float), np.asarray(target, float), float(fov),
                  size, size, atlas=atlas)[:, :, :3].astype(np.uint8))


def m12_views(Sg, S_T, S_UV, P_pos, P_T, P_UV, atlas_s, atlas_p, views, size, out_dir,
              tag="m12", save=True):
    rep = {}
    for v in views:
        if v not in CAMERAS_GROUP:
            rep[v] = dict(error="无该视角相机")
            continue
        cam = CAMERAS_GROUP[v]
        row = {}
        for mode in ("flat", "tex"):
            a = render_mesh(Sg, S_T, S_UV, None if mode == "flat" else atlas_s, cam, size)
            b = render_mesh(P_pos, P_T, P_UV, None if mode == "flat" else atlas_p, cam, size)
            ma, mb = crack_metrics(a, flat=(mode == "flat")), crack_metrics(b, flat=(mode == "flat"))
            dl = {k: int(mb[k] - ma[k]) for k in ma}
            row[mode] = dict(src=ma, prod=mb, delta=dl)
            if save:
                Image.fromarray(a).save(os.path.join(out_dir, "%s_%s_%s_src.png" % (tag, mode, v)))
                Image.fromarray(b).save(os.path.join(out_dir, "%s_%s_%s_prod.png" % (tag, mode, v)))
        row["flat_delta_px"] = int(row["flat"]["delta"]["bg_thin_px"] +
                                   row["flat"]["delta"]["hole_px"])
        row["tex_delta_px"] = int(row["tex"]["delta"]["c_px_thin"] +
                                  row["tex"]["delta"]["c_px_block"])
        row["tex_delta_px_raw"] = int(row["tex"]["delta"]["px_thin"] +
                                      row["tex"]["delta"]["px_block"])
        rep[v] = row
    return rep


# ================================================================ 注入标定
def calib_m12(out_dir=None):
    """在干净平面上注入已知宽 1/2/3 px、长 50/200 px 的暗线 + 已知面积暗块，
    验检出量与解析量对得上；同时验「源自身暗图案不算增量」。"""
    W = H = 400
    base = np.full((H, W, 3), 190, np.uint8)
    rows = []
    for w in (1, 2, 3):
        for L in (50, 200):
            im = base.copy()
            pil = Image.fromarray(im)
            d = ImageDraw.Draw(pil)
            d.line([(60, 200), (60 + L, 200)], fill=(40, 40, 40), width=w)
            im = np.asarray(pil)
            m = crack_metrics(im, flat=True)
            rows.append(dict(w=w, L=L, analytic_px=w * L, px_thin=m["px_thin"],
                             n_comp_thin=m["n_comp_thin"], len_thin_px=m["len_thin_px"],
                             bg_thin_px=m["bg_thin_px"]))
    blocks = []
    for (bw, bh) in ((4, 5), (5, 6), (10, 10), (14, 14)):
        im = base.copy()
        pil = Image.fromarray(im)
        ImageDraw.Draw(pil).rectangle([100, 100, 100 + bw - 1, 100 + bh - 1], fill=(40, 40, 40))
        m = crack_metrics(np.asarray(pil))
        blocks.append(dict(w=bw, h=bh, analytic_px=bw * bh, px_block=m["px_block"],
                           n_comp_block=m["n_comp_block"], block_largest=m["block_largest"]))
    # flat 通道（背景色判据）注入：白画布 + 灰布面，在灰面上开**白缝**，thin_bg 应逐位对上
    flat_base = np.full((H, W, 3), 255, np.uint8)
    flat_base[40:360, 40:360] = 190
    flat_rows = []
    for w in (1, 2, 3):
        for L in (50, 200):
            im = flat_base.copy()
            pil = Image.fromarray(im)
            ImageDraw.Draw(pil).line([(300, 60), (300, 60 + L)], fill=(255, 255, 255), width=w)
            m = crack_metrics(np.asarray(pil), flat=True)
            flat_rows.append(dict(w=w, L=L, analytic_px=w * L, bg_thin_px=m["bg_thin_px"],
                                  n_comp_bg=m["n_comp_bg"], len_bg_px=m["len_bg_px"],
                                  hole_px=m["hole_px"]))
    m0 = crack_metrics(flat_base, flat=True)
    flat_clean = dict(bg_thin_px=m0["bg_thin_px"], n_comp_bg=m0["n_comp_bg"],
                      len_bg_px=m0["len_bg_px"], hole_px=m0["hole_px"])
    # 「源自身暗图案不算增量」：同一张图自比，增量必须恒为 0
    img2 = np.asarray(Image.open(os.path.join(out_dir, "m12_tex_%s_src.png" % FIRST_VIEW))) \
        if out_dir and os.path.exists(os.path.join(out_dir, "m12_tex_%s_src.png" % FIRST_VIEW)) \
        else base
    a, b = crack_metrics(img2, flat=True), crack_metrics(img2, flat=True)
    self_delta = {k: int(b[k] - a[k]) for k in a}
    thin_ok = [x for x in rows if x["px_thin"] > 0 and
               abs(x["len_thin_px"] - x["L"]) <= max(2, 0.05 * x["L"])]
    blk_ok = [x for x in blocks if x["px_block"] > 0 and
              abs(x["block_largest"] - x["analytic_px"]) <= max(4, 0.10 * x["analytic_px"])]
    mcd_thin = min([x["analytic_px"] for x in thin_ok], default=None)
    mcd_block = min([x["analytic_px"] for x in blk_ok], default=None)
    flat_ok = [x for x in flat_rows if x["bg_thin_px"] > 0 and
               abs(x["len_bg_px"] - x["L"]) <= max(2, 0.05 * x["L"])]
    return dict(lines=rows, blocks=blocks, flat_lines=flat_rows, flat_clean=flat_clean,
                self_delta_zero=bool(all(v == 0 for v in self_delta.values())),
                self_delta=self_delta, thin_resolved=int(len(thin_ok)), block_resolved=int(len(blk_ok)),
                flat_resolved=int(len(flat_ok)),
                mcd_thin_px=mcd_thin, mcd_block_px=mcd_block,
                mcd_flat_px=min([x["analytic_px"] for x in flat_ok], default=None))


def calib_m13():
    """A：产物一件被切断 → 应报 1 次分裂、断口 ≈ 切断带宽；
    B：源两件被焊到一件 → 应报 1 次误焊；
    C：自比（源=产物）→ split/merge 必须全 0（覆盖抬高后不得引假分裂）。
    三例全部走**新映射链路**（vertex_corr → group_maps → component_map）。"""
    # 合成：两个 21x21 网格块
    def grid(n=21, step=0.005, x0=0.0):
        xs = np.arange(n) * step + x0
        P = np.array([[x, 0.0, z] for z in xs for x in xs], float)
        T = []
        for j in range(n - 1):
            for i in range(n - 1):
                a = j * n + i
                T.append([a, a + 1, a + n + 1])
                T.append([a, a + n + 1, a + n])
        return P, np.array(T, np.int64)

    def _map(S_pos, S_uv, S_T, P_pos, P_uv, P_T):
        SM = mesh_components(S_pos, S_T)
        PM = mesh_components(P_pos, P_T)
        c = vertex_corr(S_pos, S_uv, P_pos, P_uv, digits=4)
        gm = group_maps(SM, PM, c["pp2s"], S_uv, P_uv, c["Sg"], digits=4)
        out = component_map(SM, PM, gm["s2p_primary"], gmap_sets=gm["s2p"])
        out["_cov"] = gm["coverage"]
        return out

    P, T = grid()
    uv = np.stack([P[:, 0] / 0.1 + 0.5, P[:, 2] / 0.1], axis=1)
    # A: 产物切掉 z∈[0.048,0.052] 的三角 → 两件
    cen = P[T].mean(1)
    keep = ~((cen[:, 2] > 0.0455) & (cen[:, 2] < 0.0545))
    a = _map(P, uv, T, P, uv, T[keep])
    # C: 自比
    c_self = _map(P, uv, T, P, uv, T)
    # B: 源两件被焊接（复制一份并平移到旁边 + 桥接三角）
    P2, T2 = grid(n=11, step=0.005, x0=0.12)
    Pd = np.vstack([P, P2])
    Td = np.vstack([T, T2 + len(P)])
    # 桥接：把两块最近的两条边各加一个三角 → 合成一件
    from scipy.spatial import cKDTree
    Aii = np.arange(len(P))
    Bii = np.arange(len(P2)) + len(P)
    dd, jj = cKDTree(P[Aii]).query(P2, k=1)
    k = int(np.argmin(dd))
    br = [[Aii[jj[k]], Bii[k], Bii[(k + 1) % len(P2)]],
          [Aii[jj[k]], Bii[(k + 1) % len(P2)], Aii[jj[(k + 1) % len(P2)]]]]
    Tdw = np.vstack([Td, np.array(br, np.int64)])
    uv2 = np.vstack([uv, uv[:len(P2)]])
    b = _map(Pd, uv2, Td, Pd, uv2, Tdw)
    return dict(
        A_prod_cut=dict(split_count=len(a["split"]), merge_count=len(a["merge"]),
                        gap_mm=(a["split"][0]["gap"]["d_mm"] if a["split"] else None),
                        cut_band_mm=9.0,
                        src_pieces=a["src_pieces"], prod_pieces=a["prod_pieces"],
                        coverage=a["_cov"]["coverage"]),
        B_src_weld=dict(split_count=len(b["split"]), merge_count=len(b["merge"]),
                        src_pieces=b["src_pieces"], prod_pieces=b["prod_pieces"],
                        coverage=b["_cov"]["coverage"]),
        C_self=dict(split_count=len(c_self["split"]), merge_count=len(c_self["merge"]),
                    split_subtol=len(c_self["split_subtol"]),
                    coverage=c_self["_cov"]["coverage"]),
    )


def calib_g3():
    """合成平板沿直线折 θ：折痕链长应 ≈ 折线长、链上最大夹角应 ≈ θ。
    网格间距故意做微小不规则：折叠后坐标不与另一侧网格顶点重合（否则按位置焊接会把顶点并掉）。"""
    n = 31
    steps = np.array([0.005 * (1.0 + 0.08 * np.sin(i * 1.7)) for i in range(n - 1)])
    xs = np.concatenate([[0.0], np.cumsum(steps)])
    L = float(xs[-1])
    fold_i = n // 2
    fold_x = float(xs[fold_i])
    P = np.array([[x, 0.0, z] for z in xs for x in xs], float)
    T = []
    for j in range(n - 1):
        for i in range(n - 1):
            a = j * n + i
            T.append([a, a + 1, a + n + 1])
            T.append([a, a + n + 1, a + n])
    T = np.array(T, np.int64)
    uv = np.stack([P[:, 0] / 0.2 + 0.5, P[:, 2] / 0.2], axis=1)
    si, pi = uv_pairs(uv, uv, digits=4)
    SM = mesh_components(P, T)
    rows = []
    for deg in (20.0, 40.0, 60.0, 80.0, 120.0):
        th = np.radians(deg)
        Pf = P.copy()
        sel = Pf[:, 0] > fold_x
        dx = Pf[sel, 0] - fold_x
        Pf[sel, 0] = fold_x + dx * np.cos(th)
        Pf[sel, 1] = dx * np.sin(th)
        PM = mesh_components(Pf, T)
        # 注意：焊接组编号随坐标重排，源/产物必须各自取 gid 再投票（不能用同一侧）
        gmap = group_vote(si, pi, SM["gid"], PM["gid"])
        smap = {int(v): int(k) for k, v in gmap.items()}
        c = crease_report(SM, SM["ctr"], PM, PM["ctr"], smap, deg=10.0, min_chain_mm=0.0)
        rows.append(dict(inject_deg=deg, chain_len_mm=c["total_length_mm"],
                         line_len_mm=r(L * 1000, 2),
                         max_delta_deg=(c["top_edges"][0]["delta_deg"] if c["top_edges"] else None),
                         n_chain=c["chain_count"]))
    ok = [x for x in rows
          if x["chain_len_mm"] and abs(x["chain_len_mm"] - x["line_len_mm"]) <=
          0.15 * x["line_len_mm"] and x["max_delta_deg"] is not None and
          abs(x["max_delta_deg"] - x["inject_deg"]) <= 0.15 * x["inject_deg"] + 2.0]
    return dict(rows=rows, resolved=int(len(ok)),
                mcd_deg=min([x["inject_deg"] for x in ok], default=None))


def calib_layer(size=320):
    """注入验证（A 的证据合并）：两个**纯病例**，验 layer 判定的方向性。

    G  纯内部折叠：源 = 平板；产物 = 同一平板沿 y 折成三角波（**外边界顶点不动 ⇒ 轮廓不变、
       flatΔ≈0**），折角 106°/条 ⇒ G3 折痕链远越线。旧口径（只比 flat/tex 增量）会把这个件
       判成「无缺陷」或「贴图层」；新规则必须判出 geometry。
    T  纯贴图篡改：几何**逐位相同**（同一数组），只在产物图集上画暗细线 ⇒ flatΔ 恒 0、
       M13/G3 全 0，只有 tex 增量越线 ⇒ layer 必须**只有** texture。
    两例都**不注入** M9/M4 证据（run_mesh 自己算），避免造假数。
    """
    out = os.path.join(REPO, "out", "scratch", "fid_layer", "inject")
    os.makedirs(out, exist_ok=True)
    nx, ny = 113, 85
    x0, x1, y0, y1 = -0.28, 0.28, 0.85, 1.27
    xs = np.linspace(x0, x1, nx)
    ys = np.linspace(y0, y1, ny)
    P = np.array([[x, y, 0.0] for y in ys for x in xs], np.float64)
    T = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            T.append([a, a + 1, a + nx + 1])
            T.append([a, a + nx + 1, a + nx])
    T = np.array(T, np.int64)
    uv = np.stack([(P[:, 0] - x0) / (x1 - x0) * 0.84 + 0.08,
                   (P[:, 1] - y0) / (y1 - y0) * 0.84 + 0.08], axis=1)
    # 三角波：周期取整数倍行距（crest 落在网格行上，折角不被离散化抹平）
    A = 0.02
    period = 12.0 * (y1 - y0) / (ny - 1)
    tt = (P[:, 1] - y0) / period
    tri = 2.0 * np.abs(tt - np.floor(tt + 0.5))
    Pf = P.copy()
    Pf[:, 2] = A * (tri - 0.5)
    edge = (np.isclose(P[:, 0], x0) | np.isclose(P[:, 0], x1) |
            np.isclose(P[:, 1], y0) | np.isclose(P[:, 1], y1))
    Pf[edge, 2] = 0.0

    atlas0 = np.full((512, 512, 3), 190, np.uint8)
    pil = Image.fromarray(atlas0.copy())
    d = ImageDraw.Draw(pil)
    for u in (0.30, 0.50, 0.70):
        d.line([(int(u * 512), int(0.20 * 512)), (int(u * 512), int(0.80 * 512))],
               fill=(40, 40, 40), width=4)
    atl = np.asarray(pil)

    repG = run_mesh(P, uv, T, atlas0, Pf, uv, T, atlas0, os.path.join(out, "G"),
                    "torsoF", size=size, name="inject_fold", group="top",
                    do_calib=True, save_png=False)
    repT = run_mesh(P, uv, T, atlas0, P, uv, T, atl, os.path.join(out, "T"),
                    "torsoF", size=size, name="inject_tex", group="top",
                    do_calib=True, save_png=False)

    def _sum(r):
        g = r["gate"]
        rows = [v for v in r["M12"]["tpose"].values()
                if isinstance(v, dict) and "tex" in v]
        return dict(layer=g["layer"], layer_text=g["layer_text"],
                    flat_delta_px=max([v["flat_delta_px"] for v in rows] or [None]),
                    tex_thin_delta_px=max([v["tex"]["delta"]["c_px_thin"] for v in rows] or [None]),
                    tex_block_delta_px=max([v["tex"]["delta"]["c_px_block"] for v in rows] or [None]),
                    split=len(r["M13"]["split"]), merge=len(r["M13"]["merge"]),
                    crease_mm=r["G3"]["total_length_mm"],
                    crease_chains=r["G3"]["chain_count"],
                    silhouette_note=("外边界顶点 z 固定为 0 ⇒ 轮廓不变" if r is repG
                                     else "与源同一数组 ⇒ 几何逐位相同"),
                    triggered=[e["evidence"] for e in g["evidence_triggered"]],
                    thr=dict(flat=g["thresholds"]["tear_flat_delta_px"],
                             thin=g["thresholds"]["tear_thin_delta_px"],
                             block=g["thresholds"]["tear_block_delta_px"],
                             crease=g["thresholds"]["crease_new_length_mm"]))

    res = dict(G_fold=_sum(repG), T_tex=_sum(repT))
    res["G_fold"]["expect"] = "layer 必须含 geometry（轮廓不变也必须判几何）"
    res["T_tex"]["expect"] = "layer 必须只有 texture，且 flatΔ=0"
    okG = ("geometry" in res["G_fold"]["layer"]
           and res["G_fold"]["flat_delta_px"] <= res["G_fold"]["thr"]["flat"]
           and res["G_fold"]["split"] == 0)
    okT = (res["T_tex"]["layer"] == ["texture"]
           and res["T_tex"]["flat_delta_px"] == 0
           and res["T_tex"]["split"] == 0 and res["T_tex"]["crease_mm"] == 0)
    res["G_fold_ok"] = bool(okG)
    res["T_tex_ok"] = bool(okT)
    res["ok"] = bool(okG and okT)
    return res


# ================================================================ 主体
def run_mesh(S_pos, S_uv, S_tri, atlas_s, P_pos, P_uv, P_tri, atlas_p, out_dir,
             views, size=760, name="", group=None, pp2s=None, gap_tol_mm=0.5,
             crease_deg=60.0, min_chain_mm=1.0, uv_digits=4, map_tol_mm=3.0,
             do_calib=True, save_png=True, legacy_cover=True):
    """三层读数主体（不读文件，供 orig_fidelity 直接调用）。
    pp2s：外部已算好的逐顶点对应（如 orig_fidelity 的 M0 结果）；不给则本模块自己建。"""
    os.makedirs(out_dir, exist_ok=True)
    S_pos = np.asarray(S_pos, np.float64)
    S_uv = np.asarray(S_uv, np.float64)
    S_tri = np.asarray(S_tri, np.int64).reshape(-1, 3)
    P_pos = np.asarray(P_pos, np.float64)
    P_uv = np.asarray(P_uv, np.float64)
    P_tri = np.asarray(P_tri, np.int64).reshape(-1, 3)

    # ---- 对应（H3：逐顶点 UV 键两段；op 可复用外部对应）
    corr = None
    if pp2s is not None:
        pp2s = np.asarray(pp2s, np.int64).reshape(-1)
        ps2p = np.full(len(S_pos), -1, np.int64)
        for p, s in enumerate(pp2s.tolist()):
            if s >= 0 and ps2p[s] < 0:
                ps2p[s] = p
        m = pp2s >= 0
        if m.sum() >= 3:
            s_f, R_f, t_f, _mk = cod.fit_similarity(S_pos[pp2s[m]], P_pos[m])
            Sg = (s_f * (R_f @ S_pos.T)).T + t_f
        else:
            s_f, R_f, t_f = 1.0, np.eye(3), np.zeros(3)
            Sg = S_pos.copy()
        corr = dict(pp2s=pp2s, ps2p=ps2p, s=float(s_f), R=R_f, t=t_f, Sg=Sg,
                    n_exact=0, n_multi=0, n_near=int(m.sum()), fit_n=int(m.sum()),
                    pair_prod=int(m.sum()), pair_src=int((ps2p >= 0).sum()),
                    prod_cover=float(m.sum()) / max(len(P_pos), 1),
                    src_cover=float((ps2p >= 0).sum()) / max(len(S_pos), 1),
                    uv_tol=None, digits=uv_digits, weld_tol=WELD_TOL, external=True)
    else:
        corr = vertex_corr(S_pos, S_uv, P_pos, P_uv, digits=uv_digits)
    pp2s = corr["pp2s"]
    Sg = corr["Sg"]

    SM = mesh_components(S_pos, S_tri)
    # 焊接/连通件一律在**源自身坐标系**里算（相似变换会改变 1 µm 焊接容差的判定结果，
    # 已实测：用 Sg 焊接会把一对 0.9 µm 的双份顶点并掉 → 分组数变，分裂/误焊读数就变）；
    # 只有距离类比较用配准后的质心。
    _cnt = np.bincount(SM["gid"], minlength=len(SM["ctr"]))
    _ctr_g = np.zeros((len(SM["ctr"]), 3))
    np.add.at(_ctr_g, SM["gid"], Sg)
    _ctr_g /= np.maximum(_cnt, 1)[:, None]
    SM_g = dict(SM, ctr=_ctr_g)
    PM = mesh_components(P_pos, P_tri)
    gm = group_maps(SM_g, PM, pp2s, S_uv, P_uv, SM_g["ctr"], digits=uv_digits)
    gmap_sets = gm["s2p"]
    gmap_pri = gm["s2p_primary"]
    gmap_p2s = gm["p2s_primary"]

    # ---- 旧映射（uv+spatial）→ 覆盖率「前」对照
    legacy = None
    if legacy_cover:
        si, pi = uv_pairs(S_uv, P_uv, uv_digits)
        gmap_uv = group_map_uv_spatial(si, pi, SM["gid"], PM["gid"], SM_g["ctr"], PM["ctr"])
        gmap_sp, _dsp = spatial_group_map(SM_g["ctr"], PM["ctr"], tol=map_tol_mm / 1000.0)
        g_old = gmap_uv if len(gmap_uv) >= len(gmap_sp) else gmap_sp
        legacy = dict(method="uv+spatial（本轮之前的口径）", hit=int(len(g_old)),
                      total=int(len(SM_g["ctr"])),
                      coverage=round(float(len(gmap_uv if gmap_uv else g_old))
                                     / max(len(SM_g["ctr"]), 1), 6),
                      uv_pairs=int(len(si)), spatial_hit=int(len(gmap_sp)),
                      uv_hit=int(len(gmap_uv)))

    rep = dict(tool="fidelity_tear", name=name,
               register=dict(s=r(corr["s"], 8), fit_n=int(corr["fit_n"]),
                             pair_prod=int(corr["pair_prod"]), pair_src=int(corr["pair_src"]),
                             n_exact=int(corr["n_exact"]), n_multi=int(corr["n_multi"]),
                             n_near=int(corr["n_near"]), uv_tol=corr["uv_tol"],
                             src_verts=int(len(S_pos)), prod_verts=int(len(P_pos)),
                             prod_cover=round(float(corr["prod_cover"]), 6),
                             src_cover=round(float(corr["src_cover"]), 6),
                             external=bool(corr.get("external")),
                             map_src_groups=int(len(SM_g["ctr"])),
                             map_hit=int(len(gmap_pri))),
               map=dict(coverage=gm["coverage"], legacy=legacy),
               scale_decl=("本轮几何 authored 在绑定姿势空间（work/verify/body.npz，sharedMesh）；"
                           "运行时等效 = 绑定值 × 0.92（authority d5_bake_scale）。"
                           "本模块 mm 读数均为绑定姿势标度。"))

    # ---- M13
    rep["M13"] = component_map(SM, PM, gmap_pri, gap_tol_mm=gap_tol_mm,
                               gmap_sets=gmap_sets)
    rep["M13"]["map_coverage"] = gm["coverage"]
    # ---- G3（产物组 → 源组：主映射 + 反向签名回退）
    smap = dict(gmap_p2s)
    for gp, info in (gm["fallback_p2s"] or {}).items():
        smap.setdefault(int(gp), int(info["prod_group"]))
    rep["G3"] = crease_report(SM_g, SM_g["ctr"], PM, PM["ctr"], smap, deg=crease_deg,
                              min_chain_mm=min_chain_mm)
    rep["G3"]["map_edges"] = dict(prod_groups_mapped=int(len(smap)),
                                  prod_groups_total=int(len(PM["ctr"])))
    # ---- M12
    global CAMERAS_GROUP, FIRST_VIEW
    views = [v.strip() for v in (views or "").split(",") if v.strip()]
    grp = group or ("top" if all(v in CAMERAS["top"] for v in views) else "sock")
    CAMERAS_GROUP = CAMERAS[grp]
    FIRST_VIEW = views[0] if views else ""
    rep["M12"] = dict(tpose=m12_views(Sg, S_tri, S_uv, P_pos, P_tri, P_uv,
                                      atlas_s, atlas_p, views, int(size), out_dir,
                                      save=save_png),
                      heel=dict(status="UNVERIFIABLE",
                                why="源件无 skin weights，无法回高跟态；高跟通道无源真值"))
    if do_calib:
        rep["calib"] = dict(M12=calib_m12(out_dir if save_png else None),
                            M13=calib_m13(), G3=calib_g3())
    rep["gate"] = tear_gate(rep)
    with open(os.path.join(out_dir, "tear.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    return rep


def run(a):
    out = a.out
    os.makedirs(out, exist_ok=True)
    sm = load_mesh(a.src_npz)
    prod = cod.load_prod(a)
    P_pos = np.asarray(prod["pos"], np.float64)
    P_uv = np.asarray(prod["uv"], np.float64)
    P_tri = np.asarray(prod["tri"], np.int64).reshape(-1, 3)
    atlas_s = np.asarray(Image.open(a.src_tex).convert("RGB"), float) if a.src_tex else None
    atlas_p = np.asarray(prod["tex"], float) if prod.get("tex") is not None else None
    rep = run_mesh(sm["pos"], sm["uv"], sm["tri"], atlas_s, P_pos, P_uv, P_tri, atlas_p,
                   out, a.views, size=int(a.size), name=a.name, group=a.group,
                   gap_tol_mm=a.gap_tol_mm, crease_deg=a.crease_deg,
                   min_chain_mm=a.min_chain_mm, uv_digits=a.uv_digits,
                   map_tol_mm=a.map_tol_mm, do_calib=not a.no_calib,
                   save_png=not getattr(a, "no_png", False))
    print_rep(rep)
    return rep


# ================================================================ 门禁
# **TOL（容差，判决用）≠ MCD（灵敏度，仅注记）**：
#   component_split/merge、crease_new_length_mm 属**计数/长度类**：TOL = 0（任何新增都是缺陷）；
#   crease_deg 是**角度强度**：TOL = 策略值 60°；
#   tear_thin/block_delta_px 是**渲染层像素**：TOL = 2×注入可检量（可辨下限，见 apply_calib），
#   它与几何容差不是一回事，故单列一栏。
TH_TEAR = dict(tear_thin_delta_px=100, tear_block_delta_px=40, tear_flat_delta_px=100,
               component_split=0, component_merge=0,
               crease_new_length_mm=0.0, crease_deg=60.0)
TH_SRC_TEAR = {
    "tear_thin_delta_px": "渲染层像素类：TOL = 2×注入可检量 mcd（暗细线可辨下限），"
                           "不是几何容差；mcd 见 gate.mcd_note",
    "tear_block_delta_px": "同上（暗块面积可辨下限 ×2）",
    "tear_flat_delta_px": "同上（背景缝/洞像素）",
    "component_split": "计数类 TOL = 0（源一件不得变多件）",
    "component_merge": "计数类 TOL = 0（源多件不得变一件），>0 只封顶 REVIEW",
    "crease_new_length_mm": "长度类 TOL = 0（产物比源多折出来的链长，任何 >0 都是缺陷）；"
                            "注入 mcd 只说明可检出多短的链，见 gate.mcd_note",
    "crease_deg": "角度强度类（策略值 60°）：θ 阈值，不是容差",
}


def mcd_notes(rep):
    """仪器灵敏度（仅注记，不进判决）：每条给 mcd + censored 标志。"""
    c = rep.get("calib") or {}
    m12 = c.get("M12") or {}
    g3 = c.get("G3") or {}
    out = {}
    for k, v in (("tear_thin_delta_px", m12.get("mcd_thin_px")),
                 ("tear_block_delta_px", m12.get("mcd_block_px")),
                 ("tear_flat_delta_px", m12.get("mcd_flat_px"))):
        out[k] = dict(mcd=v, unit="px", censored=False,
                      how="注入已知宽 1/2/3 px、长 50/200 px 的线/块，连续档位稳定检出的最小区块面积")
    rows = [x for x in (g3.get("rows") or []) if x.get("chain_len_mm")]
    out["crease_new_length_mm"] = dict(
        mcd=(min(x["chain_len_mm"] for x in rows) if rows else None), unit="mm",
        censored=True,
        how="合成平板折 20–120°，链长读数 ≈ 折线长；mcd = 最小测试件链长"
            "（**受测试件尺寸限制，非灵敏度极限**）")
    return out


def apply_calib(rep):
    """只把**像素可见类**的 TOL 换成 2×注入可检量；长度/计数类 **TOL=0 不换**
    （旧版把 crease_new_length_mm 也换成 2×mcd=299.822 mm，等于说「折 300 mm 以内都不算缺陷」，
    已改）。"""
    c = rep.get("calib") or {}
    m12 = (c.get("M12") or {})
    out = {}
    for key, mcd in (("tear_thin_delta_px", m12.get("mcd_thin_px")),
                     ("tear_block_delta_px", m12.get("mcd_block_px"))):
        if mcd:
            out[key] = 2 * int(mcd)
    return out


def grade(value, thr, kind="hi", hard=True):
    if value is None or thr is None:
        return "UNVERIFIABLE"
    v = float(value)
    if kind == "hi":
        if v > thr * 2 and hard:
            return "HARD"
        return "REVIEW" if v > thr else "PASS"
    if v < thr:
        return "HARD" if hard else "REVIEW"
    return "PASS"


# ---- 证据合并（flat/tex 分流不够用）：几何证据表
# 任一条越线 ⇒ layer 至少含 "geometry"；flat/tex 增量只决定**是否 additionally** 有 "texture"。
# 为什么单看 flat 不行：flat 只反映**轮廓**（背景缝 / 洞），而内部折叠不改轮廓（top 腰腹折叠
# 只在 flat 上留 16 px，却带 8 对 intra 自交 / 1 处断裂 5.053 mm / 441.5 mm 缝合撕裂）。
TH_GEOM = dict(selfint_intra_pairs=0, flip_tris=0, component_split=0,
               crease_new_length_mm=None,          # None = 用 apply_calib 的注入标定线
               seam_tear_mm=1.0)
TH_SRC_GEOM = dict(
    selfint_intra_pairs="0（源无对应三角对，新增即缺陷；M9.selfint.intra_component.new_pairs）",
    flip_tris="0（同上；M9.flips.flip_tris）",
    component_split="0（源一件不得变多件；fidelity_tear M13.split）",
    crease_new_length_mm="注入标定 2×mcd（与 crease_new_length_mm 门禁同线）",
    seam_tear_mm="orig_fidelity TH['seam_tear_mm']=1.0（源侧重合顶点对拉开总长；"
                 "单对门限 seam_tear_gap_mm=0.5 由 M4 自己判）",
)


def _dig(d, *keys, default=None):
    cur = d
    for k in keys:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur


def geom_evidence(rep, fid=None, th=None):
    """layer 证据合并：逐条列出几何证据的读数 / 门禁线 / 是否触发。

    六条（前五条 = 几何层，第六条 = 贴图层）：
      M12.flat_delta_px        可见裂痕的轮廓增量（flat 版；只反映轮廓）
      M9.new_selfint_pairs     intra 自交新增三角对
      M9.new_flip_tris         翻面三角
      M13.component_split      源一件 → 产物多件
      G3.crease_new_length_mm  折痕链总长
      M4.seam_tear_mm          源侧重合顶点对被拉开的总长
    fid = 完整 fidelity.json（含 M9 / M4）。独立跑本模块时给 None ⇒ 这两条记 UNVERIFIABLE
    （不是 0，不许当成通过）。
    """
    th = th or dict(TH_TEAR)
    fid = fid or {}
    gth = dict(TH_GEOM)
    gth["crease_new_length_mm"] = th["crease_new_length_mm"]
    if isinstance(_dig(fid, "thresholds", "seam_tear_mm"), (int, float)):
        gth["seam_tear_mm"] = float(fid["thresholds"]["seam_tear_mm"])
    out = []

    def add(key, gate_key, value, thr, unit, note):
        if value is None or thr is None:
            trig, status = None, "UNVERIFIABLE"
        else:
            trig = bool(float(value) > float(thr))
            status = "TRIGGER" if trig else "ok"
        out.append(dict(evidence=key, gate_key=gate_key, value=r(value, 4),
                        thr=(r(thr, 6) if thr is not None else None), unit=unit,
                        triggered=trig, status=status, layer="geometry",
                        src=TH_SRC_GEOM.get(key.split(".")[-1], "门禁线同 orig_fidelity"),
                        note=note))

    # M12 flat（几何层的**可见**证据；只能证有，不能证无）
    rows = rep.get("M12", {}).get("tpose") or {}
    fl = [max(0, v["flat_delta_px"]) for v in rows.values()
          if isinstance(v, dict) and "tex" in v]
    flat_d = (max(fl) if fl else None)
    add("M12.flat_delta_px", "tear_flat_delta_px", flat_d, th["tear_flat_delta_px"], "px",
        "flat 版裂痕像素增量（取多视角最大）；**只反映轮廓**，内部折叠不改轮廓")
    # M9 intra 自交 / 翻面
    add("M9.new_selfint_pairs", "new_selfint_pairs",
        _dig(fid, "M9", "selfint", "intra_component", "new_pairs"),
        gth["selfint_intra_pairs"], "pair",
        "intra 自交（同一连通件内部新增三角对）；inter_component 属设计性交叉，不计")
    add("M9.new_flip_tris", "new_flip_tris",
        _dig(fid, "M9", "flips", "flip_tris"), gth["flip_tris"], "tri",
        "翻面三角（绕向/法向反向）")
    # M13 分裂
    add("M13.component_split", "component_split", len((rep.get("M13") or {}).get("split") or []),
        gth["component_split"], "count",
        "源一件 → 产物多件（断口见 M13.split[].gap.d_mm）")
    # G3 折痕链
    add("G3.crease_new_length_mm", "crease_new_length_mm",
        (rep.get("G3") or {}).get("total_length_mm"), gth["crease_new_length_mm"], "mm",
        "产物比源多折出来的折痕链总长（θ>%g°）" % (rep.get("G3") or {}).get("deg_thr", 60.0))
    # M4 缝合撕裂
    add("M4.seam_tear_mm", "seam_tear_mm",
        _dig(fid, "M4", "seam_tear", "tear_total_mm"), gth["seam_tear_mm"], "mm",
        "源侧位置重合顶点对（缝合双份）在产物里被拉开的总长；设计开口折边不定罪")
    return out


def tear_gate(rep, fid=None):
    th = dict(TH_TEAR)
    th.update(apply_calib(rep))
    m12 = rep["M12"]["tpose"]
    rows_ok = [v for v in m12.values() if isinstance(v, dict) and "tex" in v]
    tex_thin = max([max(0, v["tex"]["delta"]["c_px_thin"]) for v in rows_ok] or [None]) \
        if rows_ok else None
    tex_block = max([max(0, v["tex"]["delta"]["c_px_block"]) for v in rows_ok] or [None]) \
        if rows_ok else None
    tex_raw = max([v["tex_delta_px_raw"] for v in rows_ok] or [None]) if rows_ok else None
    flat_d = max([max(0, v["flat_delta_px"]) for v in rows_ok] or [None]) if rows_ok else None
    geo = flat_d is not None and flat_d > th["tear_flat_delta_px"]
    tex = (tex_thin is not None and tex_thin > th["tear_thin_delta_px"]) or \
          (tex_block is not None and tex_block > th["tear_block_delta_px"])
    items = [
        dict(key="tear_flat_delta_px", value=flat_d, thr=th["tear_flat_delta_px"],
             status=grade(flat_d, th["tear_flat_delta_px"]), unit="px",
             note="flat 版（几何色块）裂痕像素增量，取多视角最大；判「几何层」"),
        dict(key="tear_thin_delta_px", value=tex_thin, thr=th["tear_thin_delta_px"],
             status=grade(tex_thin, th["tear_thin_delta_px"]), unit="px",
             note="texture 版暗细线像素增量，取多视角最大"),
        dict(key="tear_block_delta_px", value=tex_block, thr=th["tear_block_delta_px"],
             status=grade(tex_block, th["tear_block_delta_px"]), unit="px",
             note="texture 版暗块像素增量，取多视角最大"),
        dict(key="tear_tex_delta_raw_px", value=tex_raw, thr=None,
             status="INFO", unit="px",
             note="texture 版含轮廓边的原始增量（不作判决，只对照内部口径）"),
        dict(key="component_split", value=len(rep["M13"]["split"]), thr=0,
             status="HARD" if rep["M13"]["split"] else "PASS", unit="count",
             note="源一件 → 产物多件，断口≥%g mm（更细的记在 split_subtol）"
                  % rep["M13"]["gap_tol_mm"]),        dict(key="component_merge", value=len(rep["M13"]["merge"]), thr=0,
             status="REVIEW" if rep["M13"]["merge"] else "PASS", unit="count",
             note="源多件 → 产物一件（源设计开口被焊死）"),
        dict(key="component_map_coverage",
             value=(rep.get("map") or {}).get("coverage", {}).get("coverage"),
             thr=0.90,
             status=("N/A" if not (rep.get("map") or {}).get("coverage") else
                     ("PASS" if rep["map"]["coverage"]["coverage"] >= 0.90 else "REVIEW")),
             unit="ratio",
             note="源焊接组被映射到产物的占比（H3 目标 ≥0.90）；**<0.90 只封顶 REVIEW**"
                  "（覆盖率低 = 仪器没判到，不是产物缺陷）；unmapped 组逐个列在 map.coverage"),
        dict(key="crease_new_length_mm", value=rep["G3"]["total_length_mm"],
             thr=th["crease_new_length_mm"],
             status=grade(rep["G3"]["total_length_mm"], th["crease_new_length_mm"]),
             unit="mm", note="产物比源多折出来的折痕链总长（θ>%g°）" % rep["G3"]["deg_thr"]),
        dict(key="crease_max_delta_deg",
             value=(rep["G3"]["top_edges"][0]["delta_deg"] if rep["G3"]["top_edges"] else None),
             thr=th["crease_deg"], status=grade(
                 (rep["G3"]["top_edges"][0]["delta_deg"] if rep["G3"]["top_edges"] else None),
                 th["crease_deg"]), unit="deg", note="单边最大折角增量"),
    ]
    # ---- 证据合并：layer 是**集合**，不是单值
    # 旧口径 `geo = flatΔ>线` 只在「缺陷改变轮廓」时成立；内部折叠（不改轮廓）会被判成贴图层，
    # 于是 fixlist 把几何缺陷路由去重烘贴图。修法：几何证据任一条超线 ⇒ layer 含 geometry；
    # flat/tex 增量只决定是否**另外**含 texture。
    ev = geom_evidence(rep, fid, th)
    geo = any(e["triggered"] is True for e in ev)
    layers = (["geometry"] if geo else []) + (["texture"] if tex else [])
    _TXT = {"geometry": "几何层", "texture": "贴图层"}
    layer_text = ("+".join(_TXT[k] for k in layers) if layers else "无（≤阈值）")

    def worst_of(keys):
        st = "PASS"
        for it in items:
            if it["key"] in keys and it["status"] == "HARD":
                return "HARD"
            if it["key"] in keys and it["status"] == "REVIEW":
                st = "REVIEW"
        return st

    worst = "PASS"
    for it in items:
        if it["status"] == "HARD":
            worst = "HARD"
        elif it["status"] == "REVIEW" and worst == "PASS":
            worst = "REVIEW"
    trig_geo = [e for e in ev if e["triggered"] is True and e["layer"] == "geometry"]
    return dict(items=items, thresholds=th, th_src=TH_SRC_TEAR,
                mcd_note=mcd_notes(rep),
                layer=layers, layer_text=layer_text,
                evidence=ev,
                evidence_triggered=[dict(evidence=e["evidence"], gate_key=e["gate_key"],
                                         value=e["value"], thr=e["thr"], unit=e["unit"])
                                    for e in ev if e["triggered"] is True],
                evidence_unverifiable=[e["evidence"] for e in ev
                                       if e["triggered"] is None],
                texture_triggered=bool(tex),
                layer_severity=dict(
                    geometry=(worst_of({e["gate_key"] for e in trig_geo})
                              if geo else "PASS"),
                    texture=(worst_of({"tear_thin_delta_px", "tear_block_delta_px"})
                             if tex else "PASS")),
                th_geom_src=TH_SRC_GEOM,
                worst=worst,
                hard_n=sum(1 for i in items if i["status"] == "HARD"),
                review_n=sum(1 for i in items if i["status"] == "REVIEW"),
                unver_n=sum(1 for i in items if i["status"] == "UNVERIFIABLE"))


def print_rep(rep):
    g = rep["gate"]
    print("== %s  M12/M13/G3 ==" % rep["name"])
    m = rep["M13"]
    cvm = (rep.get("map") or {}).get("coverage") or {}
    leg = (rep.get("map") or {}).get("legacy") or {}
    print("MAP 覆盖率 前 %s/%s = %s → 后 %s/%s = %s（回退 %s，unmapped %s）"
          % (leg.get("hit"), leg.get("total"), leg.get("coverage"),
             cvm.get("src_groups_vertex"), cvm.get("src_groups_total"), cvm.get("coverage"),
             cvm.get("src_groups_fallback"), cvm.get("src_groups_unmapped")))
    print("M13 源件 %d / 产物件 %d；逐顶点对应 %d 对；分裂 %d 件（另亚阈 %d）/ 误焊 %d 件（另 %d）"
          % (m["src_pieces"], m["prod_pieces"], rep["register"]["pair_prod"],
             len(m["split"]), len(m["split_subtol"]), len(m["merge"]), len(m["merge_subtol"])))
    for s in m["split"][:4]:
        gg = s["gap"] or {}
        print("   split 源件%d(%dv) → 产物 %s，断口宽度 %s mm @ %s ↔ %s"
              % (s["src_piece"], s["src_verts"], s["prod_pieces"],
                 gg.get("d_mm"), gg.get("at_prod"), gg.get("at_other")))
    for s in m["merge"][:4]:
        gg = s["gap"] or {}
        print("   merge 产物件%d(%dv) ← 源 %s，源侧原来相距 %s mm"
              % (s["prod_piece"], s["prod_verts"], s["src_pieces"], gg.get("d_mm")))
    c = rep["G3"]
    print("G3 折角>%g° 边 %d，链 %d 条，总长 %.2f mm；最长 %s"
          % (c["deg_thr"], c["edges_over"], c["chain_count"], c["total_length_mm"],
             (c["longest"][0] if c["longest"] else None)))
    for v, row in rep["M12"]["tpose"].items():
        if not isinstance(row, dict) or "tex" not in row:
            continue
        print("M12 %-7s texΔthin %6d px  texΔblock %5d px  flatΔ %6d px（raw texΔ %d）"
              % (v, row["tex"]["delta"]["c_px_thin"], row["tex"]["delta"]["c_px_block"],
                 row["flat_delta_px"], row["tex_delta_px_raw"]))
    print("分流结论：%s（集合 %s）；门禁 %s（HARD %d / REVIEW %d）"
          % (g.get("layer_text", g["layer"]), g["layer"], g["worst"], g["hard_n"],
             g["review_n"]))
    for e in g.get("evidence") or []:
        print("  证据 %-22s %10s %-3s thr %-9s %s"
              % (e["evidence"], e["value"], e.get("unit") or "", e["thr"], e["status"]))


def cod_group(name):
    return "top" if any(k in (name or "").lower() for k in ("top", "cloth", "shirt")) else "sock"


# ================================================================ CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="断裂第①②层（M12 可见裂痕 / M13 连通件分裂）+ G3 折痕链")
    ap.add_argument("--name", required=True)
    ap.add_argument("--src-npz", default="")
    ap.add_argument("--src-tex", default=None)
    ap.add_argument("--prod-npz", default=None)
    ap.add_argument("--prod-tex", default=None)
    ap.add_argument("--prod-bundle", default=None)
    ap.add_argument("--prod-mesh", default="")
    ap.add_argument("--prod-tex-name", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--views", default=None)
    ap.add_argument("--size", default=760)
    ap.add_argument("--uv-digits", type=int, default=4)
    ap.add_argument("--map-tol-mm", type=float, default=3.0)
    ap.add_argument("--gap-tol-mm", type=float, default=0.5)
    ap.add_argument("--group", default=None, choices=[None, "sock", "top"])
    ap.add_argument("--crease-deg", type=float, default=60.0)
    ap.add_argument("--min-chain-mm", type=float, default=1.0)
    ap.add_argument("--no-calib", action="store_true")
    ap.add_argument("--no-png", action="store_true", help="只算读数不存渲染图")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if not a.selftest and (not a.src_npz or not a.out):
        ap.error("需要 --src-npz 与 --out（--selftest 除外）")
    if a.views is None:
        a.views = "legs,footF,ankleL" if cod_group(a.name) == "sock" else "torsoF,torso3Q,hipF"
    if a.selftest:
        m12 = calib_m12(None)
        m13 = calib_m13()
        g3 = calib_g3()
        print("M12 lines:")
        for x in m12["lines"]:
            print("  w=%d L=%d 解析 %4d → 检出 px_thin %4d / comp %d / len %4d / bg %4d"
                  % (x["w"], x["L"], x["analytic_px"], x["px_thin"], x["n_comp_thin"],
                     x["len_thin_px"], x["bg_thin_px"]))
        print("M12 blocks:")
        for x in m12["blocks"]:
            print("  %dx%d 解析 %4d → px_block %4d / comp %d / largest %4d"
                  % (x["w"], x["h"], x["analytic_px"], x["px_block"], x["n_comp_block"],
                     x["block_largest"]))
        print("M12 flat 通道（白缝注入）:")
        for x in m12["flat_lines"]:
            print("  w=%d L=%d 解析 %4d → bg_thin %4d / comp %d / len %4d / hole %d"
                  % (x["w"], x["L"], x["analytic_px"], x["bg_thin_px"], x["n_comp_bg"],
                     x["len_bg_px"], x["hole_px"]))
        print("M12 自比增量恒零:", m12["self_delta_zero"], m12["self_delta"])
        print("M12 mcd thin %s px / block %s px / flat %s px ; 解析对上 %d/%d 线, %d/%d 块, %d/%d 缝"
              % (m12["mcd_thin_px"], m12["mcd_block_px"], m12["mcd_flat_px"],
                 m12["thin_resolved"], len(m12["lines"]), m12["block_resolved"],
                 len(m12["blocks"]), m12["flat_resolved"], len(m12["flat_lines"])))
        print("M13 A 产物切断:", m13["A_prod_cut"])
        print("M13 B 源两件/产物一件（误焊）:", m13["B_src_weld"])
        print("M13 C 自比（必须 0）:", m13["C_self"])
        print("G3 折痕注入:")
        for x in g3["rows"]:
            print("  折 %6.1f° → 链长 %8.2f mm（折线 %7.2f）/ 最大折角增量 %s / 链 %d"
                  % (x["inject_deg"], x["chain_len_mm"] or 0, x["line_len_mm"],
                     x["max_delta_deg"], x["n_chain"]))
        print("G3 mcd %s°, 解析对上 %d/%d" % (g3["mcd_deg"], g3["resolved"],
                                              len(g3["rows"])))
        lyr = calib_layer()
        print("A 注入：layer 证据合并（G 纯内部折叠 / T 纯贴图篡改）")
        for _k, _e in (("G_fold", lyr["G_fold"]), ("T_tex", lyr["T_tex"])):
            print("  %-7s layer %-22s flatΔ %5s (线 %s) / thinΔ %5s (线 %s) / blockΔ %5s"
                  " / split %d / crease %s mm（线 %s）"
                  % (_k, _e["layer"], _e["flat_delta_px"], _e["thr"]["flat"],
                     _e["tex_thin_delta_px"], _e["thr"]["thin"], _e["tex_block_delta_px"],
                     _e["split"], _e["crease_mm"], _e["thr"]["crease"]))
            print("          触发证据 %s；%s" % (_e["triggered"], _e["silhouette_note"]))
        print("  G 含 geometry=%s / T 只有 texture=%s ⇒ %s"
              % (lyr["G_fold_ok"], lyr["T_tex_ok"], "PASS" if lyr["ok"] else "FAIL"))
        ok = (m12["mcd_thin_px"] is not None and m12["self_delta_zero"] and
              m13["A_prod_cut"]["split_count"] == 1 and
              m13["B_src_weld"]["merge_count"] == 1 and
              m13["C_self"]["split_count"] == 0 and m13["C_self"]["merge_count"] == 0 and
              g3["resolved"] >= 4 and lyr["ok"])
        print("SELFTEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    run(a)
    return 0


CAMERAS_GROUP = CAMERAS["sock"]
FIRST_VIEW = ""

if __name__ == "__main__":
    sys.exit(main())
