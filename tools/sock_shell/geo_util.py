# -*- coding: utf-8 -*-
"""袜子壳几何小工具：沿顶点路径切 UV 缝（cut_path）+ 位置重合顶点焊接（weld_local）。"""
from collections import defaultdict
import numpy as np


def cut_path(P, T, path):
    P = np.asarray(P, float)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    path = [int(x) for x in path]
    k = len(path)
    nv = len(P)
    v2t = defaultdict(list)
    for ti, t in enumerate(T):
        for v in t:
            v2t[int(v)].append(ti)

    def tri_n(ti):
        return np.cross(P[T[ti, 1]] - P[T[ti, 0]], P[T[ti, 2]] - P[T[ti, 0]])

    def centroid(ti):
        return P[T[ti]].mean(0)

    # 路径边左右标签
    edges = []
    for i in range(k - 1):
        a, b = path[i], path[i + 1]
        tt = [ti for ti in v2t[a] if b in [int(x) for x in T[ti]]]
        if len(tt) != 2:
            raise RuntimeError('cut_path: edge %d-%d has %d tris' % (a, b, len(tt)))
        n = tri_n(tt[0]) + tri_n(tt[1])
        n /= max(np.linalg.norm(n), 1e-15)
        dirv = P[b] - P[a]
        mid = 0.5 * (P[a] + P[b])
        lab = {}
        ss = {}
        for ti in tt:
            nt = tri_n(ti)
            nt = nt / max(np.linalg.norm(nt), 1e-15)
            s = float(np.dot(centroid(ti) - mid, np.cross(nt, dirv)))
            ss[ti] = s
        tL, tR = sorted(tt, key=lambda ti: -ss[ti])
        if not (ss[tL] > 0 > ss[tR]):
            # 退化/折叠：用平均法向再试
            s2 = {ti: float(np.dot(centroid(ti) - mid, np.cross(n, dirv))) for ti in tt}
            tL, tR = sorted(tt, key=lambda ti: -s2[ti])
            if not (s2[tL] > 0 > s2[tR]):
                raise RuntimeError('cut_path: edge %d-%d tris same side (%g,%g)' % (a, b, ss[tt[0]], ss[tt[1]]))
        lab = {'L': tL, 'R': tR}
        edges.append(lab)

    side = {}

    def assign(ti, s):
        if ti in side:
            if side[ti] != s:
                raise RuntimeError('cut_path: tri %d side conflict' % ti)
        else:
            side[ti] = s

    # 中间顶点: fan 循环走
    for i in range(1, k - 1):
        v = path[i]
        Lp, Rn = edges[i - 1]['L'], edges[i]['R']
        Ln, Rp = edges[i]['L'], edges[i - 1]['R']
        tris = v2t[v]
        n = np.zeros(3)
        for ti in tris:
            n += tri_n(ti)
        n /= max(np.linalg.norm(n), 1e-15)
        # 切向基
        d0 = P[path[i + 1]] - P[v]
        d0 = d0 - np.dot(d0, n) * n
        e1 = d0 / max(np.linalg.norm(d0), 1e-15)
        e2 = np.cross(n, e1)
        ang = {}
        for ti in tris:
            d = centroid(ti) - P[v]
            d = d - np.dot(d, n) * n
            ang[ti] = np.arctan2(float(np.dot(d, e2)), float(np.dot(d, e1)))
        order = sorted(tris, key=lambda ti: ang[ti])
        pos = {ti: j for j, ti in enumerate(order)}
        m = len(order)
        j = pos[Lp]
        arc0 = set()
        for _ in range(m):
            arc0.add(order[j])
            if order[j] == Ln:
                break
            j = (j - 1) % m
        if Ln not in arc0:
            raise RuntimeError('cut_path: fan walk failed at v %d' % v)
        if Rn in arc0 or Rp in arc0:
            raise RuntimeError('cut_path: fan direction wrong at v %d' % v)
        if len(arc0) >= m:
            raise RuntimeError('cut_path: fan arc full at v %d' % v)
        for ti in tris:
            assign(ti, 0 if ti in arc0 else 1)
    # 起点 p0（边界）: 绕 v 的 tri 邻接分扇（排除跨路径边 (v,p1)），不依赖角度排序
    v = path[0]
    p1 = path[1]
    tris = v2t[v]
    L0, R0 = edges[0]['L'], edges[0]['R']

    def adj_at(t1, t2):
        s1 = set(int(x) for x in T[t1]) - {v}
        s2 = set(int(x) for x in T[t2]) - {v}
        if not (s1 & s2):
            return False
        if (p1 in [int(x) for x in T[t1]]) and (p1 in [int(x) for x in T[t2]]):
            return False  # 跨路径边
        return True

    compL = {L0}
    dq = [L0]
    while dq:
        t1 = dq.pop()
        for t2 in tris:
            if t2 in compL:
                continue
            if adj_at(t1, t2):
                compL.add(t2)
                dq.append(t2)
    if R0 in compL:
        raise RuntimeError('cut_path: p0 fan comp contains R0')
    if len(compL) == len(tris):
        raise RuntimeError('cut_path: p0 fan comp full')
    for ti in tris:
        assign(ti, 0 if ti in compL else 1)

    dup = {}
    for i in range(k - 1):
        dup[path[i]] = nv + i
    P2 = np.vstack([P, P[[path[i] for i in range(k - 1)]]])
    T2 = T.copy()
    ndup = 0
    for ti, t in enumerate(T):
        if not any(int(v) in dup for v in t):
            continue
        s = side.get(ti, None)
        if s is None:
            raise RuntimeError('cut_path: tri %d path tri no side' % ti)
        if s == 1:
            for c in range(3):
                vv = int(t[c])
                if vv in dup:
                    T2[ti, c] = dup[vv]
            ndup += 1
    return P2, T2, dup, ndup


def weld_local(P, T, tol=1e-4):
    from scipy.spatial import cKDTree
    kt = cKDTree(P)
    pairs = kt.query_pairs(tol)
    par = np.arange(len(P))
    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]; x = par[x]
        return x
    for a, b in pairs:
        ra, rb = find(a), find(b)
        if ra != rb:
            par[rb] = ra
    root = np.array([find(i) for i in range(len(P))])
    uniq = sorted(set(root.tolist()))
    remap = {r: i for i, r in enumerate(uniq)}
    newid = np.array([remap[r] for r in root])
    Pn = P[uniq]
    Tn = []
    seen = set()
    for t in T:
        a, b, c = (int(newid[t[0]]), int(newid[t[1]]), int(newid[t[2]]))
        if a == b or b == c or a == c:
            continue
        key = tuple(sorted((a, b, c)))
        if key in seen:
            continue
        seen.add(key); Tn.append([a, b, c])
    return Pn, np.array(Tn, np.int64), newid, len(uniq)
