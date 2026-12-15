# -*- coding: utf-8 -*-
"""fidelity_geom.py -- 精确差异验收用的几何核函数（numpy + scipy + cv2 + mw.core.mesh）。

点-三角最近点**不自己写**：直接用已有向量化实现
    mw.core.mesh.closest_on_triangles(P, A, B, C)   （Ericson，逐点并行）
    mw.core.mesh.SurfaceQuery(V, T).closest(P, cand=...)  → (dist, closest_pt, tri_idx, bary)
本模块只做它上面那层：

  - query_closest(P,V,T)   候选三角放大 + 正确性判据（见下），返回 (dist, cp, tri, 扩展点数)
  - sample_surface(P,T)    采样集 = 全部顶点 + 全部三角重心 + 全部边中点（1e-9 m 去重）
  - nearest_dist(P,V,T)    单向点到面最近距离
  - circumradius(A,B,C)    三角外接半径（候选窗正确性判据用）
  - tri_areas / uv_areas / vertex_normals
  - edge_chains(E)         开放边界边按端点邻接聚链（crack）
  - poly_masks / poly_overlap  XZ 投影多边形栅格化与覆盖比（cv2.fillPoly）

候选正确性判据：对每个三角 t 有 |p-cp| ≥ |p-重心t| - 外接半径t，所以只要
min_t(|p-重心t| - r_t) ≤ 当前最近距离，就证明候选窗没漏；不满足的点扩到 k2 重查。
长度单位与输入一致（本仓库用**米**），mm 换算在调用方做。
"""
import numpy as np
from scipy.spatial import cKDTree

from mw.core import mesh as hm


# ---------------------------------------------------------------- 最近点查询
def circumradius(A, B, C):
    """三角外接半径 r = |ab||bc||ca| / (4*Area)；退化三角记 0。"""
    la = np.linalg.norm(B - A, axis=1)
    lb = np.linalg.norm(C - B, axis=1)
    lc = np.linalg.norm(A - C, axis=1)
    area = 0.5 * np.linalg.norm(np.cross(B - A, C - A), axis=1)
    return np.where(area > 1e-18, la * lb * lc / np.maximum(4.0 * area, 1e-18), 0.0)


def centroid_radius(A, B, C):
    """三角顶点到自身重心的最大距离（重心候选窗的严格下界用：三角内任一点到重心
    的距离 ≤ 该值，于是 p 到三角的距离 ≥ |p-重心| - 该值）。"""
    cen = (A + B + C) / 3.0
    return np.maximum(np.maximum(np.linalg.norm(A - cen, axis=1), np.linalg.norm(B - cen, axis=1)),
                      np.linalg.norm(C - cen, axis=1))


def query_closest(P, V, T, k=24, k2=64):
    """点到三角面最近点（精确点-面距离）。返回 (dist(N), cp(N,3), tri(N), 扩窗点数)。

    候选：对**三角重心**建 cKDTree 取 k 个，交给 SurfaceQuery.closest(cand=...) 精确求值；
    再用「重心距 - 外接半径」做下界判据，判据不成立的点扩到 k2 重查（取更小者）。
    """
    P = np.asarray(P, np.float64)
    V = np.asarray(V, np.float64)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    n = len(P)
    if n == 0 or len(T) == 0:
        return np.zeros(n), np.zeros((n, 3)), np.zeros(n, np.int64), 0
    A, B, C = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    cen = (A + B + C) / 3.0
    crad = centroid_radius(A, B, C)
    circ = circumradius(A, B, C)
    tree = cKDTree(cen)
    sq = hm.SurfaceQuery(V, T)

    kk = int(min(k, len(T)))
    dcg, idx = tree.query(P, k=kk)
    idx = idx.reshape(n, kk).astype(np.int64)
    dcg = dcg.reshape(n, kk)
    dist, cp, tri, _bary = sq.closest(P, cand=idx)
    n_exp = 0
    # 候选窗充分性判据：候选外的三角，重心距 ≥ 第 k 个重心距，于是到它的距离
    # ≥ dcg_k - crad_max；若实测最近距离 ≤ 该值，则窗外的三角不可能更近 → 已证正确。
    # 不满足的点逐步扩窗（k → k2 → 全部三角），每轮只取更小者；另叠加
    # “最近距离 > 候选三角最大外接半径”这条启发式一起触发。
    sizes = [s for s in (kk, int(min(k2, len(T))), len(T)) if s > kk]
    dcgk = dcg[:, -1].copy()
    first = True
    for s in sizes:
        bound = (dcgk - crad.max()) if s < len(T) else -np.inf
        need = (dist > bound) | ((dist > circ[idx].max(1)) if first else False)
        first = False
        if not need.any():
            break
        sub = np.where(need)[0]
        n_exp = int(len(sub))
        dg2, idx2 = tree.query(P[sub], k=s)
        idx2 = idx2.reshape(len(sub), -1).astype(np.int64)
        dcgk[sub] = dg2[:, -1]
        d2, cp2, t2, _b2 = sq.closest(P[sub], cand=idx2)
        better = d2 < dist[sub]
        sel = sub[better]
        dist[sel], cp[sel], tri[sel] = d2[better], cp2[better], t2[better]
    return dist, cp, tri, n_exp


def nearest_dist(P, V, T, k=24, k2=64):
    """单向点到面最近距离（返回 (N,)）。"""
    return query_closest(P, V, T, k=k, k2=k2)[0]


# ---------------------------------------------------------------- 采样与逐面量
def sample_surface(P, T):
    """采样点集 = 全部顶点 + 全部三角重心 + 全部边中点，按 1e-9 m 去重。"""
    P = np.asarray(P, np.float64)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    E = np.unique(np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), 1), axis=0)
    cen = P[T].mean(1)
    mid = 0.5 * (P[E[:, 0]] + P[E[:, 1]])
    allp = np.concatenate([P, cen, mid], 0)
    _u, ui = np.unique(np.round(allp, 9), axis=0, return_index=True)
    return allp[np.sort(ui)]


def tri_areas(P, T):
    return hm.triangle_areas(np.asarray(P, np.float64), np.asarray(T, np.int64).reshape(-1, 3))


def tri_normals(P, T):
    P = np.asarray(P, np.float64)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    n = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def vertex_normals(P, T):
    """逐顶点法线（邻三角面积加权），与 cloth_orig_diff.estimate_normals 同口径。"""
    return hm.vertex_normals(np.asarray(P, np.float64), np.asarray(T, np.int64).reshape(-1, 3))


def uv_areas(uv, T):
    uv = np.asarray(uv, np.float64)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    e1 = uv[T[:, 1]] - uv[T[:, 0]]
    e2 = uv[T[:, 2]] - uv[T[:, 0]]
    return 0.5 * np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])


# ---------------------------------------------------------------- 边界成链
def edge_chains(E):
    """开放边界边 (M,2) 按端点邻接聚成链，返回 [[v0,v1,...], ...]（顺序沿边走向）。"""
    E = np.asarray(E, np.int64).reshape(-1, 2)
    if len(E) == 0:
        return []
    from collections import defaultdict
    adj = defaultdict(list)
    for i in range(len(E)):
        adj[int(E[i, 0])].append(i)
        adj[int(E[i, 1])].append(i)
    used = np.zeros(len(E), bool)

    def walk(start, e0):
        path = [int(start)]
        cur, e = int(start), int(e0)
        while e is not None and not used[e]:
            used[e] = True
            u, v = int(E[e, 0]), int(E[e, 1])
            nxt = v if u == cur else u
            path.append(nxt)
            cur = nxt
            e = None
            for f in adj[cur]:
                if not used[f]:
                    e = f
                    break
        return path

    chains = []
    for i in range(len(E)):
        if used[i]:
            continue
        u, v = int(E[i, 0]), int(E[i, 1])
        started = False
        for st in (u, v):                     # 优先从端点（度 1）起走，链条才完整
            if len(adj[st]) == 1:
                chains.append(walk(st, i))
                started = True
                break
        if not started:                       # 闭环：任取起点
            chains.append(walk(u, i))
    return chains


# ---------------------------------------------------------------- 多边形栅格化
def poly_overlap(polys_a, polys_b, res=2.0e-4):
    """两组 XZ 投影多边形的面积/覆盖率（同一栅格上算）。

    cover_ratio = |A∩B| / |A|（A 是被覆盖的那一侧）。
    """
    import cv2
    if not len(polys_a):
        return dict(area_a_cm2=0.0, area_b_cm2=0.0, inter_cm2=0.0, cover_ratio=0.0)
    allp = np.concatenate([np.asarray(p, np.float64) for p in list(polys_a) + list(polys_b)], 0)
    lo = allp.min(0) - 5.0e-3
    hi = allp.max(0) + 5.0e-3
    W = max(2, int(np.ceil((hi[0] - lo[0]) / res)) + 1)
    H = max(2, int(np.ceil((hi[1] - lo[1]) / res)) + 1)

    def fill(polys):
        m = np.zeros((H, W), np.uint8)
        for p in polys:
            pts = np.round((np.asarray(p, np.float64) - lo) / res).astype(np.int32)
            cv2.fillPoly(m, [pts.reshape(-1, 1, 2)], 1)
        return m.astype(bool)

    ma, mb = fill(polys_a), fill(polys_b)
    px = res * res * 1e4
    na, nb = int(ma.sum()), int(mb.sum())
    ni = int((ma & mb).sum())
    return dict(area_a_cm2=round(na * px, 4), area_b_cm2=round(nb * px, 4),
                inter_cm2=round(ni * px, 4),
                cover_ratio=round(float(ni) / max(na, 1), 4))
