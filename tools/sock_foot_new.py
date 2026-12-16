# -*- coding: utf-8 -*-
"""sock_foot_new.py -- 袜子脚部重做（F1..F5）：源壳踝以上保形 + 踝以下按素体脚表重建 + 图案按自身周期延续。

定案（不推翻）：
  源脚壳背侧弧只有素体 0.62、跖侧 0.45，且止于前掌 z=+25.8mm（素体趾尖 +108.8mm）
  ⇒ 材料不够，拉伸是作弊。必须"延续"：新增几何 + 新增 UV 面积 + 图案按自身周期延拓。

步骤
----
F1  源网格回平足（绕踝 θ=25.8998°，w_foot 1→0 衰减）→ 找踝部最细站 → 切：踝以上保留、踝以下弃用
F2  踝以下新壳 = 素体脚表面焊接后沿组平均法向外推（净空自适应鞋腔）→ 趾端切盖 → 顶环弧长重采样后桥接
F3  新脚岛 UV：柱面展开，纹素密度 = 同侧源脚岛密度，放进 atlas 空闲矩形
F4  贴图延续：源脚岛二维周期格求 a,b → 平铺验证 → 新岛像素按格延拓；R 岛按长轴渐变延续
F5  合并 + 权重（新脚壳按最近身体三角重心插值；附件沿用原值）+ 法线 + 输出 npz/json/atlas

用法：
    python tools/sock_foot_new.py f1 --out out/scratch/sock_foot
    python tools/sock_foot_new.py f2 --out out/scratch/sock_foot
    python tools/sock_foot_new.py f3 --out out/scratch/sock_foot
    python tools/sock_foot_new.py f4 --out out/scratch/sock_foot
    python tools/sock_foot_new.py f5 --out out/scratch/sock_foot
    python tools/sock_foot_new.py all --out out/scratch/sock_foot
"""
import argparse
import json
import os
import sys
from collections import defaultdict

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
for _p in (REPO, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cloth_pose as cp                                    # noqa: E402
from mw.core import mesh as hm                             # noqa: E402
import sock_foot as sf                                     # noqa: E402
import sock_toe as st                                      # noqa: E402
import tex_render as tr                                    # noqa: E402
import fidelity_geom as fg                                 # noqa: E402

# ---------------------------------------------------------------- 常量（取证已定）
S_PRIOR = 1.1771440
A_PRIOR = np.array([[-1.0, 0, 0], [0, 0, 1], [0, -1, 0]])
T_PRIOR = np.array([-0.000001, -0.021590, -0.043883])
THETA_DEG = 25.8998                 # 回平足角（README §路线2）
W_FOOT_BAND = 0.040                 # w_foot 由 1→0 的过渡带（踝关节以上 4 cm）
TOE_ZC = 0.055                      # 趾端切平面 z（sock_toe 默认口径）

SRC_NPZ = os.path.join(REPO, "out", "scratch", "orig_diff", "sock", "sock_src.npz")
SRC_TEX = os.path.join(REPO, "out", "scratch", "sock_fresh", "tex", "mat_衣服.png")
BODY_NPZ = os.path.join(REPO, "work", "verify", "body.npz")
SKEL_JSON = os.path.join(REPO, "work", "verify", "body_skel.json")
SHOE_HEEL = os.path.join(REPO, "out", "scratch", "sock_probe", "shoe_heel", "heel_pose.npz")
BODY_HEEL = os.path.join(REPO, "out", "scratch", "sock_probe", "shoe_heel", "heel_body_posed.npz")
SOLE_JSON = os.path.join(REPO, "out", "scratch", "diag", "sock_sole_ring.json")

ATLAS_W, ATLAS_H = 2048, 1024
# 同侧源脚岛（取证 P1）：岛12=R 岛67=L
FOOT_ISLAND = {"L": dict(idx=67, bbox=[456, 703, 682, 947], density=1.483),
               "R": dict(idx=12, bbox=[45, 494, 271, 737], density=1.471)}
FREE_RECT = {"R": [312, 0, 656, 696], "L": [691, 708, 829, 316]}
FREE_RECT_ALT = [1520, 0, 528, 1024]
CAM = {"legs": ((0.0, 0.45, 0.95), (0.0, 0.28, 0.0), 30.0),
       "ankleL": ((-0.42, 0.42, 0.52), (-0.085, 0.17, 0.0), 26.0),
       "footS": ((-0.30, 0.16, 0.30), (-0.09, 0.05, 0.03), 26.0),
       "footF": ((0.10, 0.13, 0.55), (0.09, 0.05, 0.03), 26.0),
       "sole": ((0.0, -0.55, 0.15), (0.0, 0.03, 0.0), 30.0)}


# ---------------------------------------------------------------- 小工具
def r(x, nd=4):
    return None if x is None else round(float(x), nd)


def write_json(doc, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)


def rot_axis_mat(axis, deg):
    axis = np.asarray(axis, np.float64)
    axis = axis / max(np.linalg.norm(axis), 1e-12)
    return cp.axis_angle_mat(axis, deg)


def rot_about(point, R3):
    """绕 point 旋转的 4x4（R3 为 3x3）。"""
    R = np.eye(4)
    R[:3, :3] = np.asarray(R3, np.float64)[:3, :3]
    T = np.eye(4)
    T[:3, 3] = point
    Ti = np.eye(4)
    Ti[:3, 3] = -np.asarray(point, np.float64)
    return T @ R @ Ti


def ankle_joints():
    """骨架里 cf_j_foot_L/R 的世界位置（静置态）。"""
    doc = json.load(open(SKEL_JSON, encoding="utf-8"))
    sk = cp.Skeleton(SKEL_JSON, prefer_pids=doc["bone_pid"])
    sk.set_anchors(doc["bone_pid"])
    W = sk.posed_world()
    out, names = {}, list(doc["bones"])
    for side in ("L", "R"):
        pid = sk.name_pid.get("cf_j_foot_%s" % side)
        out[side] = np.asarray(W[pid][:3, 3], np.float64) if pid is not None else None
    out["bone_names"] = names
    out["skel_doc"] = doc
    return out


def section_loops(P, T, axis, value, tol=1e-7):
    """平面 P[:,axis]=value 与网格的交线（逐三角求段 + 拼接成环）。

    端点按**位置**（tol 量化）拼接，不用边 id：本件沿 UV 缝有重合双顶点，用边 id 会把
    一条环拆成多段弧（实测 L 侧被拆成 5 段）。
    """
    P = np.asarray(P, np.float64)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    d = P[:, axis] - value
    cache = {}
    key_of = {}

    def kpos(pt):
        k = (round(float(pt[0]) / tol), round(float(pt[1]) / tol), round(float(pt[2]) / tol))
        if k not in key_of:
            key_of[k] = pt
        return k

    segs = []
    for tri in T:
        dt = d[tri]
        if np.all(dt > 0) or np.all(dt <= 0):
            continue
        if np.any(np.abs(dt) <= 1e-12):
            continue
        ab = dt > 0
        cs = []
        for i, j in ((0, 1), (1, 2), (2, 0)):
            if ab[i] != ab[j]:
                t = dt[i] / (dt[i] - dt[j])
                cs.append(kpos(P[tri[i]] + t * (P[tri[j]] - P[tri[i]])))
        if len(cs) == 2 and cs[0] != cs[1]:
            segs.append((cs[0], cs[1]))
    if not segs:
        return []
    adj = defaultdict(list)
    for i, (u, v) in enumerate(segs):
        adj[u].append(i)
        adj[v].append(i)
    used = [False] * len(segs)
    loops = []
    for i0 in range(len(segs)):
        if used[i0]:
            continue
        u0, v0 = segs[i0]
        start = u0 if len(adj[u0]) <= 1 else (v0 if len(adj[v0]) <= 1 else u0)
        cur, e, path = start, i0, [start]
        while e is not None and not used[e]:
            used[e] = True
            u, v = segs[e]
            nxt = v if u == cur else u
            path.append(nxt)
            cur = nxt
            e = None
            for f in adj[cur]:
                if not used[f]:
                    e = f
                    break
        loops.append(np.array([key_of[k] for k in path], np.float64))
    loops.sort(key=lambda q: -float(np.linalg.norm(np.diff(q, axis=0), axis=1).sum()))
    return loops


def loop_length(P):
    return float(np.linalg.norm(np.diff(P, axis=0), axis=1).sum())


def vcomp(n, T):
    """顶点连通件（并查集）。"""
    par = np.arange(n)

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for a, b, c in T:
        for u, v in ((a, b), (b, c), (c, a)):
            ru, rv = find(int(u)), find(int(v))
            if ru != rv:
                par[ru] = rv
    return np.array([find(i) for i in range(n)])


def boundary_cycles(P, T):
    """有向边界边链接成环（纯顶点索引，不做位置分组）。返回 [(pts, idx)]。

    用于切完的壳（已焊接，无重合双顶点）：能保证 36 边、每顶点度 2 的单环不被打断。
    """
    de = defaultdict(int)
    for tri in np.asarray(T, np.int64).reshape(-1, 3):
        a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
        for u, v in ((a, b), (b, c), (c, a)):
            de[(u, v)] += 1
    bnd = [(u, v) for (u, v), k in de.items() if k == 1 and de.get((v, u), 0) == 0]
    if not bnd:
        return []
    nxt = defaultdict(list)
    for u, v in bnd:
        nxt[u].append(v)
    seen = set()
    out = []
    for u0, v0 in bnd:
        if (u0, v0) in seen:
            continue
        cur, path = u0, [u0]
        while True:
            cand = [w for w in nxt[cur] if (cur, w) not in seen]
            if not cand:
                break
            w = cand[0]
            seen.add((cur, w))
            if w == u0:
                break
            path.append(w)
            cur = w
        if len(path) >= 4:
            out.append((np.asarray(P, np.float64)[np.array(path, np.int64)],
                        np.array(path, np.int64)))
    out.sort(key=lambda q: -float(np.linalg.norm(np.diff(q[0], axis=0), axis=1).sum()))
    return out


def boundary_loops(P, T, tol=1e-6):
    """开放边界环（按位置键，容许重合双顶点）。

    返回 [(pts, vidx)]：pts 为环上点的平均位置，vidx 为对应**原始顶点索引**
    （重合双顶点取第一个），可直接用做数组下标。
    """
    P = np.asarray(P, np.float64)
    key = np.round(P / tol).astype(np.int64)
    _u, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    ng = int(inv.max()) + 1
    Pc = np.zeros((ng, 3))
    np.add.at(Pc, inv, P)
    Pc /= np.bincount(inv, minlength=ng)[:, None]
    first = np.full(ng, -1, np.int64)
    for i in range(len(inv) - 1, -1, -1):
        first[inv[i]] = i
    T = inv[np.asarray(T, np.int64).reshape(-1, 3)]
    T = T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 2] != T[:, 0])]
    de = defaultdict(int)
    for a, b, c in T:
        for u, v in ((a, b), (b, c), (c, a)):
            de[(int(u), int(v))] += 1
    bnd = [e for e, k in de.items() if k == 1 and de.get((e[1], e[0]), 0) == 0]
    if not bnd:
        return []
    nxt = defaultdict(list)
    for u, v in bnd:
        nxt[u].append(v)
    seen = set()
    loops = []
    for u0, v0 in bnd:
        if (u0, v0) in seen:
            continue
        cur, path = u0, [u0]
        while True:
            cand = [w for w in nxt[cur] if (cur, w) not in seen]
            if not cand:
                break
            w = cand[0]
            seen.add((cur, w))
            path.append(w)
            cur = w
            if cur == u0:
                break
        if len(path) >= 4:
            loops.append((Pc[np.array(path)], first[np.array(path, np.int64)]))
    loops.sort(key=lambda q: -float(np.linalg.norm(np.diff(q[0], axis=0), axis=1).sum()))
    return loops


def clip_plane(P, T, axis, value, only=None, keep_below=True, aux=None):
    """按平面 P[:,axis]=value 真正切分三角（不只按重心丢弃），切口顶点严格落在平面上。

    only     : 只对选中的三角做切分，其余原样保留（None = 全切）
    aux      : 逐顶点插值的附加数组（如 uv），切口顶点按比例插值
    新顶点按边键缓存，相邻三角共用，不会裂开。返回 (P2,T2,aux2)
    """
    P = np.asarray(P, np.float64)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    n = len(P)
    d = P[:, axis] - value
    # “正”侧 = 保留侧
    if keep_below:
        d = -d
    extra, emap = [], {}

    def cut_pt(i, j):
        key = (min(i, j), max(i, j))
        if key in emap:
            return emap[key]
        a, b = key
        t = d[a] / (d[a] - d[b])
        q = P[a] + t * (P[b] - P[a])
        q[axis] = value
        emap[key] = n + len(extra)
        extra.append((q, (t, a, b)))
        return emap[key]

    up = d > 0.0
    newT = []
    only = np.ones(len(T), bool) if only is None else np.asarray(only, bool)
    for k, tri in enumerate(T):
        if not only[k]:
            newT.append(tri)
            continue
        s = up[tri]
        if s.all():
            newT.append(tri)
            continue
        if not s.any():
            continue
        # 按原三角环序构造裁剪多边形（保绕向）：保留顶点入列，沿跨越边插切点
        poly = []
        for m in range(3):
            cur = int(tri[m])
            nxt = int(tri[(m + 1) % 3])
            if s[m]:
                poly.append(cur)
            if bool(s[m]) != bool(s[(m + 1) % 3]):
                poly.append(cut_pt(cur, nxt))
        for m in range(1, len(poly) - 1):
            newT.append(np.array([poly[0], poly[m], poly[m + 1]], np.int64))
    T2 = np.array(newT, np.int64)
    m = len(extra)
    P2 = np.vstack([P, np.array([e[0] for e in extra]).reshape(m, 3)]) if m else P.copy()
    aux2 = None
    if aux is not None:
        A = np.asarray(aux, np.float64)
        add = (np.array([A[a] + t * (A[b] - A[a]) for _p, (t, a, b) in extra])
               if m else np.zeros((0,) + A.shape[1:]))
        aux2 = np.vstack([A, add])
    return P2, T2, aux2


def ray_first_hit(O, D, V, T, tmin=1e-5, chunk=256):
    """射线与三角网格的首次命中距离（Möller–Trumbore，向量化）。未命中 = inf。"""
    A = V[T[:, 0]]
    e1 = V[T[:, 1]] - A
    e2 = V[T[:, 2]] - A
    O = np.asarray(O, np.float64)
    D = np.asarray(D, np.float64)
    out = np.full(len(O), np.inf)
    for s in range(0, len(O), chunk):
        o = O[s:s + chunk, None, :]
        dd = D[s:s + chunk, None, :]
        pv = np.cross(dd, e2[None])
        det = np.einsum("rtk,tk->rt", pv, e1)
        ok = np.abs(det) > 1e-14
        inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
        tv = o - A[None]
        uu = np.einsum("rtk,rtk->rt", tv, pv) * inv
        qv = np.cross(tv, e1[None])
        vv = np.einsum("rtk,rtk->rt", dd, qv) * inv
        tt = np.einsum("rtk,tk->rt", qv, e2) * inv
        hit = ok & (uu >= -1e-9) & (vv >= -1e-9) & (uu + vv <= 1.0 + 1e-9) & (tt > tmin)
        tt = np.where(hit, tt, np.inf)
        out[s:s + chunk] = tt.min(1)
    return out


def resample_loop(pts, n):
    """按弧长把环（首尾不重复点）重采样到 n 点。"""
    Q = np.vstack([pts, pts[:1]])
    s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(Q, axis=0), axis=1))])
    t = np.linspace(0.0, s[-1], n, endpoint=False)
    return np.stack([np.interp(t, s, Q[:, k]) for k in range(3)], 1)


def pos_groups(P, tol=1e-6):
    """按位置分组的组号（float，可比）。返回 (组号, 唯一键)。"""
    key = np.round(np.asarray(P, np.float64) / tol).astype(np.int64)
    u, inv = np.unique(key, axis=0, return_inverse=True)
    return inv.reshape(-1), u


def weld(P, T, tol=1e-6):
    """按位置焊接重合顶点（common/04 §21 硬规则）。返回 (P2,T2,groups)。"""
    key = np.round(np.asarray(P, np.float64) / tol).astype(np.int64)
    _u, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    order = np.argsort(inv, kind="stable")
    sinv = inv[order]
    gs = np.concatenate([[0], np.nonzero(sinv[1:] != sinv[:-1])[0] + 1])
    run = np.diff(np.concatenate([gs, [len(order)]]))
    canon = order[gs]
    within = np.arange(len(order)) - np.repeat(gs, run)
    src = np.empty(len(P), np.int64)
    src[order] = np.where(within == 0, order, np.repeat(canon, run))
    used = np.unique(src)
    remap = -np.ones(len(P), np.int64)
    remap[used] = np.arange(len(used))
    P2 = np.asarray(P, np.float64)[used]
    T2 = remap[src[T]]
    T2 = T2[(T2[:, 0] != T2[:, 1]) & (T2[:, 1] != T2[:, 2]) & (T2[:, 2] != T2[:, 0])]
    return P2, T2, src


def render(pieces, cam, path, size=900, atlas=None):
    eye, tgt, fov = CAM[cam]
    img = tr.render(pieces, np.asarray(eye, float), np.asarray(tgt, float), float(fov),
                    size, size, atlas=atlas)
    Image.fromarray(img).save(path)
    return path


def load_src():
    d = np.load(SRC_NPZ, allow_pickle=True)
    pos = np.asarray(d["pos"], np.float64)
    uv = np.asarray(d["uv"], np.float64)
    tri = np.asarray(d["tri"], np.int64).reshape(-1, 3)
    Sg = (S_PRIOR * (A_PRIOR @ pos.T)).T + T_PRIOR
    return dict(pos_src=pos, uv=uv, tri=tri, pos=Sg)


# ---------------------------------------------------------------- F1
def f1(out):
    """回平足 + 找踝口 + 切源壳。"""
    src = load_src()
    Sg, T = src["pos"], src["tri"]
    j = ankle_joints()
    report = dict(step="F1", theta_deg=THETA_DEG, w_foot_band_m=W_FOOT_BAND, sides={})

    # 源脚底开口环法向（游戏空间）→ 与 +y 的最小旋转，只用来定轴与符号
    ring_ref = json.load(open(SOLE_JSON, encoding="utf-8"))["rings"]
    Sg_new = Sg.copy()
    for side in ("L", "R"):
        ank = j[side]
        pts = np.asarray(ring_ref["src_%s" % side]["points"], np.float64)
        c = pts.mean(0)
        u, sv, vt = np.linalg.svd(pts - c)
        n_src = vt[2]
        if n_src[1] < 0:
            n_src = -n_src
        axis = np.cross(n_src, np.array([0.0, 1.0, 0.0]))
        ang_tilt = float(np.degrees(np.arccos(np.clip(n_src[1], -1.0, 1.0))))
        if np.linalg.norm(axis) < 1e-9:
            axis = np.array([1.0, 0.0, 0.0])
        # 角用定案值 THETA_DEG（不回算），轴与符号由数据定
        M = rot_about(ank, rot_axis_mat(axis / np.linalg.norm(axis), THETA_DEG))
        # w_foot：踝关节以下 1.0，往上 W_FOOT_BAND 内 smoothstep 到 0
        yrel = (Sg[:, 1] - ank[1]) / W_FOOT_BAND
        w = np.clip(1.0 - yrel, 0.0, 1.0)
        w = w * w * (3.0 - 2.0 * w)
        side_sel = np.sign(Sg[:, 0]) == (1 if side == "R" else -1)
        rot = np.einsum("ij,nj->ni", M[:3, :3], Sg[side_sel]) + M[:3, 3]
        Sg_new[side_sel] = (1.0 - w[side_sel])[:, None] * Sg[side_sel] + \
                           w[side_sel][:, None] * rot
        # 回姿后环面法向
        p2 = pts - ank
        p2 = (M[:3, :3] @ p2.T).T + ank
        u2, s2, vt2 = np.linalg.svd(p2 - p2.mean(0))
        n2 = vt2[2]
        if n2[1] < 0:
            n2 = -n2
        report["sides"][side] = dict(
            ankle=[r(x, 6) for x in ank],
            axis=[r(x, 6) for x in (axis / max(np.linalg.norm(axis), 1e-12))],
            angle_used_deg=THETA_DEG,
            ring_tilt_before_deg=r(ang_tilt, 4),
            ring_tilt_after_deg=r(np.degrees(np.arccos(np.clip(n2[1], -1, 1))), 4),
            w_foot_max=r(float(w[side_sel].max()), 4),
            moved_verts=int((w[side_sel] > 1e-6).sum()),
            max_move_mm=r(float((np.linalg.norm(Sg_new[side_sel] - Sg[side_sel], axis=1) *
                                 w[side_sel]).max() * 1000), 3),
        )
    src["pos_flat"] = Sg_new
    np.savez(os.path.join(out, "src_flatfoot.npz"), pos=Sg_new, pos_orig=Sg,
             uv=src["uv"], tri=T, pos_src=src["pos_src"])
    print("F1> 回平足完成：theta=%.4f°，各侧读数见 json" % THETA_DEG)

    # ---- 踝部最细站搜索（逐 y 截面周长局部极小，y 0.08..0.16，只用该侧的脚连通件）
    roots = vcomp(len(Sg_new), T)
    vsel = np.unique(T)
    ymin_comp = {c: Sg_new[roots == c, 1].min() for c in np.unique(roots)}
    foot_comp = {}
    for side, sgn in (("L", -1), ("R", 1)):
        cands = [c for c in np.unique(roots) if len(np.where(roots == c)[0]) >= 20
                 and ymin_comp[c] < 0.10 and np.sign(Sg_new[roots == c, 0].mean()) == sgn]
        cands.sort(key=lambda c: -len(np.where(roots == c)[0]))
        foot_comp[side] = int(cands[0]) if cands else None
    ys = np.arange(0.080, 0.1605, 0.002)
    scan = {}
    for side in ("L", "R"):
        c = foot_comp[side]
        if c is None:
            scan[side] = []
            continue
        Tk = T[roots[T[:, 0]] == c]
        rows = []
        for y in ys:
            loops = [lp for lp in section_loops(Sg_new, Tk, 1, y) if len(lp) >= 4]
            L = max([loop_length(lp) for lp in loops], default=0.0)
            rows.append(dict(y=float(y), perim_mm=r(L * 1000, 3), n_loops=len(loops)))
        scan[side] = rows
    ankle_y = {}
    for side in ("L", "R"):
        rows = scan[side]
        if not rows:
            ankle_y[side] = None
            continue
        p = np.array([q["perim_mm"] or 0.0 for q in rows])
        # 只取**单环**站（能桥接），取其周长最小者（“踝部最细站”）
        single = [i for i in range(len(p)) if rows[i]["n_loops"] == 1]
        if single:
            pm = min(p[i] for i in single)
            # 与极小值差 <1 mm 的站里取最低 y（靠上会跑到源件开缝上方，得到假单环）
            i = min([k for k in single if p[k] <= pm + 1.0], key=lambda k: rows[k]["y"])
        else:
            i = int(np.argmin(p))
        ankle_y[side] = float(rows[i]["y"])
    report["ankle_scan"] = scan
    report["ankle_y"] = {k: r(v, 4) for k, v in ankle_y.items()}
    report["foot_component"] = foot_comp
    print("F1> 踝口：L y=%.4f  R y=%.4f" % (ankle_y["L"] or -1, ankle_y["R"] or -1))

    # ---- 切：脚连通件在踝口以下的三角弃用，其余连通件整件保留
    # ---- 源脚底开口环（回姿后）：脚连通件里投影面积最大的边界环
    sole_ring = {}
    for side in ("L", "R"):
        c = foot_comp[side]
        if c is None:
            continue
        okv = (roots == c)
        Tk2 = T[okv[T].all(1)]
        loops = boundary_loops(Sg_new, Tk2)
        if not loops:
            continue

        def xz_area(q):
            x, z = q[:, 0], q[:, 2]
            return 0.5 * abs(float(np.dot(x, np.roll(z, -1)) - np.dot(z, np.roll(x, -1))))
        lp = max(loops, key=lambda q: xz_area(q[0]))[0]
        sole_ring[side] = dict(n=int(len(lp)), perim_mm=r(loop_length(lp) * 1000, 3),
                               area_xz_mm2=r(xz_area(lp) * 1e6, 3),
                               y_min=r(float(lp[:, 1].min()), 4),
                               y_max=r(float(lp[:, 1].max()), 4),
                               pts=[[r(x, 6) for x in q] for q in lp])

    # ---- 切：每个侧只切该侧脚连通件（真平面切分，切口顶点严格在平面上；uv 插值）
    Pk, uv_all = Sg_new.copy(), src["uv"].copy()
    Tk_cur = T.copy()
    tside = np.full(len(T), -1, np.int64)
    side_id = {"L": 1, "R": 2}
    for side in ("L", "R"):
        c = foot_comp[side]
        if c is not None:
            tside[roots[T[:, 0]] == c] = side_id[side]
    for side in ("L", "R"):
        c = foot_comp[side]
        yc = ankle_y[side]
        if c is None or yc is None:
            continue
        mask = (tside == side_id[side])
        Pk, Tcut, uv_all = clip_plane(Pk, Tk_cur[mask], 1, yc, keep_below=False,
                                      aux=uv_all)
        Tk_cur = np.vstack([Tk_cur[~mask], Tcut])
        tside = np.concatenate([tside[~mask], np.full(len(Tcut), -1, np.int64)])
    keep_T = Tk_cur
    kept = np.unique(keep_T)
    remap = -np.ones(len(Pk), np.int64)
    remap[kept] = np.arange(len(kept))
    Pk = Pk[kept]
    Tk = remap[keep_T]
    uvk = uv_all[kept]
    # 踝口环（切完在平面上的单环）
    rings = {}
    for side, sgn in (("L", -1), ("R", 1)):
        sel = (np.sign(Pk[:, 0]) == sgn)
        sub = Tk[sel[Tk].all(1)]
        loops = boundary_loops(Pk, sub)
        yq = ankle_y[side]
        cand = [lp for lp in loops if abs(lp[0][:, 1].mean() - yq) < 0.02
                and np.sign(lp[0][:, 0].mean()) == sgn and len(lp[0]) >= 8]
        if not cand:
            rings[side] = None
            continue
        lp = max(cand, key=lambda q: len(q[0]))[0]
        rings[side] = dict(n=int(len(lp)), perim_mm=r(loop_length(lp) * 1000, 3),
                           y_mean=r(float(lp[:, 1].mean()), 4),
                           y_span=r(float(lp[:, 1].max() - lp[:, 1].min()), 5),
                           pts=[[r(x, 6) for x in q] for q in lp])
    report["sole_ring"] = {k: {kk: vv for kk, vv in v.items() if kk != "pts"}
                           for k, v in sole_ring.items()}
    report["cut"] = dict(kept_tris=int(len(Tk)), kept_verts=int(len(Pk)),
                         ring={k: (None if v is None else
                                   dict(n=v["n"], perim_mm=v["perim_mm"], y_span=v["y_span"]))
                               for k, v in rings.items()})
    np.savez(os.path.join(out, "f1_keep.npz"), pos=Pk, uv=uvk, tri=Tk,
             ring_L=None if rings["L"] is None else np.array(rings["L"]["pts"]),
             ring_R=None if rings["R"] is None else np.array(rings["R"]["pts"]),
             sole_L=None if "L" not in sole_ring else np.array(sole_ring["L"]["pts"]),
             sole_R=None if "R" not in sole_ring else np.array(sole_ring["R"]["pts"]))
    write_json(report, os.path.join(out, "F1.json"))

    # ---- 图
    atlas = np.asarray(Image.open(SRC_TEX).convert("RGB"))
    N = hm.vertex_normals(Sg_new, T)
    for cam in ("legs", "ankleL"):
        render([(Sg_new, T, src["uv"], np.array([200, 200, 200], float), N)],
               cam, os.path.join(out, "F1_cut_%s.png" % cam), atlas=atlas)
    Nk = hm.vertex_normals(Pk, Tk)
    for cam in ("legs", "ankleL"):
        render([(Pk, Tk, uvk, np.array([200, 200, 200], float), Nk)],
               cam, os.path.join(out, "F1_keep_%s.png" % cam), atlas=atlas)
    print("F1> 保留 %d 三角 %d 顶点；踝口环 L=%s R=%s"
          % (len(Tk), len(Pk),
             None if rings["L"] is None else rings["L"]["n"],
             None if rings["R"] is None else rings["R"]["n"]))
    return report


def edge_tri_map(T):
    """无向边 -> 含它的三角索引（取第一个）。"""
    m = {}
    for k, tri in enumerate(T):
        for i, j in ((0, 1), (1, 2), (2, 0)):
            a, b = int(tri[i]), int(tri[j])
            m.setdefault((min(a, b), max(a, b)), k)
    return m


def refine_ring_to(P, T, ring_idx, N, tol=1e-9):
    """把平面边界环（按序顶点索引）按弧长加密到恰好 N 个顶点。

    只做边界边剖分（每条边界边只有一个邻接三角，剖分就是扇形拆分），
    所以壳内部拓扑不变。返回 (P2, T2, ring2)——ring2 为新的有序环索引。
    环顶点数已 > N 时无法删点，直接原样返回（由调用方无可避免地接受）。
    """
    P = [np.asarray(p, np.float64) for p in np.asarray(P, np.float64)]
    T = [[int(v) for v in np.asarray(t, np.int64).reshape(3)] for t in T]
    ring = [int(v) for v in ring_idx]
    if len(ring) >= N:
        return np.asarray(P), np.array(T, np.int64), np.array(ring, np.int64)
    L = np.array([np.linalg.norm(P[ring[(i + 1) % len(ring)]] - P[ring[i]])
                  for i in range(len(ring))])
    if L.sum() <= tol:
        return np.asarray(P), np.array(T, np.int64), np.array(ring, np.int64)
    parts = np.maximum(1, np.round(L / L.sum() * N).astype(np.int64))
    d = N - int(parts.sum())
    order = np.argsort(-L)
    while d > 0:
        for i in order:
            if d == 0:
                break
            parts[i] += 1
            d -= 1
    while d < 0:
        for i in order[::-1]:
            if d == 0:
                break
            if parts[i] > 1:
                parts[i] -= 1
                d += 1
    # 动态边表：修改一个三角就把它从边表摘掉、新三角重新登记（处理耳三角两环边同属一三角）
    emap = {}

    def ekey(u, v):
        return (min(u, v), max(u, v))

    def reg(ti):
        tri = T[ti]
        for i, j in ((0, 1), (1, 2), (2, 0)):
            emap.setdefault(ekey(tri[i], tri[j]), set()).add(ti)

    def unreg(ti, tri):
        for i, j in ((0, 1), (1, 2), (2, 0)):
            s = emap.get(ekey(tri[i], tri[j]))
            if s is not None:
                s.discard(ti)

    for ti in range(len(T)):
        reg(ti)
    newring = []
    for i in range(len(ring)):
        a = ring[i]
        b = ring[(i + 1) % len(ring)]
        newring.append(a)
        k = int(parts[i])
        if k == 1:
            continue
        cands = [ti for ti in emap.get(ekey(a, b), ())]
        if not cands:
            raise RuntimeError('refine_ring_to: 边 %d-%d 无邻接三角' % (a, b))
        ti = cands[0]
        tri = list(T[ti])
        unreg(ti, tri)
        c = [v for v in tri if v not in (a, b)][0]
        fwd = ((tri[0] == a and tri[1] == b) or (tri[1] == a and tri[2] == b)
               or (tri[2] == a and tri[0] == b))
        mids = []
        for q in range(1, k):
            p = P[a] + (P[b] - P[a]) * (q / float(k))
            mids.append(len(P))
            P.append(p)
        seq = ([a] + mids + [b]) if fwd else ([b] + mids[::-1] + [a])
        T[ti] = [seq[0], seq[1], c]
        reg(ti)
        for q in range(1, len(seq) - 1):
            T.append([seq[q], seq[q + 1], c])
            reg(len(T) - 1)
        newring.extend(mids)
    return np.asarray(P), np.array(T, np.int64), np.array(newring, np.int64)


def sort_ring_by_angle(P, ring, axis_y=True):
    """把环按绕竖轴的角度升序重排（两环同向，才能 1:1 桥接）。"""
    pts = P[ring]
    c = pts.mean(0)
    ang = np.arctan2(pts[:, 2] - c[2], pts[:, 0] - c[0])
    o = np.argsort(ang)
    return ring[o], ang[o], c


def f2(out):
    """踝以下新脚壳：素体脚表焊接 + 外推（净空自适应鞋腔）+ 趾端切盖 + 踝口桥接。"""
    jdoc = json.load(open(os.path.join(out, "F1.json"), encoding="utf-8"))
    ankle_y = jdoc["ankle_y"]
    f1 = np.load(os.path.join(out, "f1_keep.npz"))
    Pk = np.asarray(f1["pos"], np.float64)
    Tk = np.asarray(f1["tri"], np.int64).reshape(-1, 3)
    UVk = np.asarray(f1["uv"], np.float64)

    bd = np.load(BODY_NPZ)
    BP = np.asarray(bd["positions"], np.float64)
    BT = np.asarray(bd["triangles"], np.int64).reshape(-1, 3)
    hb = np.load(BODY_HEEL)
    HP = np.asarray(hb["positions"], np.float64)
    HN = np.asarray(hb["normals"], np.float64)
    sh = np.load(SHOE_HEEL)
    SP = np.asarray(sh["positions"], np.float64)
    ST = np.asarray(sh["triangles"], np.int64).reshape(-1, 3)
    sq = hm.SurfaceQuery(BP, BT)

    rep = dict(step="F2", ankle_y=ankle_y, sides={})
    pos_all, tri_all, uv_all, newv_all = [Pk], [Tk], [UVk], [np.zeros(len(Pk), bool)]
    base = len(Pk)
    for side, sgn in (("L", -1), ("R", 1)):
        yc = ankle_y[side]
        # 选整段小腿（不能用 y<yc+0.01 的顶点过滤：三角形全在内过滤会挖掉跨截面的三角，
        # 截面环会破成残段）；再由 clip_plane 切到 y=yc。
        sel = (np.sign(BP[:, 0]) == sgn) & (BP[:, 1] < yc + 0.08)
        vsel = np.where(sel)[0]
        loc = -np.ones(len(BP), np.int64)
        loc[vsel] = np.arange(len(vsel))
        tri = BT[sel[BT].all(1)]
        Tl = loc[tri]

        # --- 按位置焊接（tol 1e-6）+ 组平均
        inv, _uk = pos_groups(BP[vsel])
        ng = int(inv.max()) + 1
        cnt = np.bincount(inv, minlength=ng)
        Pw = np.zeros((ng, 3))
        np.add.at(Pw, inv, BP[vsel])
        Pw /= cnt[:, None]
        Tw = inv[Tl]
        Tw = Tw[(Tw[:, 0] != Tw[:, 1]) & (Tw[:, 1] != Tw[:, 2]) & (Tw[:, 2] != Tw[:, 0])]
        Nw = hm.vertex_normals(Pw, Tw)
        HPw = np.zeros((ng, 3))
        np.add.at(HPw, inv, HP[vsel])
        HPw /= cnt[:, None]
        HNw = np.zeros((ng, 3))
        np.add.at(HNw, inv, HN[vsel])
        HNw /= np.maximum(np.linalg.norm(HNw, axis=1, keepdims=True), 1e-12)

        # --- 高跟态沿素体法向到鞋内壁的距离 → 净空自适应外推
        t = ray_first_hit(HPw + 1e-5 * HNw, HNw, SP, ST)
        clear = np.where(np.isfinite(t), t, 1.2e-3)
        off = np.clip(np.minimum(1.2e-3, clear - 0.3e-3), 0.3e-3, 1.2e-3)
        Pout = Pw + off[:, None] * Nw

        # --- 踝口切平（保留 y<=yc）
        P2, T2, _ = clip_plane(Pout, Tw, 1, yc, keep_below=True)
        cyc = boundary_cycles(P2, T2)
        cand = [lp for lp in cyc if abs(lp[0][:, 1].mean() - yc) < 1e-9
                and abs(lp[0][:, 1].max() - yc) < 1e-9]
        if not cand:
            raise SystemExit("F2: %s 侧踝口切后无边界环（cycles=%d）" % (side, len(cyc)))
        ring_new = max(cand, key=lambda q: len(q[0]))

        # --- 趾端切 + 放样封口（sock_toe 口径）
        env = sf.build(BP, BT, float(sgn), 0.030, 0.130, y_max=min(0.11, yc))
        zc = TOE_ZC
        toe_band = (Pw[:, 2] > zc - 0.03)
        off_cap = float(np.median(off[toe_band])) if toe_band.any() else float(np.median(off))
        P3, T3, par, used, info = st.cut_and_cap(P2, T2, zc, env, off_cap, nring=9)
        fixed = st.repair_cap(P3, info["ring_start"], sq, 0.0009)
        # 焊合重合双顶点（切趾/放样后环口有重复顶点，boundary_cycles 会断成开放路径）
        P3, T3, _wmap = weld(P3, T3)

        # --- 新壳踝口环（切趾后重取；按角序）
        cyc3 = boundary_cycles(P3, T3)
        cand3 = [lp for lp in cyc3 if len(lp[0]) >= 4
                 and abs(lp[0][:, 1].mean() - yc) < 0.008]
        if not cand3:
            raise SystemExit("F2: %s 侧切趾后找不到踝口环（cycles=%d）" % (side, len(cyc3)))
        ring0 = max(cand3, key=lambda q: len(q[0]))
        ring_y_dev = float(np.abs(ring0[0][:, 1] - yc).max())
        ring_n0 = int(len(ring0[1]))

        # --- 源侧踝口环顶点（切平面上所有边界顶点，按角序）
        loops_k = boundary_loops(Pk, Tk)
        sidx = [lp[1] for lp in loops_k
                if abs(lp[0][:, 1].mean() - yc) < 1e-6 and np.sign(lp[0][:, 0].mean()) == sgn]
        sidx = np.unique(np.concatenate(sidx)) if sidx else np.zeros(0, np.int64)
        sp = Pk[sidx]
        cs = sp.mean(0)
        ang_s = np.arctan2(sp[:, 2] - cs[2], sp[:, 0] - cs[0])
        sp_ord = sp[np.argsort(ang_s)]
        N = max(int(len(sidx)), ring_n0, 24)
        rs = resample_loop(sp_ord, N)

        # --- 新壳环按弧长加密到 N，然后两侧同角序 1:1 桥接
        P3, T3, ring_idx = refine_ring_to(P3, T3, ring0[1], N)
        P3[ring_idx, 1] = yc
        c_new = P3[ring_idx].mean(0)
        ang_new = np.arctan2(P3[ring_idx, 2] - c_new[2], P3[ring_idx, 0] - c_new[0])
        shell_ring_idx = ring_idx[np.argsort(ang_new)]
        dup = len(P3) + np.arange(N)
        P4 = np.vstack([P3, rs])
        T4 = list(T3)
        cs2 = rs.mean(0)
        ang_dup = np.arctan2(rs[:, 2] - cs2[2], rs[:, 0] - cs2[0])
        dup = dup[np.argsort(ang_dup)]
        for k in range(N):
            a, b = dup[k], dup[(k + 1) % N]
            c2, d = shell_ring_idx[k], shell_ring_idx[(k + 1) % N]
            T4.append(np.array([a, b, d], np.int64))
            T4.append(np.array([a, d, c2], np.int64))
        T4 = np.array(T4, np.int64)
        # 桥接绕向：朝外
        br = T4[len(T3):]
        fn = np.cross(P4[br[:, 1]] - P4[br[:, 0]], P4[br[:, 2]] - P4[br[:, 0]])
        mid = P4[br].mean(1)
        rad = mid - np.array([[cs2[0], mid[:, 1].mean(), cs2[2]]])
        if float(np.einsum("ij,ij->i", fn, rad).sum()) < 0:
            T4[len(T3):] = br[:, [0, 2, 1]]

        # --- 读数
        sd_new = sq.signed(P3)[0]
        # 逐站环数（y 分带）
        y0 = float(P3[:, 1].min())
        st_rows = []
        for yv in np.arange(y0 + 0.004, yc, 0.012):
            lps = [q for q in section_loops(P4, T4, 1, float(yv)) if len(q) >= 3]
            st_rows.append(dict(y=r(float(yv), 4), n_loops=len(lps),
                                perim_mm=r(sum(loop_length(q) for q in lps) * 1000, 2)))
        fn_all = fg.tri_normals(P4, T4)
        ar_all = fg.tri_areas(P4, T4)
        ymin_b = float(BP[:, 1].min())
        down = (fn_all[:, 1] < -0.5)
        sole_faces = int(down.sum())
        sole_area = float(ar_all[down].sum() * 1e4)
        ztip = float(env.z[-1])
        apex = float(P4[len(P4) - 1, 2]) if N else None
        rep["sides"][side] = dict(
            body_patch_verts=int(len(vsel)), welded_verts=int(ng), welded_tris=int(len(Tw)),
            clear_mm=dict(p05=r(np.percentile(clear, 5) * 1000, 3),
                          p50=r(np.percentile(clear, 50) * 1000, 3),
                          p95=r(np.percentile(clear, 95) * 1000, 3),
                          min=r(clear.min() * 1000, 3), no_hit=int((~np.isfinite(t)).sum())),
            off_mm=dict(p05=r(np.percentile(off, 5) * 1000, 3),
                        p50=r(np.percentile(off, 50) * 1000, 3),
                        p95=r(np.percentile(off, 95) * 1000, 3), cap=r(off_cap * 1000, 3)),
            shell=dict(verts=int(len(P3)), tris=int(len(T3)), ring=int(N),
                       ring_before_dense=ring_n0,
                       ring_perim_mm=r(loop_length(rs) * 1000, 2),
                       ring_y_dev_mm=r(ring_y_dev * 1000, 4)),
            src_ring=dict(n_plane_verts=int(len(sidx)), resampled=int(N)),
            toe=dict(z_cut=zc, ring=int(info["ring"]), cycles=int(info["cycles"]),
                     z_apex=r(info["z_apex"], 5), body_toe_tip=r(ztip, 5),
                     clear_to_tip_mm=r((info["z_apex"] - ztip) * 1000, 3),
                     cap_repaired=int(fixed), new_verts=int(info["new_verts"])),
            body_dist_mm=dict(min=r(float(sd_new.min()) * 1000, 3),
                              p05=r(float(np.percentile(sd_new, 5)) * 1000, 3),
                              p50=r(float(np.percentile(sd_new, 50)) * 1000, 3),
                              sunk_verts=int((sd_new < -0.00005).sum())),
            stations=st_rows,
            sole=dict(downward_faces=sole_faces, downward_area_cm2=r(sole_area, 3),
                      min_y=r(float(P4[:, 1].min()), 5)),
        )
        # 累积
        nn = len(P4) - len(P3)
        pos_all.append(P4)
        tri_all.append(T4 + base)
        uvt = np.full((len(P4), 2), np.nan)
        uv_all.append(uvt)
        mv = np.zeros(len(P4), bool)
        mv[len(P3):] = True
        newv_all.append(mv)
        rep["sides"][side]["off_arr"] = None
        base += len(P4)

    P = np.vstack(pos_all)
    T = np.vstack(tri_all)
    UV = np.vstack(uv_all)
    ISNEW = np.concatenate(newv_all)
    np.savez(os.path.join(out, "f2_assembled.npz"), pos=P, tri=T, uv=UV, is_new_v=ISNEW)
    write_json(rep, os.path.join(out, "F2.json"))

    Nn = hm.vertex_normals(P, T)
    for cam in ("legs", "ankleL", "footS", "sole", "footF"):
        render([(P, T, None, np.array([200, 200, 200], float), Nn)], cam,
               os.path.join(out, "F2_%s.png" % cam))
    for side in ("L", "R"):
        s = rep["sides"][side]
        print("F2> %s 壳 %dv/%dt 环%d 长%.1fmm；离体 min %.3f/p05 %.3f/p50 %.3f mm；陷入 %d；"
              "趾尖留白 %.2f mm；朝下 %d 面 %.2f cm²"
              % (side, s["shell"]["verts"], s["shell"]["tris"], s["shell"]["ring"],
                 s["shell"]["ring_perim_mm"], s["body_dist_mm"]["min"],
                 s["body_dist_mm"]["p05"], s["body_dist_mm"]["p50"],
                 s["body_dist_mm"]["sunk_verts"], s["toe"]["clear_to_tip_mm"],
                 s["sole"]["downward_faces"], s["sole"]["downward_area_cm2"]))
    print("F2> 合计 %d 顶点 / %d 三角（新增壳 %d 顶点）"
          % (len(P), len(T), int(ISNEW.sum())))
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=("f1", "f2", "f3", "f4", "f5", "all"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    steps = ["f1", "f2", "f3", "f4", "f5"] if a.step == "all" else [a.step]
    for s in steps:
        globals()[s](a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
