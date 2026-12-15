# -*- coding: utf-8 -*-
"""从源网格重建服装几何：定标先验 → 重合顶点归组 → 对素体最小净空贴合 → 折叠门禁。

为什么不直接信交付件的贴合结果：交付件的贴合算子把面推过头、且没有按重合顶点组处理，
结果是整体法向翻转与自相交（上衣实测 58 个翻转三角 / 12 对自交），视觉上就是裂缝和断裂。
这里的做法与 tools/cloth_fix.py 同一个骨架（一个连续法向位移场，形状保持优先），
但多了三条硬门禁和一条「重合顶点组」规则：

  * 所有按顶点图的算子（法线、平滑、位移传播）一律按**位置重合组**做。
    UV 缝把同一个空间点拆成多个顶点，各自邻域不同；按索引平滑会把它们重新拉开、
    在渲染里表现为沿缝裂开（本项目反复踩过）。
  * 位移方向 = 素体表面法向（单值、光滑），大小 = 逐顶点净空需求经拉普拉斯平滑后的值。
    只对**外表面**顶点推；内壁（顶点法向与素体法向反向）豁免，避免把里布推出去。
  * 每轮跑一次折叠门禁：翻转三角数、自交对数不得多于源自身，边长比 max 不得超限，
    组内位移必须一致。任一条不过就把该区域位移砍半重平滑（绝不硬压）。

管线
  1. p_game = s * (src @ A.T) + t     （A 由 --prior-A / --prior-json 给，冻结不重拟合）
  2. weld_groups：位置查重 -> 并查集组
  3. SurfaceQuery.signed_parity：逐顶点到素体的有符号距离 sd / 最近点 / 素体法向
  4. 外表面 = 组法向·素体法向 > 0；need = max(0, clearance - sd)，仅外表面
  5. group_smooth_scalar(need)：沿组图做 Laplacian 平滑（lam/passes 可调）
  6. P = src + n_body * need_s；重复 3..6 直到没有外表面顶点陷入，且门禁全过
  7. --fold-zip 时把「镜像对」（组间 <=0.1mm 且法向相反）回焊，删退化三角

usage:
  python tools/cloth_refit.py --src out/scratch/orig_diff/top/top_src.npz \
      --prior-s 1.309893 --prior-A xz-y --prior-t 0.000284,-0.114700,-0.028069 \
      --body work/verify/body.npz --clearance 0.0012 \
      --out out/scratch/top_fix/top_rebuilt.npz --report out/scratch/top_fix/rebuild.json \
      --fold-zip
  # 袜子：--prior-A -xzy（A=[[-1,0,0],[0,0,1],[0,-1,0]]）
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm  # noqa: E402

# ---------------------------------------------------------------- 定标先验

# 需求方给定的别名写法（别名与逐项 ±轴 解析不等价，已在此显式登记，避免误用）
#   "xz-y"  -> [[1,0,0],[0,0,1],[0,-1,0]]   逐项解析即可得到，无需别名
#   "-xzy"  -> [[-1,0,0],[0,0,1],[0,-1,0]]  逐项解析会得到 [[-1,0,0],[0,0,1],[0,1,0]]（末行 +y），
#              与需求方指定的袜子矩阵不一致，故按别名表直接给矩阵。
A_ALIAS = {"-xzy": np.array([[-1.0, 0, 0], [0, 0, 1.0], [0, -1.0, 0]])}

AXES = {"x": (0, 1.0), "y": (1, 1.0), "z": (2, 1.0)}


def parse_prior_A(txt):
    """把 "xz-y" / "-xzy" 这种三轴写法解析成 3x3 的 A。

    语法：按输出 (x, y, z) 的行顺序，每行一个 `±轴字母`，例如
      "xz-y" -> [[1,0,0],[0,0,1],[0,-1,0]]      （上衣：x->x, y->z, z->-y）
      "-xz-y"-> [[-1,0,0],[0,0,1],[0,-1,0]]     （袜子：x 镜像）
    另外登记需求方给的别名 "-xzy"，其结果就是上表那个袜子矩阵。
    """
    s = str(txt).strip().replace(",", "").replace(" ", "")
    if s in A_ALIAS:
        return A_ALIAS[s].copy()
    s = str(txt).strip().replace(",", "").replace(" ", "")
    toks = re.findall(r"[+-]?[xyzXYZ]", s)
    if len(toks) != 3 or "".join(toks) != s:
        raise SystemExit("--prior-A 要三个轴项，例如 xz-y 或 -xzy，给了 %r" % txt)
    A = np.zeros((3, 3))
    for row, term in enumerate(toks):
        sign = -1.0 if term.startswith("-") else 1.0
        ax = term[-1].lower()
        A[row, AXES[ax][0]] = sign
    return A


def load_prior(a):
    """返回 (s, A, t)。--prior-json 优先，其次 --prior-s/--prior-A/--prior-t。"""
    if a.prior_json:
        with open(a.prior_json, encoding="utf-8") as f:
            d = json.load(f)
        return float(d["s"]), np.asarray(d["A"], float), np.asarray(d["t"], float)
    if a.prior_s is None or a.prior_t is None:
        raise SystemExit("需要 --prior-s/--prior-A/--prior-t 或 --prior-json")
    A = parse_prior_A(a.prior_A) if a.prior_A else np.eye(3)
    t = np.asarray([float(x) for x in str(a.prior_t).replace(" ", "").split(",")], float)
    return float(a.prior_s), A, t


# ---------------------------------------------------------------- 源网格读取

def load_src_mesh(path):
    """读源网格：npz 兼容 pos/uv/tri 与 positions/uv0/triangles；json 同理。"""
    if path.lower().endswith(".json"):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        get = lambda *ks: next(d[k] for k in ks if k in d)  # noqa: E731
        P = np.asarray(get("positions", "pos"), np.float64)
        T = np.asarray(get("triangles", "tri"), np.int64).reshape(-1, 3)
        UV = np.asarray(get("uv0", "uv"), np.float64) if ("uv0" in d or "uv" in d) else None
        return P, T, UV
    d = np.load(path, allow_pickle=True)
    pick = lambda *ks: next(k for k in ks if k in d.files)  # noqa: E731
    P = np.asarray(d[pick("positions", "pos")], np.float64)
    T = np.asarray(d[pick("triangles", "tri")], np.int64).reshape(-1, 3)
    UV = np.asarray(d[pick("uv0", "uv")], np.float64) if ("uv0" in d.files or "uv" in d.files) else None
    return P, T, UV


# ---------------------------------------------------------------- 组 / 图 / 法线

def weld_groups(P, tol=1e-6):
    """按位置查重做并查集分组。返回 (lab, ng)：lab[i] = 第 i 个顶点所属组。

    这一步是硬规则：UV 缝处的重复顶点各自邻域不同，按索引做平滑/传位移必然把缝撕开。
    """
    P = np.asarray(P, np.float64)
    if len(P) == 0:
        return np.zeros(0, np.int64), 0
    key = np.round(P / float(tol)).astype(np.int64)
    par = np.arange(len(P))

    def find(a):
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    first = {}
    for i, k in enumerate(map(tuple, key)):
        j = first.get(k)
        if j is None:
            first[k] = i
        else:
            ra, rb = find(i), find(j)
            if ra != rb:
                par[rb] = ra
    roots = np.array([find(i) for i in range(len(P))])
    _, inv = np.unique(roots, return_inverse=True)
    return inv.astype(np.int64), int(inv.max()) + 1 if len(inv) else 0


def unique_edges(T):
    return np.unique(np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1),
                     axis=0)


def group_edges(T, lab):
    """(顶点边, 组边)：组边去掉两端同组的（组内边在平滑里没意义）。"""
    E = unique_edges(T)
    gu, gv = lab[E[:, 0]], lab[E[:, 1]]
    m = gu != gv
    return E, np.stack([gu[m], gv[m]], axis=1)


def group_normals(P, T, lab, ng):
    """面积加权顶点法向 -> 按组平均 -> 归一。返回 (ng, 3)。"""
    P = np.asarray(P, np.float64)
    fn = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
    vn = np.zeros_like(P)
    for i in range(3):
        np.add.at(vn, T[:, i], fn)
    ga = np.zeros((ng, 3))
    cnt = np.zeros(ng)
    np.add.at(ga, lab, vn)
    np.add.at(cnt, lab, 1)
    ga /= np.maximum(cnt, 1)[:, None]
    ln = np.linalg.norm(ga, axis=1)
    ln[ln < 1e-12] = 1.0
    return ga / ln[:, None]


def group_mean_scalar(vals, lab, ng):
    s = np.zeros(ng)
    c = np.zeros(ng)
    np.add.at(s, lab, vals)
    np.add.at(c, lab, 1)
    return s / np.maximum(c, 1)


def group_smooth_scalar(vals, E, lab, ng, lam=0.5, passes=30, ret="vertex"):
    """把逐顶点标量投到组图上做 Laplacian 平滑。

    与 tools/glove_sock.group_smooth 同一口径：邻域平均用 degree 归一（否则 30 轮必发散），
    lam=0.5 的松弛写法 ga = (1-lam)*ga + lam*avg。
    vals 可以是逐顶点（长度 = 顶点数）或逐组（长度 = ng）；ret="vertex" 时广播回顶点。
    """
    gu, gv = lab[E[:, 0]], lab[E[:, 1]]
    m = gu != gv
    GE = np.stack([gu[m], gv[m]], axis=1)
    ga = (np.asarray(vals, float).copy() if len(np.asarray(vals).reshape(-1)) == ng
          else group_mean_scalar(np.asarray(vals, float), lab, ng))
    if passes <= 0 or len(GE) == 0:
        return ga[lab] if ret == "vertex" else ga
    for _ in range(int(passes)):
        s = np.zeros(ng)
        c = np.zeros(ng)
        np.add.at(s, GE[:, 0], ga[GE[:, 1]])
        np.add.at(s, GE[:, 1], ga[GE[:, 0]])
        np.add.at(c, GE[:, 0], 1)
        np.add.at(c, GE[:, 1], 1)
        ga = (1.0 - lam) * ga + lam * (s / np.maximum(c, 1))
    return ga[lab] if ret == "vertex" else ga


# ---------------------------------------------------------------- 三角-三角相交

def _seg_interval(P2, d):
    """三角形与另一三角形平面的交线在两投影轴上的区间 (lo,hi)；不穿过平面时 ok=False。"""
    n = len(P2)
    lo = np.full((n, 2), np.nan)
    hi = np.full((n, 2), np.nan)
    got = np.zeros(n, bool)
    for i in range(3):
        j = (i + 1) % 3
        dp, dq = d[:, i], d[:, j]
        cross = ((dp > 0) & (dq <= 0)) | ((dp <= 0) & (dq > 0))
        den = np.where(np.abs(dp - dq) < 1e-300, 1.0, dp - dq)
        tt = np.where(cross, dp / den, 0.0)
        pnt = P2[:, i] + tt[:, None] * (P2[:, j] - P2[:, i])
        lo = np.where(cross[:, None] & ~got[:, None], pnt,
                      np.where(cross[:, None], np.minimum(lo, pnt), lo))
        hi = np.where(cross[:, None] & ~got[:, None], pnt,
                      np.where(cross[:, None], np.maximum(hi, pnt), hi))
        got |= cross
    return lo, hi, got


def tri_tri_hit(A, B, eps=1e-5):
    """逐对三角相交（Möller 平面法，向量化）。共面/只切一点不算相交。"""
    A0, A1, A2 = A[:, 0], A[:, 1], A[:, 2]
    B0, B1, B2 = B[:, 0], B[:, 1], B[:, 2]
    nB = np.cross(B1 - B0, B2 - B0)
    nA = np.cross(A1 - A0, A2 - A0)
    with np.errstate(invalid="ignore"):
        d0 = np.einsum("ij,ij->i", A0 - B0, nB)
        d1 = np.einsum("ij,ij->i", A1 - B0, nB)
        d2 = np.einsum("ij,ij->i", A2 - B0, nB)
        e0 = np.einsum("ij,ij->i", B0 - A0, nA)
        e1 = np.einsum("ij,ij->i", B1 - A0, nA)
        e2 = np.einsum("ij,ij->i", B2 - A0, nA)
        sameA = ((d0 > 0) & (d1 > 0) & (d2 > 0)) | ((d0 < 0) & (d1 < 0) & (d2 < 0))
        sameB = ((e0 > 0) & (e1 > 0) & (e2 > 0)) | ((e0 < 0) & (e1 < 0) & (e2 < 0))
        D = np.cross(nA, nB)
        ax = np.argmax(np.abs(D), axis=1)
        k1, k2 = (ax + 1) % 3, (ax + 2) % 3
        rr = np.arange(len(ax))

        def P2(X):
            return np.stack([X[rr, k1], X[rr, k2]], axis=1)

        loA, hiA, okA = _seg_interval(np.stack([P2(A0), P2(A1), P2(A2)], axis=1),
                                      np.stack([d0, d1, d2], axis=1))
        loB, hiB, okB = _seg_interval(np.stack([P2(B0), P2(B1), P2(B2)], axis=1),
                                      np.stack([e0, e1, e2], axis=1))
        out = np.zeros(len(A), bool)
        for c in (0, 1):
            out |= (np.maximum(loA[:, c], loB[:, c]) < np.minimum(hiA[:, c], hiB[:, c]) - eps)
    return np.nan_to_num((out & okA & okB & ~sameA & ~sameB).astype(float)).astype(bool)


def self_intersections(P, T, sel=None):
    """网格自身三角相交对（排除共享顶点/共点相邻对）。返回 (k,2) 三角索引。"""
    ids = np.flatnonzero(sel) if sel is not None else np.arange(len(T))
    V3 = P[T[ids]]
    lo, hi = V3.min(axis=1), V3.max(axis=1)
    Ti = T[ids]
    out = []
    n = len(ids)
    for s in range(n):
        a = np.arange(s + 1, n)
        if len(a) == 0:
            continue
        ov = np.all(lo[s] <= hi[a], axis=1) & np.all(lo[a] <= hi[s], axis=1)
        a = a[ov]
        if len(a) == 0:
            continue
        share = ((Ti[a][:, :, None] == Ti[s][None, None, :]).any(axis=2)).any(axis=1)
        a = a[~share]
        if len(a) == 0:
            continue
        vv = np.linalg.norm(V3[s][None, :, None, :] - V3[a][:, None, :, :], axis=3)
        a = a[vv.min(axis=(1, 2)) >= 2e-6]
        if len(a) == 0:
            continue
        h = tri_tri_hit(np.broadcast_to(V3[s], (len(a), 3, 3)), V3[a])
        out.extend([(int(ids[s]), int(ids[j])) for j in a[h]])
    return np.array(out, np.int64).reshape(-1, 2)


# ---------------------------------------------------------------- 折叠门禁

def _face_normals_areas(P, T):
    n = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
    ln = np.linalg.norm(n, axis=1)
    return n / np.maximum(ln, 1e-12)[:, None], 0.5 * ln


def fold_guard(P, T, srcP, srcT=None, max_edge_ratio=1.5, disp=None, lab=None, tol_deg=90.0,
               src_self_pairs=None):
    """折叠门禁读数。srcT 省略时假定三角序与 srcP 相同。

    返回 dict：
      flips / over30   新网格相对源的法向翻转三角数（夹角 > tol_deg / > 30°）
      self_pairs       新网格自相交对数；src_self_pairs 源自身自交对数（基线）
      edge / area      逐边长度比、逐三角面积比 p50/p95/max/min
      group_ok         组内位移是否一致（给了 disp/lab 才判）
      ok / fails       总判定与失败项
    """
    srcT = T if srcT is None else srcT
    nS, aS = _face_normals_areas(srcP, srcT)
    nP, aP = _face_normals_areas(P, T)
    m = min(len(nS), len(nP))
    ang = np.degrees(np.arccos(np.clip(np.einsum("ij,ij->i", nS[:m], nP[:m]), -1, 1)))
    E = unique_edges(srcT)
    l0 = np.linalg.norm(srcP[E[:, 0]] - srcP[E[:, 1]], axis=1)
    l1 = np.linalg.norm(P[E[:, 0]] - P[E[:, 1]], axis=1)
    k = l0 > 1e-12
    er = l1[k] / l0[k]
    k2 = aS[:m] > 1e-12
    ar = aP[:m][k2] / aS[:m][k2]
    sh = self_intersections(P, T)
    sh0 = int(src_self_pairs) if src_self_pairs is not None else int(len(self_intersections(srcP, srcT)))
    flip_ids = np.flatnonzero(ang > tol_deg)
    bad_e = E[k][er > max_edge_ratio] if len(er) else np.zeros((0, 2), np.int64)
    q = lambda v, p: float(np.percentile(v, p)) if len(v) else float("nan")  # noqa: E731
    rec = dict(flips=int((ang > tol_deg).sum()), over30=int((ang > 30.0).sum()),
               angle_max_deg=float(np.nanmax(ang)) if len(ang) else 0.0,
               self_pairs=int(len(sh)), src_self_pairs=int(sh0),
               edge=dict(p50=q(er, 50), p95=q(er, 95), max=float(er.max()) if len(er) else 1.0,
                         min=float(er.min()) if len(er) else 1.0),
               area=dict(p50=q(ar, 50), p95=q(ar, 95), max=float(ar.max()) if len(ar) else 1.0,
                         min=float(ar.min()) if len(ar) else 1.0),
               self_pairs_arr=sh, flip_tri=flip_ids, bad_edges=bad_e)
    if disp is not None and lab is not None:
        # 逐组标量位移广播回顶点，组内必然一致（构造保证，这里只留读数位）
        rec["group_ok"] = bool(np.isfinite(np.asarray(disp, float)).all())
    return rec


def gate_check(rec, flips_src, self_src, max_edge_ratio):
    """把 fold_guard 的读数压成通过/不通过。"""
    fails = []
    if rec["flips"] > flips_src:
        fails.append("flips")
    if rec["self_pairs"] > self_src:
        fails.append("self")
    if rec["edge"]["max"] > max_edge_ratio:
        fails.append("edge")
    return fails


# ---------------------------------------------------------------- 主算子

def _parse_region(txt):
    """"y<0.4" / "x>0" / "z<0.05" -> (axis, op, value)。"""
    if not txt:
        return None
    s = str(txt).replace(" ", "")
    for op in ("<=", ">=", "<", ">"):
        if op in s:
            ax, val = s.split(op, 1)
            return (ax.lower(), op, float(val))
    raise SystemExit("--only-region 写法示例：y<0.4")


def _region_mask(P, reg):
    if reg is None:
        return np.ones(len(P), bool)
    ax, op, val = reg
    col = P[:, {"x": 0, "y": 1, "z": 2}[ax]]
    return {"<": col < val, ">": col > val, "<=": col <= val, ">=": col >= val}[op]


def angular_coverage(Q, sectors=12):
    """件内角向覆盖扇区数 + 平均半径（绕件自己的 XZ 质心）。"""
    c = Q.mean(0)
    dx, dz = Q[:, 0] - c[0], Q[:, 2] - c[2]
    ang = np.degrees(np.arctan2(dz, dx)) % 360.0
    sec = np.floor(ang / (360.0 / sectors)).astype(int) % sectors
    return int(len(np.unique(sec))), float(np.hypot(dx, dz).mean()), c


def classify_components(P, T, sq, min_sectors=10, ring_ratio=0.6, sectors=12, log=print):
    """按 common/04 “附件先分类再定判据”把网格分成：主壳 / 环件 / 飘带蝴蝶结散件。

    判据：
      * 主壳 = 顶点数最大且角向覆盖 >= min_sectors 扇区的件；
        若没有任何件达到扇区门槛（前/后片分家的衣服常见），退回“顶点数最大”的件作主壳，并标注。
      * 环件 = 角向覆盖 >= min_sectors 且平均半径 >= ring_ratio × 宿主截面半径。
      * 其余（含薄壳双面件、飘带、蝴蝶结）= 附件，一律刚体落位，不逐顶点推。
    宿主 = 主壳；宿主截面半径 = 主壳在环件 y 范围内绕主壳轴的平均半径。
    """
    clab, cnt = hm.components(len(P), T)
    info = []
    for ci in range(len(cnt)):
        v = np.flatnonzero(clab == ci)
        Q = P[v]
        cov, rad, c = angular_coverage(Q, sectors)
        sd, *_ = sq.signed_parity(Q)
        info.append(dict(comp=int(ci), verts=int(len(v)),
                         centroid=[round(float(x), 6) for x in c], radius=round(rad, 6),
                         sectors=int(cov),
                         bbox=[[round(float(x), 6) for x in Q.min(0)],
                               [round(float(x), 6) for x in Q.max(0)]],
                         sd_min_mm=round(float(sd.min() * 1000), 2),
                         n_below=int((sd < 0).sum()), idx=v))
    oksec = [r for r in info if r["sectors"] >= int(min_sectors)]
    if oksec:
        shell = max(oksec, key=lambda r: r["verts"])
        fallback = False
    else:
        shell = max(info, key=lambda r: r["verts"])
        fallback = True
    hv = shell["idx"]
    hc = shell["centroid"]
    hy = P[hv, 1]
    hr = np.hypot(P[hv, 0] - hc[0], P[hv, 2] - hc[2])
    for r in info:
        if r["comp"] == shell["comp"]:
            r["cls"] = "shell"
            continue
        ymid = r["centroid"][1]
        sel = np.abs(hy - ymid) <= 0.03
        host_r = float(np.median(hr[sel])) if sel.any() else float(np.median(hr))
        r["host_r"] = host_r
        r["cls"] = ("ring" if (r["sectors"] >= int(min_sectors)
                                and r["radius"] >= float(ring_ratio) * max(host_r, 1e-9))
                    else "accessory")
    info.sort(key=lambda r: -r["verts"])
    log("分件: %d 件；主壳=#%d(%d v, %d/%d 扇区%s)；环件 %d 件；附件 %d 件"
        % (len(info), shell["comp"], shell["verts"], shell["sectors"], sectors,
           "，无件达扇区门槛->退回最大件" if fallback else "",
           sum(1 for r in info if r["cls"] == "ring"),
           sum(1 for r in info if r["cls"] == "accessory")))
    log("  id  顶点  扇区  类别      bbox_y               质心(x,y,z)             径向均值   sd_min  <0点")
    for r in info[:16]:
        log("  %-3d %4d  %2d/%d  %-9s y[%.3f,%.3f]  (%6.3f,%6.3f,%6.3f)  %7.4f  %7.2f %4d"
            % (r["comp"], r["verts"], r["sectors"], sectors, r["cls"],
               r["bbox"][0][1], r["bbox"][1][1], *r["centroid"], r["radius"],
               r["sd_min_mm"], r["n_below"]))
    return info, clab


def _rigid_translate(P, idx, tvec):
    P[idx] = P[idx] + np.asarray(tvec, float)


def _max_pair_drift(P0, P1, idx, cap=400, rng=None):
    """件内两两距离最大变化（m）。件大时用边 + 抽样对。"""
    n = len(idx)
    if n < 2:
        return 0.0
    if n <= cap:
        A = P0[idx]
        Ia, Ib = np.triu_indices(n, 1)
        d0 = np.linalg.norm(A[Ia] - A[Ib], axis=1)
        B = P1[idx]
        d1 = np.linalg.norm(B[Ia] - B[Ib], axis=1)
        return float(np.abs(d1 - d0).max())
    rng = np.random.default_rng(0)
    Ia = rng.integers(0, n, 8000)
    Ib = rng.integers(0, n, 8000)
    k = Ia != Ib
    Ia, Ib = Ia[k], Ib[k]
    d0 = np.linalg.norm(P0[idx][Ia] - P0[idx][Ib], axis=1)
    d1 = np.linalg.norm(P1[idx][Ia] - P1[idx][Ib], axis=1)
    return float(np.abs(d1 - d0).max())


def refit(P_src, T, bodyV, bodyT, clearance=0.0012, weld_tol=1e-6, passes=30, lam=0.5,
          max_rounds=12, max_edge_ratio=1.5, only_region=None, exempt_components=None,
          fold_zip=False, zip_tol=1e-4, zip_dot=-0.9, log=print,
          classify=True, min_sectors=10, ring_ratio=0.6, acc_clearance=0.001,
          rigid_pairs_max_mm=0.05):
    """核心：从已定标的源网格 P_src（游戏空间）做无折叠最小贴合。

    返回 dict：
      positions/triangles  最终网格（fold_zip 后为回焊网格，长度会变）
      uv_index             回焊后保留的原顶点索引（调用方据此同步 UV）
      rounds               逐轮读数
      converged            是否满足「无外表面陷入 + 门禁全过」
      residual             不收敛时的陷入顶点清单
      metrics              最终 fold_guard 读数
      disp_mm              位移统计
    """
    P_src = np.asarray(P_src, np.float64)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    lab, ng = weld_groups(P_src, weld_tol)
    log("重合顶点组: %d 顶点 -> %d 组 (tol=%.0e m)" % (len(P_src), ng, weld_tol))
    E, GE = group_edges(T, lab)
    vn = group_normals(P_src, T, lab, ng)

    sq = hm.SurfaceQuery(np.asarray(bodyV, np.float64), np.asarray(bodyT, np.int64).reshape(-1, 3))

    # ---------- 先分类：主壳 / 环件 / 附件（附件不参与逐顶点推）
    comp_info, clab = [], np.zeros(len(P_src), np.int64)
    acc_mask = np.zeros(len(P_src), bool)
    ring_mask = np.zeros(len(P_src), bool)
    shell_mask = np.zeros(len(P_src), bool)
    if classify:
        comp_info, clab = classify_components(P_src, T, sq, min_sectors=min_sectors,
                                              ring_ratio=ring_ratio, log=log)
        acc_ids = [r["comp"] for r in comp_info if r["cls"] == "accessory"]
        ring_ids = [r["comp"] for r in comp_info if r["cls"] == "ring"]
        shell_ids = [r["comp"] for r in comp_info if r["cls"] == "shell"]
        acc_mask = np.isin(clab, acc_ids)
        ring_mask = np.isin(clab, ring_ids)
        shell_mask = np.isin(clab, shell_ids)
    else:
        shell_mask[:] = True

    sd0, cp0, nb0, ti0 = sq.signed_parity(P_src)
    nb_g = np.zeros((ng, 3))
    np.add.at(nb_g, lab, nb0)
    ln = np.linalg.norm(nb_g, axis=1)
    ln[ln < 1e-12] = 1.0
    nb_g /= ln[:, None]
    outer_g = np.einsum("ij,ij->i", vn, nb_g) > 0
    outer = outer_g[lab]
    reg = _region_mask(P_src, _parse_region(only_region))
    # 附件一律豁免：不参与逐顶点净空推（否则薄壳件必自交）
    outer = outer & ~acc_mask
    if exempt_components:
        idsw = [int(x) for x in str(exempt_components).replace(" ", "").split(",") if x != ""]
        keep = ~np.isin(clab, idsw)
        outer = outer & keep
    outer_g = np.bincount(lab[outer], minlength=ng) > 0
    log("内外壁: 外表面组 %d/%d，外表面顶点 %d；区域限制 %s"
        % (int(outer_g.sum()), ng, int(outer.sum()), only_region or "无"))
    log("源 sd: 外表面 min=%.2f mm 中位=%.2f mm；陷入(<0.5mm) %d"
        % (sd0[outer].min() * 1000 if outer.any() else float("nan"),
           np.median(sd0[outer]) * 1000 if outer.any() else float("nan"),
           int((outer & (sd0 < -0.0005)).sum())))

    # 初始状态按类别分解（round1 的 buried / need 来自这里）
    def _cls_stats(mask, vec, sd, need_of=None):
        m = mask & reg
        if not m.any():
            return dict(verts=0, buried=0, sd_min_mm=float("nan"), need_max_mm=0.0)
        return dict(verts=int(m.sum()), buried=int((m & (sd < -0.0005)).sum()),
                    sd_min_mm=round(float(sd[m].min() * 1000), 2),
                    need_max_mm=round(float((need_of[m].max() if need_of is not None else 0) * 1000), 2))

    need0 = np.where(outer & reg, np.maximum(0.0, clearance - sd0), 0.0)
    acc_need0 = np.where(acc_mask & reg, np.maximum(0.0, acc_clearance - sd0), 0.0)
    decomp = dict(
        shell=_cls_stats(shell_mask & ~acc_mask, None, sd0, need0),
        ring=_cls_stats(ring_mask, None, sd0, need0),
        accessory=_cls_stats(acc_mask, None, sd0, acc_need0))
    if classify:
        log("初始分栏: 主壳 %d v / 陷入 %d / sd_min %.2f mm / need_max %.2f mm | "
            "环件 %d v / 陷入 %d | 附件 %d v / 陷入 %d / sd_min %.2f mm / need_max %.2f mm"
            % (decomp["shell"]["verts"], decomp["shell"]["buried"], decomp["shell"]["sd_min_mm"],
               decomp["shell"]["need_max_mm"], decomp["ring"]["verts"], decomp["ring"]["buried"],
               decomp["accessory"]["verts"], decomp["accessory"]["buried"],
               decomp["accessory"]["sd_min_mm"], decomp["accessory"]["need_max_mm"]))

    base = fold_guard(P_src, T, P_src)
    log("源自身基线: 翻转 %d, 自交 %d 对, 边长比 max=%.3f"
        % (base["flips"], base["self_pairs"], base["edge"]["max"]))

    P = P_src.copy()
    disp = np.zeros(ng)
    step = 1.0                                  # 持久步长：整轮都不行就砍半，成功后缓慢恢复
    NB = nb_g[lab]
    rounds = []
    converged = False
    # 位移**累加**：直接 P = src + n*need_s 在迭代时会在「已到位」与「归零」之间振荡，
    # 因为下一轮的 need 是用当前 P 量出来的（到位后 need≈0，又会把位移抽回去）。
    # 所以按轮累加，每轮增量再乘一个回溯系数（门禁不过就砍半重平滑，不硬压）。
    for it in range(1, int(max_rounds) + 1):
        sd, cp, nb, ti = sq.signed_parity(P)
        cur_buried = int((outer & reg & (sd < -0.0005)).sum())
        need = np.where(outer & reg, np.maximum(0.0, clearance - sd), 0.0)
        need_g = group_mean_scalar(need, lab, ng)
        need_s = group_smooth_scalar(need_g, E, lab, ng, lam=lam, passes=passes, ret="group")
        base_inc = need_s.copy()               # 平滑后的本轮增量（不再随阻尼重平滑，否则 30 轮
        damp = np.ones(ng)                     # Laplacian 会把被压低的区域又填回去，永不可收敛）
        tries = []
        accepted = False
        for k in range(12):                    # 每轮最多回溯 12 次（每次出事区域×0.5）
            inc = base_inc * damp * step
            cand = disp + inc
            Pc = P_src + NB * cand[lab][:, None]
            sdc, *_ = sq.signed_parity(Pc)
            bur = int((outer & reg & (sdc < -0.0005)).sum())
            rc = fold_guard(Pc, T, P_src, disp=cand, lab=lab,
                            max_edge_ratio=max_edge_ratio, src_self_pairs=base["self_pairs"])
            fc = gate_check(rc, base["flips"], base["self_pairs"], max_edge_ratio)
            tries.append(dict(k=k, buried=bur, flips=rc["flips"], self_pairs=rc["self_pairs"],
                              edge_max=round(rc["edge"]["max"], 4), fails=fc,
                              damped=int((damp < 0.999).sum())))
            if not fc and bur <= cur_buried:
                disp, P, sd2, rec, buried = cand, Pc, sdc, rc, bur
                accepted = True
                break
            # 定位出事区域：自交/翻转/超限边所在三角的顶点 -> 组，并沿组图扩 3 跳
            bad = []
            if len(rc["self_pairs_arr"]):
                bad.append(T[rc["self_pairs_arr"].reshape(-1)].reshape(-1))
            if len(rc["flip_tri"]):
                bad.append(T[rc["flip_tri"]].reshape(-1))
            if len(rc["bad_edges"]):
                bad.append(rc["bad_edges"].reshape(-1))
            if bad:
                gbad = np.unique(lab[np.concatenate(bad)])
                for _ in range(3):              # 区域扩张（一跳一层）
                    gbad = np.unique(np.concatenate([gbad, GE[np.isin(GE[:, 0], gbad), 1],
                                                    GE[np.isin(GE[:, 1], gbad), 0]]))
                damp[gbad] *= 0.5
        if not accepted:
            # 整轮都不过：**保留已达成的位移**（不把之前几轮的成果也砍掉），只把步长砍半；
            # 下一轮再小步试。这样位移单调不减，不会在“推到/抽回”之间振荡。
            step = step * 0.5
            sd2, *_ = sq.signed_parity(P)
            buried = int((outer & reg & (sd2 < -0.0005)).sum())
            rec = fold_guard(P, T, P_src, src_self_pairs=base["self_pairs"])
            fails = gate_check(rec, base["flips"], base["self_pairs"], max_edge_ratio)
        else:
            step = min(1.0, step * 1.25)
            fails = gate_check(rec, base["flips"], base["self_pairs"], max_edge_ratio)
        rounds.append(dict(round=it, buried=int(buried), flips=rec["flips"],
                           over30=rec["over30"], self_pairs=rec["self_pairs"],
                           edge_max=round(rec["edge"]["max"], 4),
                           angle_max_deg=round(rec["angle_max_deg"], 2),
                           need_max_mm=round(float(need_s.max() * 1000), 3),
                           disp_max_mm=round(float(disp.max() * 1000), 3),
                           accepted=bool(accepted), tries=tries,
                           fails=fails, passed=bool(buried == 0 and not fails)))
        log("轮 %2d: 陷入 %3d  翻转 %2d  自交 %3d  边长max %.3f  角max %6.2f°  "
            "need_max %6.2f mm  disp_max %6.2f mm  回溯%d次  %s"
            % (it, buried, rec["flips"], rec["self_pairs"], rec["edge"]["max"],
               rec["angle_max_deg"], need_s.max() * 1000, disp.max() * 1000, len(tries),
               "OK" if (buried == 0 and not fails) else ("门禁失败: " + ",".join(fails) if fails
                                                        else "仍有陷入")))
        if buried == 0 and not fails:
            converged = True
            break

    sdF, *_ = sq.signed_parity(P)

    # ---------- 环件：按径向贴合到宿主面 + 1.0mm
    ring_rec = []
    if classify and ring_mask.any():
        sh = next((r for r in comp_info if r["cls"] == "shell"), None)
        if sh is not None:
            hc = np.asarray(sh["centroid"], float)
            hv = sh["idx"]
            hy = P_src[hv, 1]
            hr = np.hypot(P_src[hv, 0] - hc[0], P_src[hv, 2] - hc[2])
            for r in comp_info:
                if r["cls"] != "ring":
                    continue
                v = r["idx"]
                sel = np.abs(hy - r["centroid"][1]) <= 0.03
                host_r = float(np.median(hr[sel])) if sel.any() else float(np.median(hr))
                dxz = P_src[v][:, [0, 2]] - hc[[0, 2]]
                cur_r = np.linalg.norm(dxz, axis=1)
                dirx = dxz / np.maximum(cur_r, 1e-9)[:, None]
                push = np.maximum(0.0, host_r + acc_clearance - cur_r)
                ring_rec.append(dict(comp=r["comp"], verts=int(len(v)), host_r_mm=round(host_r * 1000, 2),
                                     r_mean_mm=round(float(cur_r.mean() * 1000), 2),
                                     push_max_mm=round(float(push.max() * 1000), 3)))
                for _ in range(3):
                    P[v, 0] += dirx[:, 0] * push
                    P[v, 2] += dirx[:, 1] * push
                    sdr, *_ = sq.signed_parity(P[v])
                    if sdr.min() >= 0:
                        break
                    push = push * 0.5
                ring_rec[-1]["sd_min_mm"] = round(float(sq.signed_parity(P[v])[0].min() * 1000), 3)
        for rr in ring_rec:
            log("环件 #%-3d %4d v 宿主半径 %.2f mm 现径向 %.2f mm 推 %.3f mm -> sd_min %.2f mm"
                % (rr["comp"], rr["verts"], rr["host_r_mm"], rr["r_mean_mm"],
                   rr["push_max_mm"], rr["sd_min_mm"]))

    # ---------- 附件：刚体落位（只平移，件内两两距离不变）
    acc_rec = []
    unsat = []
    if classify and acc_mask.any():
        P0_acc = P.copy()
        for r in comp_info:
            if r["cls"] != "accessory":
                continue
            v = r["idx"]
            sd_a, _, nb_a, _ = sq.signed_parity(P[v])
            sd_before = float(sd_a.min())
            tvec = np.zeros(3)
            for _ in range(3):
                selb = sd_a < acc_clearance
                if not selb.any():
                    break
                step_v = nb_a[selb] * np.maximum(0.0, acc_clearance - sd_a[selb])[:, None]
                dt = np.median(step_v, axis=0)
                if not np.any(np.abs(dt) > 1e-9):
                    break
                tvec = tvec + dt
                P[v] = P[v] + dt
                sd_a, _, nb_a, _ = sq.signed_parity(P[v])
            sd_after = float(sd_a.min())
            drift = _max_pair_drift(P0_acc, P, v)
            ok = sd_after >= 0.0 and drift <= rigid_pairs_max_mm / 1000.0
            rec = dict(comp=r["comp"], verts=int(len(v)), shift_mm=[round(float(x) * 1000, 3) for x in tvec],
                       shift_norm_mm=round(float(np.linalg.norm(tvec) * 1000), 3),
                       sd_min_before_mm=round(sd_before * 1000, 3),
                       sd_min_after_mm=round(sd_after * 1000, 3),
                       pair_drift_mm=round(float(drift * 1000), 4), ok=bool(ok))
            acc_rec.append(rec)
            if not ok:
                unsat.append(rec)
        log("附件刚体落位: %d 件，成功 %d，不可满足 %d；件内两两距离最大变化 %.4f mm"
            % (len(acc_rec), len(acc_rec) - len(unsat), len(unsat),
               max([r["pair_drift_mm"] for r in acc_rec], default=0.0)))
        for r in acc_rec[:10]:
            log("  #%-3d %4d v 平移 %s mm (|%.2f|) sd_min %.2f -> %.2f mm %s"
                % (r["comp"], r["verts"], r["shift_mm"], r["shift_norm_mm"],
                   r["sd_min_before_mm"], r["sd_min_after_mm"], "OK" if r["ok"] else "不可满足"))

    sdF, *_ = sq.signed_parity(P)

    # ---------- 分栏指标 + residual（按 y 分带 + 分件）
    def cls_eval(mask):
        m = mask & reg
        if not m.any():
            return dict(verts=0, buried=0, sd_min_mm=float("nan"), sd_median_mm=float("nan"))
        return dict(verts=int(m.sum()), buried=int((m & (sdF < -0.0005)).sum()),
                    sd_min_mm=round(float(sdF[m].min() * 1000), 2),
                    sd_median_mm=round(float(np.median(sdF[m]) * 1000), 2))

    per_cls = dict(shell=cls_eval(shell_mask), ring=cls_eval(ring_mask),
                   accessory=cls_eval(acc_mask))
    if classify:
        log("最终分栏: 主壳 陷入 %d/%d sd_min %.2f mm | 环件 陷入 %d/%d | 附件 陷入 %d/%d sd_min %.2f mm"
            % (per_cls["shell"]["buried"], per_cls["shell"]["verts"], per_cls["shell"]["sd_min_mm"],
               per_cls["ring"]["buried"], per_cls["ring"]["verts"],
               per_cls["accessory"]["buried"], per_cls["accessory"]["verts"],
               per_cls["accessory"]["sd_min_mm"]))

    def cls_name(i):
        if acc_mask[i] if classify else False:
            return "accessory"
        if ring_mask[i] if classify else False:
            return "ring"
        return "shell"

    bad = np.flatnonzero(reg & (sdF < -0.0005) & (outer | acc_mask))
    resid_rows = [dict(idx=int(i), cls=cls_name(i), y=round(float(P[i, 1]), 4),
                       sd_mm=round(float(sdF[i] * 1000), 3)) for i in bad]
    bands = {}
    for rr in resid_rows:
        k = round(float(np.floor(rr["y"] / 0.05) * 0.05), 2)
        b = bands.setdefault("%s@%.2f" % (rr["cls"], k),
                             dict(cls=rr["cls"], band=k, n=0, worst_sd_mm=0.0))
        b["n"] += 1
        b["worst_sd_mm"] = min(b["worst_sd_mm"], rr["sd_mm"])
    if resid_rows:
        log("residual 按 y 分带：")
        for k in sorted(bands, key=lambda x: (bands[x]["cls"] != "shell", bands[x]["band"])):
            b = bands[k]
            log("  %-9s y=%.2f  %3d 点  最深 %.2f mm" % (b["cls"], b["band"], b["n"], b["worst_sd_mm"]))

    out = dict(positions=P, triangles=T, uv_index=np.arange(len(P)), rounds=rounds,
               converged=bool(converged and per_cls["accessory"]["buried"] == 0
                             and not unsat and per_cls["ring"]["buried"] == 0),
               residual_bands=sorted(bands.values(), key=lambda b: (b["cls"], b["band"])),
               metrics=fold_guard(P, T, P_src),
               groups=dict(verts=int(len(P_src)), groups=int(ng),
                           outer_groups=int(outer_g.sum()), outer_verts=int(outer.sum())),
               decomposition=decomp, per_class=per_cls,
               residual=resid_rows,
               components=[{k: v for k, v in r.items() if k != "idx"} for r in comp_info],
               rings=ring_rec, accessories=acc_rec, unsatisfiable=unsat,
               sd=dict(min_mm=round(float(sdF.min() * 1000), 3),
                       median_mm=round(float(np.median(sdF) * 1000), 3),
                       buried=int((outer & reg & (sdF < -0.0005)).sum())),
               disp_mm=dict(p50=round(float(np.percentile(disp * 1000, 50)), 3),
                            p95=round(float(np.percentile(disp * 1000, 95)), 3),
                            max=round(float(disp.max() * 1000), 3)),
               zip=None)

    if fold_zip:
        # 零面积折叠缝回焊：只焊「组间 <=zip_tol 且法向相反」的镜像对；源生折叠缝（同组）不动
        centers = np.zeros((ng, 3))
        cnt = np.zeros(ng)
        np.add.at(centers, lab, P)
        np.add.at(cnt, lab, 1)
        centers /= np.maximum(cnt, 1)[:, None]
        pn = group_normals(P, T, lab, ng)
        pr = cKDTree(centers).query_pairs(float(zip_tol), output_type="ndarray")
        merges = [(int(x), int(y)) for x, y in pr if float(np.dot(pn[x], pn[y])) < float(zip_dot)]
        par = np.arange(ng)

        def find(a):
            while par[a] != a:
                par[a] = par[par[a]]
                a = par[a]
            return a

        for x, y in merges:
            rx, ry = find(x), find(y)
            if rx != ry:
                par[ry] = rx
        gid = np.array([find(i) for i in range(ng)])
        # 只焊“镜像对”：一个组类里如果有 >=2 个已有组，才把顶点并到一个代表上；
        # 没参与任何镜像对的顶点保持独立（源生折叠缝/重合顶点一律不动）。
        classes = defaultdict(list)
        for g in range(ng):
            classes[int(gid[g])].append(g)
        vmap = np.arange(len(P), dtype=np.int64)
        for _, gs in classes.items():
            if len(gs) < 2:
                continue
            vs = np.flatnonzero(np.isin(lab, gs))
            tgt = int(vs.min())
            vmap[vs] = tgt
        T2 = vmap[T]
        good = (T2[:, 0] != T2[:, 1]) & (T2[:, 1] != T2[:, 2]) & (T2[:, 0] != T2[:, 2])
        T2 = T2[good]
        used = np.unique(T2)
        remap = np.full(len(P), -1, np.int64)
        remap[used] = np.arange(len(used))
        T2 = remap[T2]
        log("回焊: 镜像对 %d 对；顶点 %d -> %d；三角 %d -> %d（删退化 %d）"
            % (len(merges), len(P), len(used), len(T), len(T2), int((~good).sum())))
        pz, tz = P[used], T2
        nz = group_normals(pz, tz, np.arange(len(pz)), len(pz))
        out.update(positions=pz, triangles=tz, normals=nz, uv_index=used,
                   zip=dict(mirror_pairs=len(merges), pairs=[list(m) for m in merges],
                            verts_in=int(len(P)), verts_out=int(len(used)),
                            tris_out=int(len(T2))),
                   metrics_zipped=fold_guard(pz, tz, P_src, T))
    return out


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="从源网格重建服装几何（无折叠最小贴合）")
    ap.add_argument("--src", required=True, help="源网格 npz/json（pos/uv/tri 或 positions/uv0/triangles）")
    ap.add_argument("--prior-json", default=None, help="{s,A,t} json，给了就忽略 --prior-*")
    ap.add_argument("--prior-s", type=float, default=None)
    ap.add_argument("--prior-A", default="xz-y", help="三轴写法：xz-y（上衣）/ -xzy（袜子）")
    ap.add_argument("--prior-t", default=None, help="逗号分隔三数")
    ap.add_argument("--body", required=True)
    ap.add_argument("--clearance", type=float, default=0.0012)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", default=None)
    ap.add_argument("--weld-tol", type=float, default=1e-6)
    ap.add_argument("--smooth-passes", type=int, default=30)
    ap.add_argument("--smooth-lam", type=float, default=0.5)
    ap.add_argument("--max-rounds", type=int, default=12)
    ap.add_argument("--max-edge-ratio", type=float, default=1.5)
    ap.add_argument("--fold-zip", action="store_true")
    ap.add_argument("--only-region", default=None, help="只在该区域贴合，如 y<0.4")
    ap.add_argument("--exempt-components", default=None, help="豁免的连通件 id（逗号分隔）")
    ap.add_argument("--no-classify", action="store_true",
                    help="关掉主壳/环件/附件分类（全部走逐顶点净空算子）")
    ap.add_argument("--min-sectors", type=int, default=10, help="主壳/环件的角向覆盖扇区门槛（共 12 扇区）")
    ap.add_argument("--ring-ratio", type=float, default=0.6, help="环件半径 / 宿主截面半径下限")
    ap.add_argument("--acc-clearance", type=float, default=0.001, help="附件刚体落位净空（1 mm）")
    ap.add_argument("--rigid-pair-max-mm", type=float, default=0.05,
                    help="附件刚体落位后件内两两距离允许变化上限（mm）")
    a = ap.parse_args(argv)

    s, A, t = load_prior(a)
    P0, T, UV0 = load_src_mesh(a.src)
    P_src = s * (P0 @ A.T) + t
    print("SRC> %s  %d v / %d t  s=%.6f  A=%s  t=%s"
          % (a.src, len(P0), len(T), s, np.round(A, 3).tolist(), np.round(t, 6).tolist()))
    print("     游戏空间 bbox %s .. %s" % (np.round(P_src.min(0), 4).tolist(),
                                          np.round(P_src.max(0), 4).tolist()))
    b = hm.load_npz(a.body)
    res = refit(P_src, T, b["V"], b["T"], clearance=a.clearance, weld_tol=a.weld_tol,
                passes=a.smooth_passes, lam=a.smooth_lam, max_rounds=a.max_rounds,
                max_edge_ratio=a.max_edge_ratio, only_region=a.only_region,
                exempt_components=a.exempt_components, fold_zip=a.fold_zip,
                classify=not a.no_classify, min_sectors=a.min_sectors,
                ring_ratio=a.ring_ratio, acc_clearance=a.acc_clearance,
                rigid_pairs_max_mm=a.rigid_pair_max_mm)

    Pn, Tn, idx = res["positions"], res["triangles"], res["uv_index"]
    nrm = group_normals(Pn, Tn, np.arange(len(Pn)), len(Pn))
    UVn = None if UV0 is None else UV0[idx]
    d = {"positions": Pn, "triangles": Tn, "normals": nrm}
    if UVn is not None:
        d["uv0"] = UVn
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    np.savez(a.out, **d)
    print("OUT> %s  %d v / %d t" % (a.out, len(Pn), len(Tn)))

    def _scal(d):
        """报告里只留标量（自交对/翻转三角等大数组不进 json）。"""
        if not isinstance(d, dict):
            return d
        out = {}
        for k, v in d.items():
            if isinstance(v, np.ndarray):
                out[k] = int(v.shape[0]) if v.ndim else v.item()
            elif isinstance(v, dict):
                out[k] = _scal(v)
            elif isinstance(v, (np.floating, np.integer)):
                out[k] = float(v)
            else:
                out[k] = v
        return out

    rep = dict(inputs=dict(src=os.path.abspath(a.src), body=os.path.abspath(a.body),
                           prior=dict(s=s, A=A.tolist(), t=t.tolist()),
                           clearance=a.clearance, weld_tol=a.weld_tol,
                           smooth_passes=a.smooth_passes, smooth_lam=a.smooth_lam,
                           max_rounds=a.max_rounds, max_edge_ratio=a.max_edge_ratio,
                           fold_zip=bool(a.fold_zip), only_region=a.only_region,
                           exempt_components=a.exempt_components,
                           classify=not a.no_classify, min_sectors=a.min_sectors,
                           ring_ratio=a.ring_ratio, acc_clearance=a.acc_clearance,
                           rigid_pair_max_mm=a.rigid_pair_max_mm),
              groups=res["groups"], rounds=res["rounds"], converged=res["converged"],
              decomposition=res["decomposition"], per_class=res["per_class"],
              components=res["components"], rings=res["rings"],
              accessories=res["accessories"], unsatisfiable=res["unsatisfiable"],
              residual=res["residual"], residual_count=len(res["residual"]),
              residual_bands=res["residual_bands"],
              sd=res["sd"], disp_mm=res["disp_mm"],
              metrics=_scal(res["metrics"]), zip_=res["zip"],
              metrics_zipped=_scal(res.get("metrics_zipped")))
    if a.report:
        os.makedirs(os.path.dirname(os.path.abspath(a.report)) or ".", exist_ok=True)
        with open(a.report, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=1)
        print("REPORT> %s" % a.report)
    return 0 if res["converged"] else 3


if __name__ == "__main__":
    sys.exit(main())



