# -*- coding: utf-8 -*-
"""接缝/裂缝的有序缝合（拉链）+ 静置像素局限门禁。

三个子命令：

  profile   边界环**宽度剖面**分类
            对每个闭合边界环，假设它是对折的自镜像缝（V[i] ≈ V[(N-i) mod N]），沿环量
            d(i) = |V[i] - V[(2s-i) mod N]|（s 取使折叠占比最大的镜像轴）：
              d < --fold-mm            → 两侧重合：零面积折叠缝
              --fold-mm ~ --gap-mm     → 两侧将合未合：窄缝（可桥接）
              d > --gap-mm             → 两侧分开：真实开口
            判据按**环长占比**给（不是顶点数占比），并给出最长连续折叠段/最长连续开口段。
            分类结论：设计开口（源侧本来就有）/ 管线缝（源侧没有）/ 零面积折叠。

  zip       有序拉链，三种模式
            fold    重合焊：只焊「每一对都 ≤ --tol-mm」的自镜像折叠缝（零宽缝）
            bridge  桥接：允许缝宽到 --gap-mm，对每一段连续 ≤ gap 的镜像对做桥接
                    （成对顶点移到中点后合并；< --min-pairs 的碎段不动；比 gap 宽的留原样）
            back    回焊：把缺陷环上的顶点**单向**塌到锚环（设计开口环）顶点上，锚顶点
                    一个字节都不许动 —— 这样锚环（源设计意图）保持原样
            三种模式共用一套合并/门禁：锚顶点优先、同一三角形内两点不合并、figure-8 不许变多、
            锚环逐顶点字节相同、权重和。
            退化三角形：--degenerate refuse 拒绝会造成退化的合并（三角形数不变）/ drop 允许
            合并并丢掉退化三角形（默认：fold/back 用 refuse，bridge 用 drop）。

  pxgate    静置像素局限门禁（一张 before / 一张 after，同机位同尺寸）
            掩码从 **before** 图推（裂缝掩码，口径同 tools/cloth_crack_view.py mask），膨胀后
            把差异像素分成掩码内 / 掩码外；再做**抗锯齿对照**：
              * 衣物内部（掩码外缘再内缩 --aa-band px）差异必须为 0；
              * 掩码外差异里有多少落在轮廓 AA 带（衣物边缘 ± --aa-band px）；
              * ±--shift px 整数位移搜索：若 1 px 级轮廓位移就能把差异消掉大半，
                该差异是采样/深度排序而不是几何裂缝。
            ⚠️ 局限（实测）：静置像素差**有内容下限**——薄三角/重合顶点去重会改变深度排序，
            使轮廓 AA 带翻转 1 px；衣物内部恒为 0。因此本门禁**只能证伪**（差异全在 AA 带 →
            不能据此判"修复无效"），不能单独作录取依据；几何类判据（截面环数、figure-8、
            面积变化）与源对照渲染才是主判据。

用法：
  python tools/cloth_seam_zip.py profile --mesh m.npz --out prof.json
  python tools/cloth_seam_zip.py zip --mesh m.npz --mode bridge --gap-mm 0.1 --out z.npz --report z.json
  python tools/cloth_seam_zip.py pxgate --before a.png --after b.png --out px.json
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MM = 1e-3


# ------------------------------------------------------------------ 网格基础 ------------
def load_npz(p):
    z = np.load(p, allow_pickle=True)
    return {k: z[k] for k in z.files}


def edge_array(tri):
    """唯一无向边 + 每条边的使用次数（1 = 边界边）。"""
    e = np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    uq, inv, cnt = np.unique(e, axis=0, return_inverse=True, return_counts=True)
    return uq, inv.reshape(3, -1).T, cnt


def tri_areas(pos, tri):
    a, b, c = pos[tri[:, 0]], pos[tri[:, 1]], pos[tri[:, 2]]
    return 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)


def boundary_loops(pos, tri):
    """边界边串成环，返回每环的顶点序列与形状统计（周长/中心/包盒/面积/细长比）。"""
    e, _inv, cnt = edge_array(tri)
    be = e[cnt == 1]
    adj = {}
    for i, (a, b) in enumerate(be):
        adj.setdefault(int(a), []).append(i)
        adj.setdefault(int(b), []).append(i)
    used = np.zeros(len(be), bool)
    loops = []
    for s in range(len(be)):
        if used[s]:
            continue
        chain = []
        v0, v1 = be[s]
        chain.append((int(v0), int(v1)))
        used[s] = True
        cur = int(v1)
        closed = False
        for _ in range(len(be)):
            nxt = [i for i in adj.get(cur, []) if not used[i]]
            if not nxt:
                closed = (cur == chain[0][0])
                break
            i = nxt[0]
            used[i] = True
            a, b = be[i]
            nv = int(b) if int(a) == cur else int(a)
            chain.append((cur, nv))
            cur = nv
            if cur == chain[0][0]:
                closed = True
                break
        verts = [chain[0][0]] + [c[1] for c in chain]
        if closed and len(verts) > 1 and verts[-1] == verts[0]:
            verts = verts[:-1]
        P = pos[verts]
        seg = np.linalg.norm(np.diff(P, axis=0, append=P[:1] if closed else P[-1:]), axis=1)
        perim = float(seg.sum())
        centre = P.mean(0)
        mn, mx = P.min(0), P.max(0)
        area = 0.0
        if len(P) >= 3:
            Q = P - centre
            _u, _s, vt = np.linalg.svd(Q, full_matrices=False)
            xy = Q @ vt[:2].T
            x, y = xy[:, 0], xy[:, 1]
            area = abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) * 0.5
        loops.append(dict(closed=bool(closed), verts=[int(v) for v in verts],
                          perimeter_mm=round(perim / MM, 3),
                          centre_mm=[round(float(v) / MM, 2) for v in centre],
                          extent_mm=[round(float(v) / MM, 2) for v in (mx - mn)],
                          enclosed_area_mm2=round(area / MM ** 2, 2),
                          thinness=round((area / (perim * perim)) if perim > 0 else 0.0, 5),
                          min_edge_mm=round(float(seg.min()) / MM, 3) if len(seg) else 0.0))
    return loops


def classify_loop(L):
    """按形状分类（不涉及源对照）：设计开口候选 / 零面积折叠 / 小环 / 细长环。"""
    if not L["closed"]:
        return "异常:未闭合边界(open chain)"
    if L["enclosed_area_mm2"] < 1e-3 and L["perimeter_mm"] > 20:
        return "异常:零面积折叠缝"
    if L["enclosed_area_mm2"] < 20.0:
        return "异常:小环(<20mm2)"
    if L["thinness"] < 0.004 and L["perimeter_mm"] > 50:
        return "异常:细长环(sliver)"
    return "设计开口候选"


def fig8_count(pos, tri):
    """boundary 顶点中度数 != 2 的个数（>0 = figure-8 夹点）。"""
    e, _inv, cnt = edge_array(tri)
    be = e[cnt == 1]
    deg = np.zeros(len(pos), np.int64)
    np.add.at(deg, be.reshape(-1), 1)
    bv = np.unique(be.reshape(-1))
    return int((deg[bv] != 2).sum())


def src_tags(step0):
    """源对照表：{(perim_mm, centre_mm) -> src 标签}；src == 'pipeline_introduced' 即源侧没有。"""
    out = {}
    if not step0:
        return out
    doc = json.load(open(step0, encoding="utf-8"))
    for r in doc.get("rows", []):
        out[(round(r["perim_mm"], 2), tuple(round(x, 1) for x in r["centre_mm"]))] = r["src"]
    return out


def tag_of(L, tags):
    if not tags:
        return None
    k = (round(L["perimeter_mm"], 2), tuple(round(x, 1) for x in L["centre_mm"]))
    if k in tags:
        return tags[k]
    best = None
    for (pk, pc), s in tags.items():
        d = abs(pk - L["perimeter_mm"]) + 30 * float(np.linalg.norm(np.array(pc) - np.array(L["centre_mm"])))
        if best is None or d < best[0]:
            best = (d, s)
    return best[1] if best and best[0] < 60 else "?"


# ------------------------------------------------------------------ 宽度剖面 ------------
def width_profile(pos, V, tol_fold, tol_gap):
    """自镜像折叠剖面：d(i) 的环长加权分布 + 最长连续段。返回 None 表示环太小。"""
    V = np.asarray(V, np.int64)
    N = len(V)
    P = pos[V]
    seg = np.linalg.norm(P - np.roll(P, -1, axis=0), axis=1)
    tot = float(seg.sum())
    if N < 4 or tot <= 0:
        return None
    w = (seg + np.roll(seg, 1)) / 2.0            # 每个顶点的环长权重
    wsum = float(w.sum())

    def reflect(s):
        d = np.full(N, np.inf)
        for i in range(N):
            j = (2 * s - i) % N
            if j == i or j == (i + 1) % N or i == (j + 1) % N:
                continue
            d[i] = float(np.linalg.norm(P[i] - P[j]))
        return d

    best = None
    for s in range(N):                            # 环的 0 号顶点不一定在折尖，要搜镜像轴
        d = reflect(s)
        share = float(w[d < tol_fold].sum() / wsum)
        if best is None or share > best[0]:
            best = (share, s, d)
    _, s_best, d = best
    m_fold = d < tol_fold
    m_mid = (d >= tol_fold) & (d <= tol_gap)
    m_gap = d > tol_gap
    frac = lambda m: float(w[m].sum() / wsum)  # noqa: E731

    def longest(m):
        best = cur = 0.0
        for k in range(2 * N):
            idx = k % N
            if m[idx]:
                cur += w[idx]
                best = max(best, cur)
            else:
                cur = 0.0
        return best

    finite = d[np.isfinite(d)]
    return dict(N=int(N), perim_mm=round(tot / MM, 2),
                share_fold=round(frac(m_fold), 4),
                share_mid=round(frac(m_mid), 4),
                share_open=round(frac(m_gap), 4),
                d_p50_mm=round(float(np.median(finite)) / MM, 4) if len(finite) else None,
                d_p90_mm=round(float(np.percentile(finite, 90)) / MM, 4) if len(finite) else None,
                d_max_mm=round(float(finite.max()) / MM, 3) if len(finite) else None,
                longest_fold_mm=round(longest(m_fold) / MM, 2),
                longest_open_mm=round(longest(m_gap) / MM, 2),
                best_axis=int(s_best))


def verdict_of_profile(pr, tol_fold):
    """由剖面给结论：全折叠 = 零面积折叠缝；主要折叠但没全重合 = 窄缝；主要分开 = 真实开口。"""
    if pr["share_fold"] >= 0.95:
        return "零面积折叠缝"
    if pr["share_fold"] >= 0.5:
        return "窄缝(可桥接)"
    if pr["share_open"] >= 0.5:
        return "真实开口"
    return "混合"


# ------------------------------------------------------------------ 拉链配对 ------------
def fold_pairs(pos, V, tol):
    """自镜像配对（重合焊用）：返回 (pairs, best_axis, 折叠占比)。"""
    n = len(V)
    if n < 4:
        return [], None, 0.0
    P = pos[V]
    best = (0, None, None)
    for k in range(n):
        d = np.full(n, np.inf)
        for i in range(n):
            j = (k - i) % n
            if j == i or j == (i + 1) % n or i == (j + 1) % n:
                continue
            d[i] = np.linalg.norm(P[i] - P[j])
        cnt = int((d <= tol).sum())
        if cnt > best[0]:
            best = (cnt, k, d)
    cnt, k, d = best
    if k is None:
        return [], None, 0.0
    pairs, seen = [], set()
    for i in range(n):
        j = (k - i) % n
        if j == i or j == (i + 1) % n or i == (j + 1) % n or d[i] > tol:
            continue
        key = (min(int(V[i]), int(V[j])), max(int(V[i]), int(V[j])))
        if key in seen:
            continue
        seen.add(key)
        pairs.append(key)
    return pairs, k, len(pairs) * 2.0 / n


def mirror_pairs(pos, V, gap_tol):
    """桥接用的镜像配对：按「环长加权的可桥接占比」选最优轴，配对按 i 升序。"""
    V = np.asarray(V, np.int64)
    N = len(V)
    P = pos[V]
    seg = np.linalg.norm(P - np.roll(P, -1, axis=0), axis=1)
    w = (seg + np.roll(seg, 1)) / 2.0
    wsum = float(w.sum()) or 1.0
    best = None
    for s in range(N):
        prs, ds, ws = [], [], []
        for i in range(N):
            j = (2 * s - i) % N
            if j <= i:
                continue
            if j == i + 1 or (i == 0 and j == N - 1):
                continue                          # 相邻顶点不是有意义的配对
            d = float(np.linalg.norm(P[i] - P[j]))
            prs.append((int(V[i]), int(V[j])))
            ds.append(d)
            ws.append(float(w[i]))
        if not prs:
            continue
        share = sum(wv for wv, d in zip(ws, ds) if d <= gap_tol) / wsum
        key = (share, -max(ds))
        if best is None or key > best[0]:
            best = (key, s, prs, ds, ws)
    if best is None:
        return [], None, [], []
    _key, s, prs, ds, ws = best
    return prs, s, ds, ws


def runs_of(pairs, bridged):
    """连续可桥接的索引段（碎段长度 < --min-pairs 会被丢掉）。"""
    out, cur = [], []
    for k, ok in enumerate(bridged):
        if ok:
            cur.append(k)
        elif cur:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def lcs_monotone(pairs):
    """只保留沿伙伴链单调的那一段（拉链顺序；跨缝乱配会被剔掉）。"""
    if len(pairs) <= 1:
        return pairs
    best = []
    for sgn in (1, -1):
        dp = [1] * len(pairs)
        prev = [-1] * len(pairs)
        for a in range(len(pairs)):
            for b in range(a):
                if sgn * (pairs[a][2] - pairs[b][2]) > 0 and dp[b] + 1 > dp[a]:
                    dp[a] = dp[b] + 1
                    prev[a] = b
        tail = int(np.argmax(dp))
        run = []
        while tail >= 0:
            run.append(pairs[tail])
            tail = prev[tail]
        if len(run) > len(best):
            best = run[::-1]
    return best


# ------------------------------------------------------------------ 合并 ----------------
def collapse_zero_edges(pos, nrm, uv, W, BI, tri, thr=0.01 * MM):
    """零长度边先合并（不合并的话后面所有配对都会被这些点搅乱）。"""
    e = np.unique(np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), 1), axis=0)
    L = np.linalg.norm(pos[e[:, 0]] - pos[e[:, 1]], axis=1)
    par = list(range(len(pos)))

    def f(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    n_merge = 0
    for (i, j), l in zip(e[L < thr], L[L < thr]):
        ri, rj = f(int(i)), f(int(j))
        if ri != rj:
            par[rj] = ri
            n_merge += 1
    if n_merge == 0:
        return pos, nrm, uv, W, BI, tri, dict(merged_pairs=0, removed_tris=0, newi=None)
    grp = {}
    for v in range(len(pos)):
        grp.setdefault(f(v), []).append(v)
    newi = np.arange(len(pos))
    pos2, nrm2, uv2, W2, BI2 = pos.copy(), nrm.copy(), uv.copy(), W.copy(), BI.copy()
    for g in grp.values():
        if len(g) < 2:
            continue
        rep = g[0]
        for x in g:
            newi[x] = rep
        pos2[rep] = pos[g].mean(0)
        nn = nrm[g].mean(0)
        nrm2[rep] = nn / max(np.linalg.norm(nn), 1e-12)
        acc = {}
        for x in g:
            for s in range(4):
                acc[int(BI[x, s])] = acc.get(int(BI[x, s]), 0.0) + float(W[x, s])
        top = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
        ssum = sum(v for _, v in top) or 1.0
        W2[rep] = 0
        BI2[rep] = 0
        for s2, (b, w) in enumerate(top):
            BI2[rep, s2] = b
            W2[rep, s2] = w / ssum
    t2 = newi[tri]
    bad = (t2[:, 0] == t2[:, 1]) | (t2[:, 1] == t2[:, 2]) | (t2[:, 0] == t2[:, 2])
    n_rm = int(bad.sum())
    t2 = t2[~bad]
    keep = np.unique(t2)
    comp = -np.ones(len(pos), np.int64)
    comp[keep] = np.arange(len(keep))
    return (pos2[keep], nrm2[keep], uv2[keep], W2[keep], BI2[keep], comp[t2],
            dict(merged_pairs=int(n_merge), removed_tris=n_rm, newi=comp))


def apply_plan(pos, nrm, uv, W, BI, tri, plan, anchor_v, degenerate="refuse"):
    """执行配对合并。anchor_v 里的顶点（锚环 = 设计开口）永不被改写，且优先当代表点。"""
    par = list(range(len(pos)))

    def f(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for i, j, _c in plan:
        ri, rj = f(int(i)), f(int(j))
        if ri == rj:
            continue
        if ri in anchor_v and rj in anchor_v:
            continue                          # 两个锚点绝不合并
        par[rj] = ri
    grp = {}
    for v in range(len(pos)):
        grp.setdefault(f(v), []).append(v)
    groups = [g for g in grp.values() if len(g) > 1]

    tri_has = [set(int(x) for x in t) for t in tri]
    ok_groups, refused = [], []
    for g in groups:
        gs = set(g)
        shares_tri = any(len(gs & t) >= 2 for t in tri_has)
        if sum(1 for x in g if x in anchor_v) > 1:
            refused.append(dict(group=g, why="两个锚点"))
            continue
        if shares_tri and degenerate == "refuse":
            refused.append(dict(group=g, why="会同三角形退化"))
            continue
        ok_groups.append(g)

    area = tri_areas(pos, tri)
    varea = np.zeros(len(pos))
    for k3 in range(3):
        np.add.at(varea, tri[:, k3], area / 3.0)
    newi = np.arange(len(pos))
    pos2, nrm2, uv2, W2, BI2 = pos.copy(), nrm.copy(), uv.copy(), W.copy(), BI.copy()
    n_anchor_kept = 0
    uv_jump = []
    for g in ok_groups:
        dg = [x for x in g if x in anchor_v]
        if dg:                            # 单向回焊：锚顶点属性、位置一律不动
            rep_v = dg[0]
            n_anchor_kept += 1
            for x in g:
                newi[x] = rep_v
            continue
        rep_v = g[int(np.argmax(varea[g]))]
        for x in g:
            newi[x] = rep_v
        pos2[rep_v] = pos[g].mean(0)
        nn = nrm[g].mean(0)
        nrm2[rep_v] = nn / max(np.linalg.norm(nn), 1e-12)
        uv2[rep_v] = uv[rep_v]
        uv_jump.append(float(np.abs(uv[g] - uv[rep_v]).max()))
        acc = {}
        for x in g:
            for s in range(4):
                acc[int(BI[x, s])] = acc.get(int(BI[x, s]), 0.0) + float(W[x, s])
        top = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
        ssum = sum(v for _, v in top) or 1.0
        W2[rep_v] = 0
        BI2[rep_v] = 0
        for s2, (b, w) in enumerate(top):
            BI2[rep_v, s2] = b
            W2[rep_v, s2] = w / ssum

    t2 = newi[tri]
    deg_mask = (t2[:, 0] == t2[:, 1]) | (t2[:, 1] == t2[:, 2]) | (t2[:, 0] == t2[:, 2])
    n_deg = int(deg_mask.sum())
    area_dropped = float(area[deg_mask].sum())
    t2 = t2[~deg_mask]
    keep = np.unique(t2)
    comp = -np.ones(len(pos), np.int64)
    comp[keep] = np.arange(len(keep))
    oW = W2[keep]
    oW = oW / np.maximum(oW.sum(1, keepdims=True), 1e-12)
    st = dict(n_groups=len(groups), n_applied=len(ok_groups),
              refused=[dict(n=len(r["group"]), why=r["why"]) for r in refused],
              n_anchor_kept=n_anchor_kept, deg_tris_dropped=n_deg,
              area_dropped_mm2=round(area_dropped / MM ** 2, 4),
              uv_jump_p50=round(float(np.median(uv_jump)), 5) if uv_jump else 0.0,
              uv_jump_max=round(max(uv_jump), 5) if uv_jump else 0.0,
              vmap=[int(comp[int(newi[v])]) for v in range(len(newi))])
    return (pos2[keep], nrm2[keep], uv2[keep], oW, BI2[keep], comp[t2].reshape(-1),
            groups, st)


def save_npz(path, base, pos, nrm, uv, W, BI, tri):
    out = dict(base)
    out.update(positions=pos, normals=nrm, uv0=uv, weights=W,
               bone_indices=np.asarray(BI, np.float64), triangles=np.asarray(tri, np.int32))
    np.savez(path, **out)


def update_fit(fit_path, out_path, pos, uv, tri, keep_map, groups, anchor_v, varea):
    """同步 *.fit.json（成对文件）：positions/uv0/triangles/weights4/tri_mat 一起搬。"""
    fit = json.load(open(fit_path, encoding="utf-8"))
    fw = fit["weights4"]
    gmap = {}
    for g in groups:
        dg = [x for x in g if x in anchor_v]
        rep_v = dg[0] if dg else g[int(np.argmax(varea[g]))]
        for x in g:
            gmap[x] = (g, rep_v, bool(dg))
    nf = []
    for i in range(len(keep_map)):
        if i not in gmap:
            if keep_map[i] != i:
                continue
            nf.append([[float(w), n] for w, n in fw[i]])
            continue
        g, rep_v, is_anchor = gmap[i]
        if i != rep_v:
            continue
        if is_anchor:
            nf.append([[float(w), n] for w, n in fw[rep_v]])
            continue
        acc = {}
        for x in g:
            for w, n in fw[x]:
                acc[n] = acc.get(n, 0.0) + float(w)
        top = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
        ssum = sum(v for _, v in top) or 1.0
        nf.append([[v / ssum, n] for n, v in top])
    fit2 = dict(fit)
    fit2["positions"] = pos.tolist()
    fit2["uv0"] = uv.tolist()
    fit2["weights4"] = nf
    fit2["triangles"] = np.asarray(tri).reshape(-1, 3).tolist()
    if "tri_mat" in fit2 and len(fit2["tri_mat"]) >= len(tri):
        fit2["tri_mat"] = fit2["tri_mat"][:len(np.asarray(tri).reshape(-1, 3))]
    json.dump(fit2, open(out_path, "w", encoding="utf-8"), ensure_ascii=False)
    return out_path


# ------------------------------------------------------------------ 子命令 -------------
def cmd_profile(a):
    z = load_npz(a.mesh)
    pos = np.asarray(z["positions"], np.float64)
    tri = np.asarray(z["triangles"], np.int64).reshape(-1, 3)
    tags = src_tags(a.step0)
    loops = boundary_loops(pos, tri)
    rows = []
    for L in loops:
        pr = width_profile(pos, L["verts"], a.fold_mm * MM, a.gap_mm * MM)
        if pr is None:
            continue
        rows.append(dict(shape=classify_loop(L), width=verdict_of_profile(pr, a.fold_mm * MM),
                         src=tag_of(L, tags), centre_mm=L["centre_mm"], **pr))
    rows.sort(key=lambda r: -r["perim_mm"])
    rep = dict(mesh=a.mesh, tol_fold_mm=a.fold_mm, tol_gap_mm=a.gap_mm, n_loops=len(rows),
               summary=dict(design=sum(1 for r in rows if r["width"] == "真实开口"),
                            fold=sum(1 for r in rows if r["width"] == "零面积折叠缝"),
                            narrow=sum(1 for r in rows if r["width"] == "窄缝(可桥接)"),
                            mixed=sum(1 for r in rows if r["width"] == "混合")),
               rows=rows)
    if a.out:
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("== %s  %d 个边界环（fold<%.2fmm, gap>%.2fmm 判开口）"
          % (os.path.basename(a.mesh), len(rows), a.fold_mm, a.gap_mm))
    print("%-20s %-14s %8s %4s | %6s %6s %6s | %7s %7s | %-19s %7s %7s"
          % ("形状", "宽度剖面", "周长", "N", "<fold", "mid", ">gap", "d_p50", "d_max",
             "源对照", "折叠段", "开口段"))
    for r in rows:
        print("%-20s %-14s %8.2f %4d | %6.3f %6.3f %6.3f | %7.3f %7.2f | %-19s %7.1f %7.1f"
              % (r["shape"], r["width"], r["perim_mm"], r["N"], r["share_fold"], r["share_mid"],
                 r["share_open"], r["d_p50_mm"] or -1, r["d_max_mm"] or -1, r["src"] or "-",
                 r["longest_fold_mm"], r["longest_open_mm"]))
    return 0


def cmd_zip(a):
    z = load_npz(a.mesh)
    pos = np.asarray(z["positions"], np.float64)
    nrm = np.asarray(z["normals"], np.float64)
    uv = np.asarray(z["uv0"], np.float64)
    W = np.asarray(z["weights"], np.float64)
    BI = np.asarray(z["bone_indices"], np.int64)
    tri = np.asarray(z["triangles"], np.int64).reshape(-1, 3)
    tags = src_tags(a.step0)
    degenerate = a.degenerate or ("drop" if a.mode == "bridge" else "refuse")

    loops0 = boundary_loops(pos, tri)
    for L in loops0:
        L["shape"] = classify_loop(L)
        L["src"] = tag_of(L, tags)
        L["is_anchor"] = bool(a.anchor == "all" or
                              (a.anchor == "src" and L["src"] == "present_in_source") or
                              (a.anchor == "design" and L["shape"].startswith("设计")))
    rep = dict(mesh=a.mesh, mode=a.mode, params=dict(
        tol_mm=a.tol_mm, gap_mm=a.gap_mm, min_pairs=a.min_pairs, anchor=a.anchor,
        degenerate=degenerate, only=a.only, exclude=a.exclude),
        start=dict(verts=int(len(pos)), tris=int(len(tri)), loops=len(loops0),
                   design=sum(1 for L in loops0 if L["shape"].startswith("设计")),
                   abnormal=sum(1 for L in loops0 if not L["shape"].startswith("设计")),
                   fig8=fig8_count(pos, tri),
                   area_mm2=round(float(tri_areas(pos, tri).sum()) / MM ** 2, 2)))

    # 1) 零长度边先合并
    pos, nrm, uv, W, BI, tri, cst = collapse_zero_edges(pos, nrm, uv, W, BI, tri)
    rep["zero_edge_collapse"] = dict(merged_pairs=cst["merged_pairs"],
                                     removed_tris=cst["removed_tris"])
    loops = boundary_loops(pos, tri)
    for L in loops:
        L["shape"] = classify_loop(L)
        L["src"] = tag_of(L, tags)
        L["is_anchor"] = bool(a.anchor == "all" or
                              (a.anchor == "src" and L["src"] == "present_in_source") or
                              (a.anchor == "design" and L["shape"].startswith("设计")))
    base_fig8 = rep["start"]["fig8"]
    anchor_v = set()
    for L in loops:
        if L["is_anchor"]:
            anchor_v.update(int(x) for x in L["verts"])
    vloop = {}
    for i, L in enumerate(loops):
        for v in L["verts"]:
            vloop.setdefault(int(v), []).append(i)

    only = set(float(x) for x in a.only.split(",")) if a.only else None
    excl = set(float(x) for x in a.exclude.split(",")) if a.exclude else None

    # 2) 每个目标环配对
    plan, rows = [], []
    used = set()
    eset = set(map(tuple, np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), 1).tolist()))
    bgap = a.gap_mm * MM
    for L in loops:
        V = [int(x) for x in L["verts"]]
        rec = dict(shape=L["shape"], perim_mm=round(L["perimeter_mm"], 2), N=len(V),
                   centre_mm=L["centre_mm"], src=L["src"], anchor=bool(L["is_anchor"]),
                   pairs=0, merged=0, mode="", status="")
        if L["is_anchor"]:
            rec["status"] = "留(锚环)"
            rows.append(rec)
            continue
        pm = round(L["perimeter_mm"], 2)
        if (only is not None and pm not in only) or (excl is not None and pm in excl):
            rec["status"] = "留(本轮过滤)"
            rows.append(rec)
            continue
        if a.mode in ("fold", "bridge"):
            tol = (a.tol_mm if a.mode == "fold" else a.gap_mm) * MM
            if a.mode == "fold":
                prs, axis, frac = fold_pairs(pos, V, tol)
                ds = [float(np.linalg.norm(pos[i] - pos[j])) for i, j in prs]
                rec.update(mode="fold", pairs=len(prs), axis=axis, fold_share=round(frac, 4),
                           gap_max=round(max(ds) / MM, 4) if ds else None)
                if not prs or frac < 0.5:
                    rec["status"] = "留(非折叠缝)"
                else:
                    plan.extend([(i, j, "fold") for i, j in prs])
                    rec["merged"] = len(prs)
                    rec["status"] = "重合焊 %d 对(≤%.3fmm)" % (len(prs), a.tol_mm)
            else:
                prs, axis, ds, _ws = mirror_pairs(pos, V, tol)
                if not prs:
                    rec["status"] = "留(无镜像对)"
                    rows.append(rec)
                    continue
                br = [d <= tol for d in ds]
                rec.update(mode="bridge", pairs=len(prs), axis=axis,
                           bridged=int(sum(br)), runs=len(runs_of(prs, br)),
                           gap_p50=round(float(np.median([d / MM for d, b in zip(ds, br) if b])), 4)
                           if any(br) else None,
                           gap_max=round(max(ds) / MM, 4),
                           widest_open_mm=round(max([d / MM for d, b in zip(ds, br) if not b] or [0.0]), 4))
                done = []
                for run in runs_of(prs, br):
                    if len(run) < a.min_pairs:
                        continue
                    for k in run:
                        i, j = prs[k]
                        if (min(i, j), max(i, j)) in eset:
                            break        # 已被一条边连着 = 夹点，整段拒绝
                        done.append((i, j, "bridge"))
                plan.extend(done)
                rec["merged"] = len(done)
                rec["status"] = ("桥接 %d 对(≤%.2fmm)" % (len(done), a.gap_mm)) if done \
                    else "留(全部>%.2fmm)" % a.gap_mm
        else:                                  # back：单向回焊到锚环
            if not anchor_v:
                rec["status"] = "留(无锚环)"
                rows.append(rec)
                continue
            others = np.array(sorted(x for x in anchor_v if x not in set(V)))
            if not len(others):
                rec["status"] = "留(无锚点)"
                rows.append(rec)
                continue
            D = np.linalg.norm(pos[V][:, None, :] - pos[others][None, :, :], axis=2)
            nn = D.argmin(1)
            dd = D[np.arange(len(V)), nn]
            near = np.where(dd <= bgap)[0]
            cand = {}
            for i in near:
                w = int(others[int(nn[i])])
                for pl in vloop.get(w, []):
                    if loops[pl]["is_anchor"]:
                        cand.setdefault(pl, []).append((int(V[i]), w, 0))
            best = None
            for pl, prs in cand.items():
                opos = {int(v): t for t, v in enumerate(loops[pl]["verts"])}
                mono = lcs_monotone([(i, j, opos.get(j, -1)) for i, j, _ in prs])
                if best is None or len(mono) > len(best[1]):
                    best = (pl, mono)
            rec.update(mode="back", pairs=len(cand.get(best[0], [])) if best else 0,
                       anchor_loop=best[0] if best else None,
                       merged=len(best[1]) if best else 0)
            if best and best[1]:
                plan.extend([(i, j, "back") for i, j, _ in best[1]])
                rec["status"] = "回焊 %d 对到锚环 %d" % (len(best[1]), best[0])
            else:
                rec["status"] = "留(锚点>%.2fmm)" % a.gap_mm
        used.add(rec["mode"])
        rows.append(rec)

    # 3) 合并 + 门禁
    area0 = tri_areas(pos, tri)
    varea = np.zeros(len(pos))
    for k3 in range(3):
        np.add.at(varea, tri[:, k3], area0 / 3.0)
    (opos, onrm, ouv, oW, oBI, otri, groups, st) = apply_plan(
        pos, nrm, uv, W, BI, tri, plan, anchor_v, degenerate)
    loops1 = boundary_loops(opos, otri.reshape(-1, 3))
    fig8_1 = fig8_count(opos, otri.reshape(-1, 3))
    area1 = tri_areas(opos, otri.reshape(-1, 3))
    # 锚环逐顶点字节相同
    anchor_ok, anchor_move = True, 0.0
    for L in loops:
        if not L["is_anchor"]:
            continue
        for v in L["verts"]:
            nv = int(st["vmap"][int(v)])
            d = float(np.abs(opos[nv] - pos[int(v)]).max())
            anchor_move = max(anchor_move, d)
            if d != 0.0:
                anchor_ok = False
                break
    g = dict(fig8=dict(before=int(base_fig8), after=int(fig8_1),
                       not_worse=bool(fig8_1 <= base_fig8)),
             tris=dict(before=int(len(tri)), after=int(len(otri) // 3),
                       dropped=int(st["deg_tris_dropped"]),
                       area_dropped_mm2=st["area_dropped_mm2"],
                       no_new_degenerate=bool(st["deg_tris_dropped"] == 0 or
                                              st["area_dropped_mm2"] < 1e-4 * max(area0.sum() / MM ** 2, 1e-12))),
             verts=dict(before=int(len(pos)), after=int(len(opos)), groups=int(st["n_groups"]),
                        applied=int(st["n_applied"]),
                        minus_pairs=bool(len(opos) == len(pos) - st["n_groups"])),
             anchor=dict(n_anchor_kept=int(st["n_anchor_kept"]), max_move_mm=round(anchor_move / MM, 9),
                         byte_identical=bool(anchor_ok)),
             weight_sum=[round(float(oW.sum(1).min()), 7), round(float(oW.sum(1).max()), 7)],
             loops=dict(before=len(loops), after=len(loops1)),
             area=dict(before_mm2=round(float(area0.sum()) / MM ** 2, 2),
                       after_mm2=round(float(area1.sum()) / MM ** 2, 2)))
    rep.update(pairs=dict(total=len(plan),
                          by_mode={m: sum(1 for _, _, c in plan if c == m) for m in ("fold", "bridge", "back")}),
               merge=st, gates=g, rows=rows,
               groups=[[int(x) for x in gg] for gg in groups],
               group_reps=[int(gg[int(np.argmax(varea[gg]))]) for gg in groups])

    save_npz(a.out, z, opos, onrm, ouv, oW, oBI, otri)
    if a.fit and a.out_fit:
        rep["fit_json"] = update_fit(a.fit, a.out_fit, opos, ouv, otri,
                                     st["vmap"], groups, anchor_v, varea)
    if a.report:
        json.dump(rep, open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("== %s  mode=%s  (零长边合并 %d 对，丢退化 %d 个三角)"
          % (os.path.basename(a.mesh), a.mode, cst["merged_pairs"], cst["removed_tris"]))
    print("   环 %d → %d | 顶点 %d → %d（合并 %d 组，应用 %d）| 三角 %d → %d（丢 %d，面积 %.4f mm²）"
          % (len(loops), len(loops1), len(pos), len(opos), st["n_groups"], st["n_applied"],
             len(tri), len(otri) // 3, st["deg_tris_dropped"], st["area_dropped_mm2"]))
    print("   配对 %s | figure-8 %d → %d | 锚环字节相同 %s（最大移动 %.2e mm）| 权重和 [%.6f, %.6f]"
          % (rep["pairs"]["by_mode"], base_fig8, fig8_1, anchor_ok, anchor_move / MM,
             g["weight_sum"][0], g["weight_sum"][1]))
    for r in rows:
        if r["merged"] or not r["status"].startswith("留"):
            print("   %-20s 周长 %8.2f N=%3d 轴 %-4s 配对 %2d 合并 %2d → %s %s"
                  % (r["shape"], r["perim_mm"], r["N"], r.get("axis"), r["pairs"], r["merged"],
                     r["status"], r["src"] or "-"))
    print("WROTE %s" % a.out)
    return 0


def cmd_pxgate(a):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from cloth_crack_view import crack_mask, erode, dilate, load_rgb

    A = load_rgb(a.before)
    B = load_rgb(a.after)
    if A.shape != B.shape:
        raise SystemExit("尺寸不一致：%s %s" % (A.shape, B.shape))
    mask, raw, garment = crack_mask(A, a.mode, a.dilate, a.tol)
    diff = np.abs(A.astype(np.int16) - B.astype(np.int16)).max(axis=2) > a.tol_val
    gp = int(garment.sum())
    interior = erode(garment, a.aa_band)
    # AA 带 = 衣物轮廓 ±aa_band（衣物内缘带 ∪ 其外侧 aa_band 的邻域）
    inner_band = garment & ~interior
    outer_band = dilate(garment, a.aa_band) & ~garment
    aa_band = inner_band | outer_band
    d_out = diff & ~mask
    n_out = int(d_out.sum())
    n_int = int((diff & interior & ~mask).sum())
    n_aa = int((d_out & aa_band).sum())
    # 整数位移搜索：1 px 级轮廓位移能把差异消掉多少（按**全图差异**最小找位移，同时报掩码外）
    best = None
    H, W = diff.shape
    for dy in range(-a.shift, a.shift + 1):
        for dx in range(-a.shift, a.shift + 1):
            ys0, ys1 = max(0, dy), H + min(0, dy)
            xs0, xs1 = max(0, dx), W + min(0, dx)
            sh = np.zeros_like(A)
            sh[ys0:ys1, xs0:xs1] = A[ys0 - dy:ys1 - dy, xs0 - dx:xs1 - dx]
            d2 = np.abs(sh.astype(np.int16) - B.astype(np.int16)).max(axis=2) > a.tol_val
            if best is None or int(d2.sum()) < best[1]:
                best = (dict(dy=int(dy), dx=int(dx)), int(d2.sum()), int((d2 & ~mask).sum()))
    rep = dict(before=a.before, after=a.after, mode=a.mode, tol=a.tol_val, dilate=a.dilate,
               garment_px=gp, raw_mask_px=int(raw.sum()), mask_px=int(mask.sum()),
               mask_share=round(mask.sum() / max(gp, 1), 6),
               diff_px=int(diff.sum()), diff_in_mask=int((diff & mask).sum()),
               diff_outside=n_out,
               diff_outside_share=round(n_out / max(gp, 1), 6),
               diff_outside_share_of_diff=round(n_out / max(int(diff.sum()), 1), 4),
               diff_interior_no_mask=n_int,
               diff_outside_on_aa_band=n_aa,
               aa_band_share_of_outside=round(n_aa / max(n_out, 1), 4),
               aa_band_px=int(aa_band.sum()), interior_px=int(interior.sum()),
               shift_search=dict(range_px=a.shift, best=best[0],
                                 diff_all_best=int(best[1]), diff_outside_best=int(best[2]),
                                 reduction_all=round(1.0 - best[1] / max(int(diff.sum()), 1), 4)),
               gate=dict(outside_share_lt=bool(n_out / max(gp, 1) < a.max_outside),
                         interior_clean=bool(n_int == 0),
                         pass_=bool(n_out / max(gp, 1) < a.max_outside and n_int == 0)),
               limitation="静置像素差有内容下限：薄三角/重合顶点去重会改深度排序，轮廓 AA 带会翻 1 px"
                          "（衣物内部恒 0）。本门禁只能证伪（差异全在 AA 带 → 不能据此判修复无效），"
                          "不能单独作录取依据；几何判据（截面环数/figure-8/面积）与源对照渲染才是主判据。")
    if a.out:
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if a.mask_png:
        from PIL import Image
        Image.fromarray((mask * 255).astype(np.uint8)).save(a.mask_png)
    print("%-28s vs %-28s 差异 %6d px（掩码内 %6d / 掩码外 %6d = 衣物 %.4f%%）"
          % (os.path.basename(a.before), os.path.basename(a.after), rep["diff_px"],
             rep["diff_in_mask"], n_out, 100 * rep["diff_outside_share"]))
    print("   AA 对照：衣物内部差异 %d px；掩码外差异落在轮廓 AA 带 %d/%d = %.1f%%"
          % (n_int, n_aa, n_out, 100 * rep["aa_band_share_of_outside"]))
    print("   整数位移搜索 ±%d px：最佳 %s 使全图差异 %d → %d（消掉 %.1f%%），掩码外 %d → %d"
          % (a.shift, best[0], rep["diff_px"], best[1], 100 * rep["shift_search"]["reduction_all"],
             n_out, best[2]))
    ok = rep["gate"]["pass_"]
    print("   GATE 掩码外 < %.4f%% 且内部 0：%s（%.4f%%）"
          % (100 * a.max_outside, "PASS" if ok else "FAIL", 100 * rep["diff_outside_share"]))
    print("   ⚠️ 局限：%s" % rep["limitation"])
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="接缝/裂缝的有序缝合（宽度剖面分类 + 有序拉链 + 静置像素局限门禁）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
               "  python tools/cloth_seam_zip.py profile --mesh m.npz --out prof.json\n"
               "  python tools/cloth_seam_zip.py zip --mesh m.npz --mode bridge --gap-mm 0.1 \\\n"
               "      --out z.npz --report z.json [--fit m.fit.json --out-fit z.fit.json]\n"
               "  python tools/cloth_seam_zip.py pxgate --before a.png --after b.png --out px.json\n")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("profile", help="边界环宽度剖面分类")
    p.add_argument("--mesh", required=True)
    p.add_argument("--out")
    p.add_argument("--step0", help="源对照 json（rows: perim_mm/centre_mm/src）")
    p.add_argument("--fold-mm", dest="fold_mm", type=float, default=0.1, help="重合判据（默认 0.1 mm）")
    p.add_argument("--gap-mm", dest="gap_mm", type=float, default=0.5, help="开口判据（默认 0.5 mm）")
    p.set_defaults(func=cmd_profile)

    z = sub.add_parser("zip", help="有序拉链（重合焊 / 桥接 / 回焊）")
    z.add_argument("--mesh", required=True)
    z.add_argument("--mode", required=True, choices=["fold", "bridge", "back"])
    z.add_argument("--out", required=True)
    z.add_argument("--report")
    z.add_argument("--fit", help="成对的 *.fit.json（同时更新）")
    z.add_argument("--out-fit", dest="out_fit")
    z.add_argument("--tol-mm", dest="tol_mm", type=float, default=0.1,
                   help="fold 模式的配对阈值（默认 0.1 mm）")
    z.add_argument("--gap-mm", dest="gap_mm", type=float, default=2.0,
                   help="bridge/back 模式的最大缝宽（默认 2.0 mm）")
    z.add_argument("--min-pairs", dest="min_pairs", type=int, default=1,
                   help="bridge 模式碎段下限（配对数），低于此不动（默认 1）")
    z.add_argument("--anchor", default="design", choices=["design", "src", "all"],
                   help="锚环（不许动）取哪些：design=设计开口环(默认) / src=源侧本来就有 / all=全环")
    z.add_argument("--degenerate", default=None, choices=["refuse", "drop"],
                   help="退化三角形策略：refuse 拒绝合并 / drop 丢三角（默认 fold,back=refuse；bridge=drop）")
    z.add_argument("--only", help="只处理这些周长（mm，逗号分隔）")
    z.add_argument("--exclude", help="跳过这些周长（mm，逗号分隔）")
    z.add_argument("--step0", help="源对照 json")
    z.set_defaults(func=cmd_zip)

    g = sub.add_parser("pxgate", help="静置像素局限门禁（掩码外差 + AA 对照）")
    g.add_argument("--before", required=True)
    g.add_argument("--after", required=True)
    g.add_argument("--out")
    g.add_argument("--mask-png")
    g.add_argument("--mode", default="flat", choices=["flat", "game"])
    g.add_argument("--dilate", type=int, default=3)
    g.add_argument("--tol", type=float, default=12.0, help="掩码用的背景色容差（默认 12）")
    g.add_argument("--tol-val", dest="tol_val", type=int, default=8,
                   help="像素差阈值（每通道，默认 8）")
    g.add_argument("--aa-band", dest="aa_band", type=int, default=3,
                   help="轮廓 AA 带的宽度（px，默认 3）")
    g.add_argument("--shift", type=int, default=3, help="整数位移搜索半径（px，默认 3）")
    g.add_argument("--max-outside", dest="max_outside", type=float, default=0.0005,
                   help="掩码外差异占衣物的上限（默认 0.0005 = 0.05%%）")
    g.set_defaults(func=cmd_pxgate)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
