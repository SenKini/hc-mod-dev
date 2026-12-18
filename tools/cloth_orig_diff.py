# -*- coding: utf-8 -*-
"""cloth_orig_diff.py -- 源件 vs 产物 的「精确差异」三层客观读数（几何 / 贴图 / 视觉）。

用途：任何服装件（袜 / 上衣 / 下装 / 手套 / 鞋）做完后，拿 **源 blend + 源贴图** 与
**交付包（或产物 npz）+ 包内图集** 逐项比对，输出可复核的数字与热图，不依赖人眼。
口径与源基准一致：只有「源件 + 游戏素体」是基准，产物是待测量的那一侧。

三层读数
--------
1) 几何层（源↔产物逐点对应，对应关系用 **UV 相同 = 同源点** 建立；产物新增点记 added）
   - 位移场：配准（相似变换 s/R/t，从 UV 对应点做 Umeyama 拟合并做两轮外点剔除）后
     `|prod - (s*R*src + t)|` 的 p50 / p95 / max（mm）+ 最大处坐标与部位
   - 拉伸场：每条源边在产物里的长度比 `len_prod / (s*len_src)`；>1.15 记拉伸、<0.85 记压缩，
     报占比 / p50 / p95 / max / 最热区（部位 + 世界坐标）
   - 分裂与边界：产物开放边界边 vs 源开放边界边（按顶点对应映射）。
     两端都能对上「源边界顶点」的 = **源设计开口**；对不上的 = **新增边界（分裂/缺口）**
   - 配件：产物逐个连通件的 (a) 到素体的最小有符号距离（陷入读数）、(b) 相对源同名连通件
     质心偏移（mm）
   - 覆盖：产物在「脚底带」（素体脚底平面 +Z 以内）与「趾端带」的面数 / 面积（cm²），
     以及源开口环投影面积的覆盖比 —— 用来判「源开口 vs 产物补面」
2) 贴图层：对产物每个三角，用它自己的 UV 在 **源贴图** 与 **产物图集** 分别采样，
   逐三角取像素差均值；报 p50 / p95 / 超标占比（> 8/255）与最不符的区域
3) 视觉层：`tools/tex_render.py` 同机位渲源与产物（默认 front,three,feet；离线预检，不作验收），
   出剪影 IoU、逐像素差与红蓝叠加图

输出（--out 目录）
------------------
    diff.json            全部读数（机器可读，供报告引用）
    stretch_heat.png     拉伸/压缩热图（front + left 两个正交投影）
    texdiff_heat.png     贴图差异热图（同上投影）
    boundary_heat.png    新增边界 / 源设计开口分布
    sink_heat.png        逐顶点到素体有符号距离（陷入为负）
    visual_diff_src_<view>.png / visual_diff_prod_<view>.png / visual_diff_<view>.png
    REPORT.md            自动生成的文字摘要（数字全部来自 diff.json）

用法
----
    python tools/cloth_orig_diff.py --name sock \
        --src-blend "blender/花火1.0/花火1.0_Tpose_袜子.blend" \
        --src-tex out/scratch/sock_fresh/tex/衣服.png \
        --prod-bundle dist/Sparkle_Socks/abdata/chara/MOD/hanabi/cloth/hanabi_socks.unity3d \
        --prod-tex-name t_cf_socks_tundere00 \
        --body work/verify/body.npz --out out/scratch/orig_diff/sock

    # 也可以喂已有导出（省掉 blender 启动）
    python tools/cloth_orig_diff.py --name top --src-npz <src_export.npz> ...

约定：`--src-objs` 为空 = 取 blend 里全部 MESH 对象；源坐标原样使用（缩放由相似拟合吸收）。
"""
import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "tools", "ab"))
sys.path.insert(0, os.path.join(REPO, "tools"))

BLENDER_DEFAULT = r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe"

# ---------------------------------------------------------------- blender 侧导出
BLENDER_EXPORT = r'''
import bpy, sys, json, os
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1:]
out_path, tokens = argv[0], [t for t in argv[1].split(",") if t]
objs = [o for o in bpy.data.objects
        if o.type == "MESH" and (not tokens or any(t in o.name for t in tokens))]

pos, uvs, tris, mats, tri_mat, names, ranges = [], [], [], [], [], [], []
for o in objs:
    me = o.data
    me.calc_loop_triangles()
    uvl = me.uv_layers.active
    mw = o.matrix_world
    cache = {}
    v0, t0 = len(pos), len(tris)
    for t in me.loop_triangles:
        mi = t.material_index
        if mi < len(me.materials) and me.materials[mi]:
            mn = me.materials[mi].name
        else:
            mn = "mat%d" % mi
        if mn not in mats:
            mats.append(mn)
        tri = []
        for li in t.loops:
            lp = me.loops[li]
            if uvl is not None:
                uv = uvl.data[li].uv
                uv = (float(uv[0]), float(uv[1]))
            else:
                uv = (0.0, 0.0)
            key = (lp.vertex_index, round(uv[0], 5), round(uv[1], 5))
            j = cache.get(key)
            if j is None:
                co = mw @ me.vertices[lp.vertex_index].co
                j = len(pos)
                cache[key] = j
                pos.append([float(co.x), float(co.y), float(co.z)])
                uvs.append([uv[0], uv[1]])
            tri.append(j)
        tris.append(tri)
        tri_mat.append(mats.index(mn))
    names.append(o.name)
    ranges.append([v0, len(pos), t0, len(tris)])

np.savez_compressed(out_path,
                    pos=np.asarray(pos, np.float64).reshape(-1, 3),
                    uv=np.asarray(uvs, np.float64).reshape(-1, 2),
                    tri=np.asarray(tris, np.int64).reshape(-1, 3),
                    tri_mat=np.asarray(tri_mat, np.int64),
                    mats=np.asarray(mats, dtype=object),
                    obj_names=np.asarray(names, dtype=object),
                    obj_ranges=np.asarray(ranges, np.int64).reshape(-1, 4))
print("SRCEXPORT>", out_path, "verts", len(pos), "tris", len(tris), "objs", names)
'''


def export_src_blend(blend, objs, out_npz, blender=BLENDER_DEFAULT):
    """用 blender 无界面导出源网格（位置 / UV / 三角 / 材质），不写回任何 blend。"""
    script = os.path.join(tempfile.mkdtemp(prefix="origdiff_"), "src_export.py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(BLENDER_EXPORT)
    cmd = [blender, "-b", blend, "--python", script, "--", out_npz, objs or ""]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not os.path.exists(out_npz):
        raise SystemExit("blender 导出失败：\n%s\n%s" % (r.stdout[-3000:], r.stderr[-3000:]))
    for line in (r.stdout or "").splitlines():
        if line.startswith("SRCEXPORT>"):
            print("   ", line)
    return out_npz


# ---------------------------------------------------------------- UnityPy 侧解码
FMT_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4, 12: 4, 13: 4, 14: 4}


def decode_mesh(tree):
    vd = tree["m_VertexData"]
    n = int(vd["m_VertexCount"])
    ch = vd["m_Channels"]
    buf = vd["m_DataSize"]
    if isinstance(buf, str):
        buf = buf.encode("latin-1", "surrogateescape")
    strides = {}
    for c in ch:
        if c["dimension"]:
            strides[c["stream"]] = strides.get(c["stream"], 0) + c["dimension"] * FMT_SIZE[c["format"]]
    offs, acc = {}, 0
    for s in sorted(strides):
        offs[s] = acc
        acc = (acc + strides[s] * n + 15) & ~15
    out = {}
    for idx, key in ((0, "pos"), (1, "nrm"), (4, "uv0")):
        c = ch[idx]
        if c["dimension"] == 0:
            out[key] = None
            continue
        fmt, dim = c["format"], c["dimension"]
        arr = np.zeros((n, dim), np.float64)
        for i in range(n):
            p = offs[c["stream"]] + i * strides[c["stream"]] + c["offset"]
            if fmt in (0, 14):
                arr[i] = struct.unpack_from("<%df" % dim, buf, p)
            elif fmt == 1:
                arr[i] = struct.unpack_from("<%de" % dim, buf, p)
            else:
                raise SystemExit("unsupported format %s on channel %d" % (fmt, idx))
        out[key] = arr
    idxb = tree["m_IndexBuffer"]
    if isinstance(idxb, str):
        idxb = idxb.encode("latin-1", "surrogateescape")
    out["tri"] = np.frombuffer(bytes(idxb), dtype="<u2").reshape(-1, 3).astype(np.int64)
    return out


def load_prod(args):
    """产物：从包回读网格 + 主贴图；或直接读 npz + png。"""
    pos = uv = tri = None
    tex = None
    bundle_mesh = None
    if args.prod_npz:
        d = np.load(args.prod_npz, allow_pickle=True)
        pos = np.asarray(d["positions"] if "positions" in d.files else d["pos"], np.float64)
        uv = np.asarray(d["uv0"] if "uv0" in d.files else d["uv"], np.float64)
        t = np.asarray(d["triangles"] if "triangles" in d.files else d["tri"], np.int64)
        tri = t.reshape(-1, 3)
        if args.prod_tex:
            tex = Image.open(args.prod_tex).convert("RGB")
    if args.prod_bundle:
        import UnityPy
        env = UnityPy.load(args.prod_bundle)
        want = args.prod_mesh
        for o in env.objects:
            if o.type.name == "Mesh":
                tt = o.read_typetree()
                nm = tt.get("m_Name") or ""
                if want and want not in nm:
                    continue
                m = decode_mesh(tt)
                if pos is None:
                    pos, uv, tri, bundle_mesh = m["pos"], m["uv0"], m["tri"], nm
                if pos is not None and (not args.prod_tex_name or tex is not None):
                    break
            elif o.type.name == "Texture2D" and args.prod_tex_name:
                tt = o.read_typetree()
                if tt.get("m_Name") == args.prod_tex_name and tex is None:
                    tex = o.read().image.convert("RGB")
    if pos is None:
        raise SystemExit("没有产物网格输入（--prod-bundle 或 --prod-npz）")
    return dict(pos=pos, uv=uv, tri=tri, tex=tex, mesh_name=bundle_mesh)


# ---------------------------------------------------------------- 相似拟合
def fit_similarity(A, B, iters=3, allow_reflect=True):
    """A(src)->B(prod) 的 s/R/t（Umeyama），带外点剔除。返回 (s,R,t,mask)。

    allow_reflect=True 允许**反射**：源 blend 与游戏坐标轴不同手性（源→游戏 x 取反），
    强制 det(R)=+1 会把正确解变成一个大残差的旋转，所以默认不约束手性。
    """
    a0, b0 = A.shape[0], B.shape[0]
    n = min(a0, b0)
    A, B = A[:n], B[:n]
    mask = np.ones(n, bool)
    s, R, t = 1.0, np.eye(3), np.zeros(3)
    for _ in range(iters):
        Ap, Bp = A[mask], B[mask]
        mu_a, mu_b = Ap.mean(0), Bp.mean(0)
        Aa, Bb = Ap - mu_a, Bp - mu_b
        cov = Bb.T @ Aa / max(len(Ap), 1)
        U, S, Vt = np.linalg.svd(cov)
        D = np.eye(3)
        if not allow_reflect:
            if np.linalg.det(U) * np.linalg.det(Vt) < 0:
                D[2, 2] = -1.0
        R = U @ D @ Vt
        var_a = (Aa ** 2).sum() / max(len(Ap), 1)
        s = float(np.trace(np.diag(S) @ D) / var_a) if var_a > 0 else 1.0
        t = mu_b - s * R @ mu_a
        res = np.linalg.norm((s * (R @ A.T)).T + t - B, axis=1)
        thr = np.percentile(res, 95) * 3.0
        new = res <= max(thr, 1e-9)
        if new.sum() < 3 or np.array_equal(new, mask):
            break
        mask = new
    return s, R, t, mask


# ---------------------------------------------------------------- 小工具
def region_of(p):
    """按高度把世界坐标点归到部位（HC 素体尺度，米）。"""
    y = float(p[1])
    if y < 0.055:
        return "脚/趾"
    if y < 0.20:
        return "踝/脚背"
    if y < 0.30:
        return "小腿下"
    if y < 0.45:
        return "小腿/袜筒"
    if y < 0.52:
        return "膝"
    if y < 0.72:
        return "大腿/袜口"
    if y < 0.90:
        return "髋/腰"
    if y < 1.25:
        return "躯干"
    return "上胸/肩颈"


def sgn_dist_to_body(P, body_pos, body_nrm, body_tri, k=1, chunk=2048):
    """点到素体的最近点距离 + 用最近点法线定符号（负 = 在体内）。"""
    from scipy.spatial import cKDTree
    tree = cKDTree(body_pos)
    d, i = tree.query(P, k=k)
    d = np.atleast_1d(d)
    i = np.atleast_1d(i)
    n = body_nrm[i]
    v = P - body_pos[i]
    dot = (v * n).sum(1)
    return np.sign(dot) * d, i


def boundary_edges(tri):
    """开放边界边：只被一个三角使用的边。返回 (E,2) 顶点索引。"""
    e = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]], 0)
    e = np.sort(e, 1)
    key = e[:, 0].astype(np.int64) * (int(e[:, 1].max()) + 1) + e[:, 1]
    _, first, cnt = np.unique(key, return_index=True, return_counts=True)
    return e[first][cnt == 1]


def edge_len(P, E):
    return np.linalg.norm(P[E[:, 0]] - P[E[:, 1]], axis=1)


def to_vertex(P, tri, tvals):
    """逐三角值 -> 逐顶点值（邻三角均值）。"""
    acc2 = np.zeros(len(P))
    cnt = np.zeros(len(P))
    for k in range(3):
        np.add.at(acc2, tri[:, k], tvals)
        np.add.at(cnt, tri[:, k], 1.0)
    return acc2 / np.maximum(cnt, 1.0)


def components(nv, tri):
    parent = np.arange(nv)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in tri:
        ra, rb, rc = find(a), find(b), find(c)
        parent[rb] = ra
        parent[rc] = ra
    roots = np.array([find(i) for i in range(nv)])
    return roots


CMAP = [(0.0, (40, 70, 200)), (0.35, (40, 200, 120)), (0.6, (240, 210, 60)),
        (0.85, (240, 130, 40)), (1.0, (220, 40, 40))]


def colormap(v, vmin, vmax):
    x = 0.0 if vmax <= vmin else (v - vmin) / (vmax - vmin)
    x = min(max(x, 0.0), 1.0)
    for i in range(len(CMAP) - 1):
        a, ca = CMAP[i]
        b, cb = CMAP[i + 1]
        if a <= x <= b:
            w = 0 if b == a else (x - a) / (b - a)
            return tuple(int(ca[j] * (1 - w) + cb[j] * w) for j in range(3))
    return CMAP[-1][1]


def raster_views(P, tri, vvals, path, title_bands, px_per_m=1600.0, size=(760, 760), bg=(250, 250, 250)):
    """两个正交投影（front = x/y，left = z/y）逐三角上色，出热图；vvals 为逐顶点值。"""
    vvals = np.asarray(vvals, np.float64)
    vals = vvals[tri].mean(1)
    vmin, vmax = float(np.min(vals)), float(np.max(vals))
    views = [("front", 0, 1, 1), ("left", 2, 1, -1)]
    canvas = Image.new("RGB", (size[0] * len(views), size[1] + 26), bg)
    dr = ImageDraw.Draw(canvas)
    for vi, (nm, ax, ay, flip) in enumerate(views):
        u = P[:, ax] * px_per_m * flip
        v = -P[:, ay] * px_per_m
        u0, v0 = u.min(), v.min()
        for t in range(len(tri)):
            i0, i1, i2 = tri[t]
            pts = [(u[i0] - u0 + 6, v[i0] - v0 + 30),
                   (u[i1] - u0 + 6, v[i1] - v0 + 30),
                   (u[i2] - u0 + 6, v[i2] - v0 + 30)]
            dr.polygon(pts, fill=colormap(vals[t], vmin, vmax))
        dr.text((vi * size[0] + 10, 8), "%s  [%.3f .. %.3f] %s" % (nm, vmin, vmax, title_bands), fill=(20, 20, 20))
    canvas.save(path)


# ---------------------------------------------------------------- 贴图采样
def sample_bilinear(img_arr, uv):
    """uv: (N,2) 0..1（Unity 口径，v 向上），返回 (N,3) float。"""
    h, w, _ = img_arr.shape
    x = np.clip(uv[:, 0], 0, 1) * (w - 1)
    y = np.clip(1.0 - uv[:, 1], 0, 1) * (h - 1)
    x0 = np.floor(x).astype(int)
    y0 = np.floor(y).astype(int)
    x1 = np.clip(x0 + 1, 0, w - 1)
    y1 = np.clip(y0 + 1, 0, h - 1)
    fx = (x - x0)[:, None]
    fy = (y - y0)[:, None]
    a = img_arr[y0, x0].astype(np.float64)
    b = img_arr[y0, x1].astype(np.float64)
    c = img_arr[y1, x0].astype(np.float64)
    d = img_arr[y1, x1].astype(np.float64)
    return (a * (1 - fx) * (1 - fy) + b * fx * (1 - fy) + c * (1 - fx) * fy + d * fx * fy)


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="源件 vs 产物 精确差异（几何 / 贴图 / 视觉三层）")
    ap.add_argument("--name", required=True, help="本次比对的短名（用于文件与报告）")
    ap.add_argument("--src-blend", help="源 .blend（只读打开，不写回）")
    ap.add_argument("--src-objs", default="", help="源对象名子串，逗号分隔；空 = 全部 MESH")
    ap.add_argument("--src-npz", help="已有源导出 npz（跳过 blender）")
    ap.add_argument("--src-tex", help="源贴图 png")
    ap.add_argument("--prod-bundle", help="产物 .unity3d")
    ap.add_argument("--prod-mesh", default="", help="产物网格名子串")
    ap.add_argument("--prod-tex-name", default="", help="产物包内主贴图名")
    ap.add_argument("--prod-npz", help="产物 npz（positions/uv0/triangles）")
    ap.add_argument("--prod-tex", help="产物图集 png")
    ap.add_argument("--body", default=os.path.join(REPO, "work", "verify", "body.npz"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--uv-tol", type=float, default=1.0e-3, help="UV 对应容差（归一化）")
    ap.add_argument("--match-gate", type=float, default=0.020,
                    help="配准后空间重选门限（米）；要大于真实贴体位移，否则把形位差异当成错配")
    ap.add_argument("--fit-min-y", type=float, default=0.15,
                    help="参与相似拟合的最小高度（米）：源件脚部是踬脚姿态，只用小腿以上的点拟合，"
                         "否则把「回平足」当成配准误差（实际位移会按部位分开报）")
    ap.add_argument("--stretch-hi", type=float, default=1.15)
    ap.add_argument("--stretch-lo", type=float, default=0.85)
    ap.add_argument("--tex-tol", type=float, default=8.0, help="贴图差阈值（0..255 均值）")
    ap.add_argument("--views", default="front,three,feet")
    ap.add_argument("--size", default="900")
    ap.add_argument("--blender", default=BLENDER_DEFAULT)
    ap.add_argument("--no-visual", action="store_true")
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    rep = dict(name=a.name, inputs={k: getattr(a, k) for k in
                                   ("src_blend", "src_objs", "src_npz", "src_tex", "prod_bundle",
                                    "prod_npz", "prod_tex", "body", "uv_tol", "stretch_hi",
                                    "stretch_lo", "tex_tol", "views", "out")})

    # ---- 源
    src_npz = a.src_npz
    if not src_npz:
        if not a.src_blend:
            raise SystemExit("需要 --src-blend 或 --src-npz")
        src_npz = os.path.join(a.out, "%s_src.npz" % a.name)
        print("SRC> blender 导出 %s" % a.src_blend)
        export_src_blend(a.src_blend, a.src_objs, src_npz, a.blender)
    sd = np.load(src_npz, allow_pickle=True)
    S_pos = np.asarray(sd["pos"], np.float64)
    S_uv = np.asarray(sd["uv"], np.float64)
    S_tri = np.asarray(sd["tri"], np.int64).reshape(-1, 3)
    S_mats = [str(x) for x in sd["mats"]] if "mats" in sd.files else []
    S_tri_mat = np.asarray(sd["tri_mat"], np.int64) if "tri_mat" in sd.files else np.zeros(len(S_tri), np.int64)
    print("SRC> verts %d  tris %d  mats %s" % (len(S_pos), len(S_tri), S_mats))
    if len(S_pos) == 0:
        raise SystemExit("源导出为空：检查 --src-objs 子串（%r）是否匹配 blend 里的对象名" % a.src_objs)
    rep["src"] = dict(npz=os.path.abspath(src_npz), verts=int(len(S_pos)), tris=int(len(S_tri)),
                      mats=S_mats, bbox=[[round(float(x), 4) for x in S_pos.min(0)],
                                         [round(float(x), 4) for x in S_pos.max(0)]])

    # ---- 产物
    prod = load_prod(a)
    P_pos, P_uv, P_tri = prod["pos"], prod["uv"], prod["tri"]
    print("PROD> verts %d  tris %d  mesh=%s  tex=%s" % (len(P_pos), len(P_tri), prod["mesh_name"],
                                                        None if prod["tex"] is None else prod["tex"].size))
    rep["prod"] = dict(verts=int(len(P_pos)), tris=int(len(P_tri)), mesh=prod["mesh_name"],
                       tex=None if prod["tex"] is None else list(prod["tex"].size),
                       bbox=[[round(float(x), 4) for x in P_pos.min(0)],
                             [round(float(x), 4) for x in P_pos.max(0)]])

    # ---- 对应：UV 门控 + 配准后双向最近（UV 相同 = 同源点；UV 拆分造成的重复点用空间消歧）
    from scipy.spatial import cKDTree
    stree = cKDTree(S_uv)
    kc = min(16, len(S_uv))
    d_uv, idx = stree.query(P_uv, k=kc)
    cand = [(p, int(idx[p, j]), float(d_uv[p, j]))
            for p in range(len(P_uv)) for j in range(kc) if d_uv[p, j] <= a.uv_tol]
    rep["correspondence_candidates"] = len(cand)
    if len(cand) < 6:
        raise SystemExit("UV 对上点太少（%d），检查源 UV 与产物 UV 是否同口径" % len(cand))

    # 1) RANSAC 相似拟合（只用在 --fit-min-y 以上的配对：源件脚部是踬脚姿态，
    #    把脚也算进相似拟合会把「回平足」误计入配准残差）
    fit_ok = np.array([P_pos[p][1] >= a.fit_min_y for p, _, _ in cand], bool)
    rng = np.random.default_rng(0)
    best_inl = None
    C_ind = np.where(fit_ok)[0]
    if len(C_ind) < 6:
        C_ind = np.arange(len(cand))
    Pc = np.array([P_pos[p] for p, _, _ in cand])
    Sc = np.array([S_pos[s] for _, s, _ in cand])
    pidx = np.array([p for p, _, _ in cand])
    for _ in range(400):
        pick = rng.choice(C_ind, 3, replace=False)
        if len(set(pidx[pick].tolist())) < 3:
            continue
        try:
            s0, R0, t0, _ = fit_similarity(Sc[pick], Pc[pick], iters=1)
        except Exception:
            continue
        res0 = np.linalg.norm((s0 * (R0 @ Sc[C_ind].T)).T + t0 - Pc[C_ind], axis=1)
        inl = np.zeros(len(cand), bool)
        inl[C_ind[res0 < 0.010]] = True
        if best_inl is None or inl.sum() > best_inl.sum():
            best_inl = inl
    if best_inl is None or best_inl.sum() < 6:
        raise SystemExit("配准失败：RANSAC 无足够内点")
    s, R, t, _ = fit_similarity(Sc[best_inl], Pc[best_inl])

    # 2) 迭代：双向最近（UV 门控）+ 重拟合。gate 要大于真实贴体位移，否则把形位差异当错配
    gate = float(a.match_gate)
    AS = (s * (R @ S_pos.T)).T + t
    ps2p = np.full(len(S_pos), -1, np.int64)
    pp2s = np.full(len(P_pos), -1, np.int64)
    for _round in range(3):
        abest = np.full(len(S_pos), np.inf)
        pbest = np.full(len(P_pos), np.inf)
        ps2p[:] = -1
        pp2s[:] = -1
        for p, sv, _du in cand:
            e = float(np.linalg.norm(AS[sv] - P_pos[p]))
            if e < pbest[p] and e < gate:
                pbest[p], pp2s[p] = e, sv
            if e < abest[sv] and e < gate:
                abest[sv], ps2p[sv] = e, p
        good_s = ps2p >= 0
        good_s &= P_pos[np.maximum(ps2p, 0)][:, 1] >= a.fit_min_y
        if good_s.sum() < 6:
            good_s = ps2p >= 0
        if good_s.sum() < 6:
            break
        s, R, t, _ = fit_similarity(S_pos[good_s], P_pos[ps2p[good_s]], iters=1)
        AS = (s * (R @ S_pos.T)).T + t
    disp_p = np.full(len(P_pos), np.nan)
    m = pp2s >= 0
    disp_p[m] = np.linalg.norm(AS[pp2s[m]] - P_pos[m], axis=1) * 1000.0
    rep["correspondence"] = dict(
        matched_verts=int(m.sum()),
        added_verts=int((~m).sum()),
        added_ratio=round(float((~m).mean()), 6),
        src_total=int(len(S_pos)),
        src_matched=int((ps2p >= 0).sum()),
        src_unmatched=int((ps2p < 0).sum()),
        uv_tol=a.uv_tol,
        match_gate_mm=round(gate * 1000, 3),
        ransac_inliers=int(best_inl.sum()),
        method="UV 合法候选内取空间最近（每顶点独立，不强求一对一）+ 三轮重拟合",
    )

    # ---- 配准残差（最终对应集）
    res_all = disp_p[m] / 1000.0
    rep["fit"] = dict(scale=round(s, 6),
                      R=[[round(float(x), 6) for x in row] for row in R],
                      t=[round(float(x), 6) for x in t],
                      inlier_ratio=round(float((res_all < 0.010).mean()), 4),
                      residual_mm=dict(p50=round(float(np.percentile(res_all, 50) * 1000), 3),
                                       p95=round(float(np.percentile(res_all, 95) * 1000), 3),
                                       max=round(float(res_all.max() * 1000), 3)))

    # ---- 1 位移场
    disp = disp_p[m]
    worst_idx = int(np.where(m)[0][int(np.argmax(disp))])
    reg_buckets = {}
    for p, dval in zip(np.where(m)[0], disp):
        reg_buckets.setdefault(region_of(P_pos[p]), []).append(float(dval))
    per_region = {k: dict(n=len(v), p50=round(float(np.percentile(v, 50)), 3),
                          p95=round(float(np.percentile(v, 95)), 3),
                          max=round(float(np.max(v)), 3))
                  for k, v in sorted(reg_buckets.items())}
    rep["displacement"] = dict(
        p50=round(float(np.percentile(disp, 50)), 3),
        p95=round(float(np.percentile(disp, 95)), 3),
        max=round(float(disp.max()), 3),
        over_2mm_ratio=round(float((disp > 2.0).mean()), 4),
        worst_at=[round(float(x), 4) for x in P_pos[worst_idx]],
        worst_region=region_of(P_pos[worst_idx]),
        per_region=per_region,
    )

    # ---- 2 拉伸场（源边 -> 产物边）
    sedges = np.unique(np.sort(np.concatenate(
        [S_tri[:, [0, 1]], S_tri[:, [1, 2]], S_tri[:, [2, 0]]]), 1), axis=0)
    pmap = ps2p
    keep = (pmap[sedges[:, 0]] >= 0) & (pmap[sedges[:, 1]] >= 0)
    E_s = sedges[keep]
    E_p = np.stack([pmap[E_s[:, 0]], pmap[E_s[:, 1]]], 1)
    distinct = E_p[:, 0] != E_p[:, 1]
    E_s, E_p = E_s[distinct], E_p[distinct]
    l_s = edge_len(S_pos, E_s) * s
    l_p = edge_len(P_pos, E_p)
    ok = (l_s > 1e-9) & (l_p > 1e-9)      # 产物里两个不同顶点落在同一位置 = UV 拆分重复点，不计入比值统计
    ratio = l_p[ok] / l_s[ok]
    E_ok, Ep_ok = E_s[ok], E_p[ok]
    hot = np.argsort(-np.abs(np.log(np.clip(ratio, 1e-6, 1e6))))[:10]
    rep["stretch"] = dict(
        edges=int(ok.sum()),
        ratio_p50=round(float(np.percentile(ratio, 50)), 4),
        ratio_p95=round(float(np.percentile(ratio, 95)), 4),
        ratio_max=round(float(ratio.max()), 4),
        ratio_min=round(float(ratio.min()), 4),
        stretched=int((ratio > a.stretch_hi).sum()),
        stretched_ratio=round(float((ratio > a.stretch_hi).mean()), 4),
        compressed=int((ratio < a.stretch_lo).sum()),
        compressed_ratio=round(float((ratio < a.stretch_lo).mean()), 4),
        hotspots=[dict(src_edge=[int(E_ok[h][0]), int(E_ok[h][1])],
                       ratio=round(float(ratio[h]), 4),
                       src_len_mm=round(float(l_s[ok][h] * 1000), 3),
                       prod_len_mm=round(float(l_p[ok][h] * 1000), 3),
                       at=[round(float(x), 4) for x in P_pos[Ep_ok[h]].mean(0)],
                       region=region_of(P_pos[Ep_ok[h]].mean(0))) for h in hot],
    )
    # 逐源顶点拉伸值（邻边比值中位）-> 逐产物顶点供热图
    vval = np.full(len(S_pos), np.nan)
    acc = {}
    for k, e in enumerate(E_ok):
        for v in e:
            acc.setdefault(int(v), []).append(ratio[k])
    for v, lst in acc.items():
        vval[v] = float(np.median(lst))
    p_vval = np.full(len(P_pos), np.nan)
    okp = pmap >= 0
    p_vval[pmap[okp]] = vval[okp]
    raster_views(P_pos, P_tri, np.nan_to_num(p_vval, nan=1.0),
                 os.path.join(a.out, "stretch_heat.png"),
                 "stretch ratio  [1.0 = 保长]")

    # ---- 3 边界（源设计开口 vs 新增分裂）
    S_be = boundary_edges(S_tri)
    P_be = boundary_edges(P_tri)
    src_bverts = set(int(v) for v in S_be.reshape(-1))
    prod_b_map = {int(p): int(sv) for p, sv in enumerate(pp2s) if sv >= 0}
    is_src_design = np.zeros(len(P_be), bool)
    for k, (u, v) in enumerate(P_be):
        su, sv = prod_b_map.get(int(u)), prod_b_map.get(int(v))
        if su is not None and sv is not None and su in src_bverts and sv in src_bverts:
            is_src_design[k] = True
    new_be = P_be[~is_src_design]
    new_len = edge_len(P_pos, new_be) if len(new_be) else np.zeros(0)
    rep["boundary"] = dict(
        src_boundary_edges=int(len(S_be)),
        src_boundary_length_mm=round(float(edge_len(S_pos, S_be).sum() * s * 1000), 3),
        prod_boundary_edges=int(len(P_be)),
        prod_boundary_length_mm=round(float(edge_len(P_pos, P_be).sum() * 1000), 3),
        source_design_edges=int(is_src_design.sum()),
        source_design_length_mm=round(float(edge_len(P_pos, P_be[is_src_design]).sum() * 1000)
                                      if is_src_design.any() else 0.0, 3),
        new_edges=int(len(new_be)),
        new_length_mm=round(float(new_len.sum() * 1000), 3) if len(new_be) else 0.0,
        new_edge_samples=[dict(at=[round(float(x), 4) for x in P_pos[e].mean(0)],
                               len_mm=round(float(edge_len(P_pos, e[None, :])[0] * 1000), 3),
                               region=region_of(P_pos[e].mean(0)))
                          for e in new_be[:15]],
    )
    # 边界热图：源设计=蓝，新增=红
    bval = np.zeros(len(P_pos))
    for u, v in P_be[is_src_design]:
        bval[[int(u), int(v)]] = 0.0
    for u, v in new_be:
        bval[[int(u), int(v)]] = 1.0
    raster_views(P_pos, P_tri, np.where(bval > 0.5, 1.0, 0.35),
                 os.path.join(a.out, "boundary_heat.png"), "boundary: 0.35=源设计开口  1.0=新增边界")

    # ---- 4 配件：逐连通件 min sd + 相对源偏移
    if os.path.exists(a.body):
        bd = np.load(a.body, allow_pickle=True)
        B_pos = np.asarray(bd["positions"], np.float64)
        B_nrm = np.asarray(bd["normals"], np.float64)
        sd, _ = sgn_dist_to_body(P_pos, B_pos, B_nrm, None)
        roots = components(len(P_pos), P_tri)
        S_roots = components(len(S_pos), S_tri)
        comps = []
        for r in np.unique(roots):
            vids = np.where(roots == r)[0]
            if len(vids) < 4:
                continue
            sv = [prod_b_map[int(i)] for i in vids if int(i) in prod_b_map]
            if len(sv) >= 3:
                sroot = np.bincount(S_roots[np.array(sv)]).argmax()
                svids = np.where(S_roots == sroot)[0]
                off = (P_pos[vids].mean(0) - (s * (R @ S_pos[svids].mean(0)) + t)) * 1000.0
                off = round(float(np.linalg.norm(off)), 3)
            else:
                off = None
            comps.append(dict(verts=int(len(vids)), tris=int((np.isin(P_tri, vids).all(1)).sum()),
                              min_sd_mm=round(float(sd[vids].min() * 1000), 3),
                              centroid=[round(float(x), 4) for x in P_pos[vids].mean(0)],
                              region=region_of(P_pos[vids].mean(0)),
                              src_centroid_offset_mm=off,
                              added=not sv))
        comps.sort(key=lambda c: c["min_sd_mm"])
        rep["components"] = dict(
            count=len(comps),
            below0=int(sum(1 for c in comps if c["min_sd_mm"] < 0)),
            verts_below0=int((sd < 0).sum()),
            min_sd_mm=round(float(sd.min() * 1000), 3),
            deepest=comps[:6],
        )
        raster_views(P_pos, P_tri, np.clip(sd * 1000.0, -3.0, 3.0),
                     os.path.join(a.out, "sink_heat.png"), "sd to body (mm), <0 = inside")

        # ---- 5 覆盖：脚底带 / 趾端带
        ymin_body = float(B_pos[:, 1].min())
        foot = B_pos[B_pos[:, 1] < ymin_body + 0.12]
        foot_area = 0.0
        q = np.sort(foot[:, [0, 2]], 0)
        cov = dict(body_sole_y=round(ymin_body, 4))
        band = ymin_body + 0.030
        tri_y = P_pos[P_tri][:, :, 1]
        v0 = P_pos[P_tri[:, 0]]
        v1 = P_pos[P_tri[:, 1]]
        v2 = P_pos[P_tri[:, 2]]
        fn = np.cross(v1 - v0, v2 - v0)
        fn = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
        area_t = 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)
        sole_tri = (tri_y < band).all(1)
        down_tri = sole_tri & (fn[:, 1] < -0.5)
        cov["band_y_below"] = round(band, 4)
        cov["prod_band_faces"] = int(sole_tri.sum())
        cov["prod_band_area_cm2"] = round(float(area_t[sole_tri].sum() * 1e4), 3)
        cov["prod_downward_faces"] = int(down_tri.sum())
        cov["prod_downward_area_cm2"] = round(float(area_t[down_tri].sum() * 1e4), 3)
        cov["prod_min_y"] = round(float(P_pos[:, 1].min()), 4)
        cov["src_min_y_registered"] = round(float(((s * (R @ S_pos.T)).T + t)[:, 1].min()), 4)
        zmax = float(P_pos[:, 2].max())
        toe_tri = ((tri_y < band + 0.02).all(1)) & ((P_pos[P_tri][:, :, 2] > zmax - 0.03).all(1))
        cov["prod_toe_faces"] = int(toe_tri.sum())
        cov["prod_toe_area_cm2"] = round(float(area_t[toe_tri].sum() * 1e4), 3)
        cov["note"] = ("向下法线面 = 补底片（源件无袜底时应为 0）；"
                      "band 内面只是侧壁不算覆盖")
        rep["coverage"] = cov
    else:
        rep["components"] = None
        rep["coverage"] = None

    # ---- 贴图层
    if a.src_tex and prod["tex"] is not None:
        src_img = np.asarray(Image.open(a.src_tex).convert("RGB"))
        prod_img = np.asarray(prod["tex"].convert("RGB"))
        if src_img.shape != prod_img.shape:
            prod_img = np.asarray(Image.fromarray(prod_img).resize(
                (src_img.shape[1], src_img.shape[0]), Image.BILINEAR))
        tri_uv = P_uv[P_tri].mean(1)
        a_src = sample_bilinear(src_img, tri_uv)
        a_prod = sample_bilinear(prod_img, tri_uv)
        diff = np.abs(a_src - a_prod).mean(1)
        bad = diff > a.tex_tol
        ws = int(np.argmax(diff))
        rep["texture"] = dict(
            src=os.path.abspath(a.src_tex), size=list(src_img.shape[::-1][1:]),
            diff_p50=round(float(np.percentile(diff, 50)), 3),
            diff_p95=round(float(np.percentile(diff, 95)), 3),
            diff_max=round(float(diff.max()), 3),
            tol=a.tex_tol,
            bad_tris=int(bad.sum()),
            bad_ratio=round(float(bad.mean()), 4),
            worst_uv=[round(float(x), 5) for x in tri_uv[ws]],
            worst_region=region_of(P_pos[P_tri[ws]].mean(0)),
            hotspots=[dict(uv=[round(float(x), 5) for x in tri_uv[t]],
                           diff=round(float(diff[t]), 3),
                           at=[round(float(x), 4) for x in P_pos[P_tri[t]].mean(0)],
                           region=region_of(P_pos[P_tri[t]].mean(0)))
                      for t in np.argsort(-diff)[:10]],
        )
        raster_views(P_pos, P_tri, to_vertex(P_pos, P_tri, diff),
                     os.path.join(a.out, "texdiff_heat.png"),
                     "texture diff (0..255 mean), tol=%.1f" % a.tex_tol)

    # ---- 视觉层
    if not a.no_visual:
        vis = render_visual(a, sd_path=src_npz, prod=prod, s=s, R=R, t=t)
        rep["visual"] = vis

    with open(os.path.join(a.out, "diff.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    write_report(rep, a.out)
    print("DIFF> %s" % os.path.join(a.out, "diff.json"))


def write_mesh_npz(src_npz, s, R, t, out_npz):
    d = np.load(src_npz, allow_pickle=True)
    P = (s * (R @ np.asarray(d["pos"], np.float64).T)).T + t
    T = np.asarray(d["tri"], np.int64).reshape(-1, 3)
    np.savez(out_npz, positions=P, triangles=T, uv0=np.asarray(d["uv"], np.float64),
             normals=estimate_normals(P, T))
    return out_npz


def write_mesh_npz_prod(prod, out_npz):
    P = np.asarray(prod["pos"], np.float64)
    T = np.asarray(prod["tri"], np.int64).reshape(-1, 3)
    np.savez(out_npz, positions=P, triangles=T, uv0=np.asarray(prod["uv"], np.float64),
             normals=estimate_normals(P, T))
    return out_npz


def make_prod_fit(prod, out_fit):
    """把产物网格也写成 fit json，好让它和源走同一条渲图路径（同机位才可比）。"""
    P = np.asarray(prod["pos"], np.float64)
    T = np.asarray(prod["tri"], np.int64).reshape(-1, 3)
    nrm = estimate_normals(P, T)
    fit = dict(name="orig_diff_prod", mesh="o_prod", bones=[],
               positions=P.tolist(), uv0=np.asarray(prod["uv"], np.float64).tolist(),
               normals=nrm.tolist(), triangles=[int(i) for i in np.asarray(prod["tri"]).reshape(-1)],
               tri_mat=[0] * len(T), mats=["m_prod"], weights4=[[] for _ in range(len(P))])
    with open(out_fit, "w", encoding="utf-8") as f:
        json.dump(fit, f)
    return out_fit


def make_src_fit(src_npz, s, R, t, out_fit):
    d = np.load(src_npz, allow_pickle=True)
    P = (s * (R @ np.asarray(d["pos"], np.float64).T)).T + t
    T = np.asarray(d["tri"], np.int64).reshape(-1, 3)
    nrm = estimate_normals(P, T)
    fit = dict(name="orig_diff_src", mesh="o_src", bones=[],
               positions=P.tolist(), uv0=np.asarray(d["uv"], np.float64).tolist(),
               normals=nrm.tolist(), triangles=[int(i) for i in np.asarray(d["tri"]).reshape(-1)],
               tri_mat=[0] * len(T), mats=["m_src"], weights4=[[] for _ in range(len(P))])
    with open(out_fit, "w", encoding="utf-8") as f:
        json.dump(fit, f)
    return out_fit


def estimate_normals(P, T):
    n = np.zeros_like(P)
    v0, v1, v2 = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    for i in range(3):
        np.add.at(n, T[:, i], fn)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.maximum(ln, 1e-12)


CAMERAS = {
    "sock": {
        "legs": [0.0, 0.45, 0.95, 0.0, 0.28, 0.0, 30.0],
        "footF": [0.10, 0.13, 0.55, 0.09, 0.05, 0.03, 26.0],
        "ankleL": [-0.42, 0.42, 0.52, -0.085, 0.17, 0.0, 26.0],
        "footFL": [-0.10, 0.13, 0.55, -0.09, 0.05, 0.03, 26.0],
        "legsL": [-0.75, 0.40, 0.30, -0.085, 0.25, 0.0, 30.0],
    },
    "top": {
        "torsoF": [0.0, 1.15, 1.55, 0.0, 1.02, 0.0, 26.0],
        "torso3Q": [0.85, 1.20, 1.30, 0.0, 1.05, 0.0, 26.0],
        "torsoL": [-0.90, 1.10, 0.55, -0.05, 1.05, 0.0, 26.0],
        "hipF": [0.0, 0.90, 1.05, 0.0, 0.86, 0.0, 26.0],
    },
}


def write_cameras(name, out_json):
    cam = CAMERAS.get(name, CAMERAS["sock"])
    d = {k: [list(v[:3]), list(v[3:6]), v[6]] for k, v in cam.items()}
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(d, f)
    return out_json


def render_visual(a, sd_path, prod, s, R, t):
    """同机位渲源与产物（两边都走 --fit + 同一素体 + 同一 --dist/--fov），出像素差与叠加图。"""
    svdir = os.path.join(a.out, "vis")
    os.makedirs(svdir, exist_ok=True)
    # 同一机位：两边都走 tools/tex_render.py 的固定相机表（透视 + z-buffer + UV 采样），
    # 相机由视图名唯一定义，不靠自动 fit，天然可逐像素比。
    npz_src = os.path.join(svdir, "src_mesh.npz")
    npz_prod = os.path.join(svdir, "prod_mesh.npz")
    write_mesh_npz(sd_path, s, R, t, npz_src)
    write_mesh_npz_prod(prod, npz_prod)
    tex = a.prod_tex or os.path.join(svdir, "prod_tex.png")
    if a.prod_tex is None and prod["tex"] is not None:
        prod["tex"].save(tex)
    py = sys.executable
    res = {}
    cam_json = write_cameras(a.name, os.path.join(svdir, "cameras.json"))
    jobs = {
        "src": [py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tex_render.py"),
                "--sock", npz_src, "--atlas", a.src_tex or tex, "--body", a.body,
                "--views", a.views, "--size", str(a.size), "--tag", "src",
                "--cameras", cam_json, "--out", os.path.join(svdir, "src")],
        "prod": [py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tex_render.py"),
                 "--sock", npz_prod, "--atlas", tex, "--body", a.body,
                 "--views", a.views, "--size", str(a.size), "--tag", "prod",
                 "--cameras", cam_json, "--out", os.path.join(svdir, "prod")],
    }
    for k, cmd in jobs.items():
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        res[k] = dict(code=r.returncode, tail=(r.stdout or "").strip().splitlines()[-3:])
        print("VIS> %s rc=%d" % (k, r.returncode))
    out = {}
    for view in [v.strip() for v in a.views.split(",") if v.strip()]:
        def _find(d, view):
            p2 = os.path.join(d, "%s_%s.png" % (os.path.basename(d), view))
            for pat in ("%s_%s.png" % (os.path.basename(d), view), "%s.png" % view):
                p3 = os.path.join(d, pat)
                if os.path.exists(p3):
                    return p3
            return p2 if os.path.exists(p2) else None
        fs = _find(os.path.join(svdir, "src"), view)
        fp = _find(os.path.join(svdir, "prod"), view)
        if not (fs and fp):
            out[view] = dict(error="render 缺失")
            continue
        A = Image.open(fs).convert("RGB")
        B = Image.open(fp).convert("RGB")
        if A.size != B.size:
            B = B.resize(A.size, Image.BILINEAR)
        na, nb = np.asarray(A, np.int16), np.asarray(B, np.int16)
        bg = (na[0, 0] + nb[0, 0]) // 2
        sa = (np.abs(na - bg).sum(2) > 24)
        sb = (np.abs(nb - bg).sum(2) > 24)
        iou = float((sa & sb).sum() / max((sa | sb).sum(), 1))
        d = np.abs(na - nb).mean(2)
        base = A.copy()
        arr = np.asarray(base).copy()
        hot = d > 16
        arr[hot] = [255, 0, 0]
        Image.fromarray(arr).save(os.path.join(a.out, "visual_diff_%s.png" % view))
        A.save(os.path.join(a.out, "visual_diff_src_%s.png" % view))
        B.save(os.path.join(a.out, "visual_diff_prod_%s.png" % view))
        out[view] = dict(iou=round(iou, 4),
                         pix_diff_mean=round(float(d.mean()), 3),
                         hot_ratio=round(float(hot.mean()), 5),
                         hot_px=int(hot.sum()),
                         src_px=int(sa.sum()), prod_px=int(sb.sum()))
    out["_render"] = res
    return out


def fmt(x, nd=3):
    return ("%%.%df" % nd) % x if isinstance(x, float) else str(x)


def write_report(rep, out):
    L = []
    L.append("# 源件 vs 产物 精确差异读数 —— %s\n" % rep["name"])
    L.append("三层口径：几何（UV 对应 + 相似配准）/ 贴图（同 UV 采样像素差）/ 视觉（同机位渲染色差）。")
    L.append("基准 = 源件（blend 网格 + 源贴图）；测量对象 = 交付包回读。\n")
    c = rep["correspondence"]
    L.append("## 0 规模与对应")
    L.append("- 源：%d 顶点 / %d 三角；产物：%d 顶点 / %d 三角" %
             (rep["src"]["verts"], rep["src"]["tris"], rep["prod"]["verts"], rep["prod"]["tris"]))
    L.append("- UV 对应上：产物 %d 顶点对上源点（新增 %d = %.2f%%）；源 %d 顶点未对上"
             % (c["matched_verts"], c["added_verts"], c["added_ratio"] * 100, c["src_unmatched"]))
    f = rep["fit"]
    L.append("- 配准：s=%.6f，内点 %.1f%%，残差 p50 %.3f / p95 %.3f / max %.3f mm\n"
             % (f["scale"], f["inlier_ratio"] * 100, f["residual_mm"]["p50"],
                f["residual_mm"]["p95"], f["residual_mm"]["max"]))
    d = rep["displacement"]
    L.append("## 1 位移场（配准后逐点）")
    L.append("- p50 **%.3f mm** / p95 **%.3f mm** / max **%.3f mm**；>2 mm 占 %.1f%%"
             % (d["p50"], d["p95"], d["max"], d["over_2mm_ratio"] * 100))
    L.append("- 最大处 %s（%s）" % (d["worst_at"], d["worst_region"]))
    if d.get("per_region"):
        L.append("- 分部位（p50 / p95 / max mm）：" + "；".join(
            "%s %d 点 %.3f / %.3f / %.3f" % (k, v["n"], v["p50"], v["p95"], v["max"])
            for k, v in d["per_region"].items()))
    L.append("")
    st = rep["stretch"]
    L.append("## 2 拉伸场（源边长度比，s 已归一）")
    L.append("- 边数 %d；比 p50 %.4f / p95 %.4f / max %.4f / min %.4f"
             % (st["edges"], st["ratio_p50"], st["ratio_p95"], st["ratio_max"], st["ratio_min"]))
    L.append("- >%.2f 记拉伸：**%d 条（%.2f%%）**；<%.2f 记压缩：**%d 条（%.2f%%）**"
             % (rep["inputs"]["stretch_hi"], st["stretched"], st["stretched_ratio"] * 100,
                rep["inputs"]["stretch_lo"], st["compressed"], st["compressed_ratio"] * 100))
    L.append("- 最热 5 条：")
    for h in st["hotspots"][:5]:
        L.append("  - 比 %.3f（源 %.2f mm → 产物 %.2f mm）@ %s %s"
                 % (h["ratio"], h["src_len_mm"], h["prod_len_mm"], h["region"], h["at"]))
    L.append("")
    b = rep["boundary"]
    L.append("## 3 边界：源设计开口 vs 新增分裂")
    L.append("- 源开放边界 %d 条 / %.2f mm；产物开放边界 %d 条 / %.2f mm"
             % (b["src_boundary_edges"], b["src_boundary_length_mm"],
                b["prod_boundary_edges"], b["prod_boundary_length_mm"]))
    L.append("- 对得上源边界的（源设计开口）：%d 条 / %.2f mm"
             % (b["source_design_edges"], b["source_design_length_mm"]))
    L.append("- **新增边界（分裂/缺口）：%d 条 / %.2f mm**" % (b["new_edges"], b["new_length_mm"]))
    for e in b["new_edge_samples"][:5]:
        L.append("  - %.2f mm @ %s %s" % (e["len_mm"], e["region"], e["at"]))
    L.append("")
    if rep.get("components"):
        cp = rep["components"]
        L.append("## 4 配件（逐连通件）")
        L.append("- 连通件 %d 个；min sd < 0 的 **%d 个**；陷入顶点 %d 个；全件最小 sd **%.3f mm**"
                 % (cp["count"], cp["below0"], cp["verts_below0"], cp["min_sd_mm"]))
        for c2 in cp["deepest"][:6]:
            L.append("  - %s %d 顶点 min sd %.3f mm，相对源质心偏移 %s mm%s"
                     % (c2["region"], c2["verts"], c2["min_sd_mm"],
                        "-" if c2["src_centroid_offset_mm"] is None else fmt(c2["src_centroid_offset_mm"]),
                        "（产物新增件）" if c2["added"] else ""))
        L.append("")
    if rep.get("coverage"):
        cv = rep["coverage"]
        L.append("## 5 覆盖（脚底 / 趾端）")
        L.append("- 素体脚底 y=%.4f；判定带 y<%.4f" % (cv["body_sole_y"], cv["band_y_below"]))
        L.append("- 该带内产物面 **%d 个 / %.3f cm²**（只算侧壁）；其中法线朝下（= 补底片）**%d 个 / %.3f cm²**"
                 % (cv["prod_band_faces"], cv["prod_band_area_cm2"],
                    cv["prod_downward_faces"], cv["prod_downward_area_cm2"]))
        L.append("- 产物最低 y=%.4f；源（配准后）最低 y=%.4f；趾端带面数 %d / %.3f cm²\n"
                 % (cv["prod_min_y"], cv["src_min_y_registered"], cv["prod_toe_faces"],
                    cv["prod_toe_area_cm2"]))
    if rep.get("texture"):
        tx = rep["texture"]
        L.append("## 6 贴图层（同 UV 采样，0..255）")
        L.append("- 逐三角差 p50 %.3f / p95 %.3f / max %.3f；> %.1f 的面 **%d 个（%.2f%%）**"
                 % (tx["diff_p50"], tx["diff_p95"], tx["diff_max"], tx["tol"],
                    tx["bad_tris"], tx["bad_ratio"] * 100))
        L.append("- 最大处在 UV %s（%s）" % (tx["worst_uv"], tx["worst_region"]))
        for h in tx["hotspots"][:5]:
            L.append("  - 差 %.2f @ UV %s %s" % (h["diff"], h["uv"], h["region"]))
        L.append("")
    if rep.get("visual"):
        L.append("## 7 视觉层（同机位渲染色差）")
        for k, v in rep["visual"].items():
            if k.startswith("_"):
                continue
            if "error" in v:
                L.append("- %s：%s" % (k, v["error"]))
            else:
                L.append("- %s：剪影 IoU **%.4f**，平均像素差 %.3f，热点（差>16）%d px（%.3f%%）"
                         % (k, v["iou"], v["pix_diff_mean"], v["hot_px"], v["hot_ratio"] * 100))
        L.append("")
    L.append("## 输出")
    for f2 in ("diff.json", "stretch_heat.png", "texdiff_heat.png", "boundary_heat.png",
               "sink_heat.png"):
        p = os.path.join(out, f2)
        L.append("- `%s`%s" % (f2, "" if os.path.exists(p) else "（未生成）"))
    for view in [v.strip() for v in rep["inputs"].get("views", "").split(",") if v.strip()]:
        L.append("- `visual_diff_%s.png` / `visual_diff_src_%s.png` / `visual_diff_prod_%s.png`"
                 % (view, view, view))
    with open(os.path.join(out, "REPORT.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
