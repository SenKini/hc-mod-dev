# -*- coding: utf-8 -*-
"""裂缝的**看图口径**（渲染侧）：暗细线计数 / 裂缝掩码 / 截面环数表。

三个子命令各管一件事，都是「先量出来、再判」的工具，不含任何修复动作：

  thin      暗细线 + 背景暗块计数
            亮度比 (2r+1)² 邻域均值低 --drop 以上、且连通块细长（面积/最长边 ≤ --width px）
            → 记一条"细线"；面积 ≥ --min-block 的暗块单独计数（下摆/袖口的黑色尖刺就属这类）。

  mask      裂缝掩码（从**单张图**推，不依赖修复前后）
            flat 模式：背景色、且不是从画面边界连通过来的 → 封闭缝隙/缺口；再并上「细到 2k+1 px
                      就被腐蚀掉」的背景结构（开在轮廓上的豁口）。适合平坦底色渲染图。
            game 模式：暗细线掩码 ∪ 暗块掩码。适合游戏内实拍（背景不是纯色）。

  sections  截面环数表：沿某轴切 N 个平面，把每个平面的交线串成闭环并计数。
            网格层面（与渲染无关），用来判「回焊后截面环数是否对齐设计意图」。

  density   纹素密度 / 退化三角形 / 等周上限三者一起量（网格层面，只看 uv0 + 几何）：
            分带 px²/mm² 与中位数的比值、退化（UV 面积 < --deg-px2）占比、UV 翻转数、
            岛数 / 缝边数 / 图集重叠。--iso 另算**等周上限**：某个切高上的截面环，其
            UV 周长 P 能撑起的最大面积只有 P²/4π；若该高度以下需要的纹素面积超过它，
            则「不开 UV 缝、只放大子区」物理不可达（必须重展）。

  atlas     图集内容门禁（贴图层）：岛掩码覆盖率、**岛内纯黑占比 vs 参照图下限**、
            逐岛密度散布（岛拉伸）、以及 png/参照 的并排目视图。参照图 = 源 artwork 或
            上一版图集；不接 --ref 时下限用 --floor 绝对值。

渲染口径：图一律由 `python -m mw preview`（离线预览器）或桥接实拍产出，**同机位、同尺寸、
同模式**（平坦底色 / 纹理）才可比。注意静置像素判据有抗锯齿/轮廓局限，见
`tools/cloth_seam_zip.py pxgate`。

用法：
  python tools/cloth_crack_view.py thin --png view.png --out thin.json [--mask-png thin.png]
  python tools/cloth_crack_view.py mask --png view.png --out mask.json --mask-png m.png --mode flat
  python tools/cloth_crack_view.py sections --mesh a.npz --mesh2 b.npz --axis y --n 28 --out sec.json
  python tools/cloth_crack_view.py density --mesh mesh.npz --bands foot:0:60,calf:60:250 --out uv.json
  python tools/cloth_crack_view.py atlas --mesh mesh.npz --png atlas.png --ref artwork.png --out at.json
"""
import argparse
import json
import os
import sys
from collections import deque

import numpy as np
from PIL import Image

NB8 = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


# ---------------------------------------------------------------- 基础 -----------------
def load_rgb(p):
    return np.asarray(Image.open(p).convert("RGB"))


def luminance(im):
    a = im.astype(np.float64)
    return 0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]


def box_mean(g, r):
    """(2r+1)² 窗口均值（summed-area table；边界 replicate）。"""
    ii = np.pad(np.cumsum(np.cumsum(np.pad(g, 1, mode="edge"), 0), 1), ((1, 0), (1, 0)))
    H, W = g.shape
    y0 = np.clip(np.arange(H) - r, 0, H)
    y1 = np.clip(np.arange(H) + r + 1, 0, H)
    x0 = np.clip(np.arange(W) - r, 0, W)
    x1 = np.clip(np.arange(W) + r + 1, 0, W)
    s = ii[y1][:, x1] - ii[y0][:, x1] - ii[y1][:, x0] + ii[y0][:, x0]
    area = (y1 - y0)[:, None] * (x1 - x0)[None, :]
    return s / np.maximum(area, 1)


def components(mask):
    """8 连通块：返回 (每块统计, 标签图)。"""
    H, W = mask.shape
    lab = -np.ones(mask.shape, np.int64)
    out = []
    idx = 0
    ys, xs = np.nonzero(mask)
    for y0, x0 in zip(ys, xs):
        if lab[y0, x0] >= 0:
            continue
        stack = [(int(y0), int(x0))]
        lab[y0, x0] = idx
        px = []
        while stack:
            y, x = stack.pop()
            px.append((y, x))
            for dy, dx in NB8:
                yy, xx = y + dy, x + dx
                if 0 <= yy < H and 0 <= xx < W and mask[yy, xx] and lab[yy, xx] < 0:
                    lab[yy, xx] = idx
                    stack.append((yy, xx))
        a = np.array(px)
        h = int(a[:, 0].max() - a[:, 0].min()) + 1
        w = int(a[:, 1].max() - a[:, 1].min()) + 1
        out.append(dict(id=idx, area=len(px), h=h, w=w, longest=max(h, w),
                        minor=round(len(px) / max(h, w), 2),
                        y0=int(a[:, 0].min()), x0=int(a[:, 1].min())))
        idx += 1
    return out, lab


def mask_of_components(comps, lab, keep):
    m = np.zeros(lab.shape, bool)
    for c in comps:
        if c["id"] in keep:
            m[lab == c["id"]] = True
    return m


def dilate(m, k=1):
    out = m.copy()
    for _ in range(k):
        p = np.pad(out, 1, mode="edge")
        out = (p[1:-1, 1:-1] | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]
               | p[:-2, :-2] | p[:-2, 2:] | p[2:, :-2] | p[2:, 2:])
    return out


def erode(m, k=1):
    """腐蚀。padding 用 edge（不是常数）：这样贴到画面边界的背景不会被算成「细结构」。"""
    out = m.copy()
    for _ in range(k):
        p = np.pad(out, 1, mode="edge")
        out = (p[1:-1, 1:-1] & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
               & p[:-2, :-2] & p[:-2, 2:] & p[2:, :-2] & p[2:, 2:])
    return out


# ---------------------------------------------------------------- 三种判据 --------------
def thin_mask(im, drop=30.0, r=8, maxw=3.0, min_area=6):
    """暗细长线（"裂缝"观感）掩码 + 每块统计。"""
    g = luminance(im)
    m = g < box_mean(g, r) - drop
    comps, lab = components(m)
    thin = [c for c in comps if c["minor"] <= maxw and c["area"] >= min_area]
    return mask_of_components(comps, lab, {c["id"] for c in thin}), comps, thin


def dark_blocks(im, amin=20, drop=30.0, r=8):
    """暗块（面积 ≥ amin px 的暗连通块，不论形状）——下摆/袖口的黑色尖刺。"""
    g = luminance(im)
    m = g < box_mean(g, r) - drop
    comps, lab = components(m)
    big = [c for c in comps if c["area"] >= amin]
    return mask_of_components(comps, lab, {c["id"] for c in big}), comps, big


def interior_bg(im, tol=12.0):
    """背景色像素中**不能从画面边界连通到达**的部分（= 轮廓内部的洞/缝）。"""
    H, W, _ = im.shape
    corners = np.array([im[0, 0], im[0, W - 1], im[H - 1, 0], im[H - 1, W - 1]], float)
    bg = corners.mean(0)
    near = np.abs(im.astype(float) - bg[None, None, :]).max(axis=2) <= tol
    outside = np.zeros((H, W), bool)
    q = deque()
    for x in range(W):
        for y in (0, H - 1):
            if near[y, x] and not outside[y, x]:
                outside[y, x] = True
                q.append((y, x))
    for y in range(H):
        for x in (0, W - 1):
            if near[y, x] and not outside[y, x]:
                outside[y, x] = True
                q.append((y, x))
    while q:
        y, x = q.popleft()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < H and 0 <= nx < W and near[ny, nx] and not outside[ny, nx]:
                outside[ny, nx] = True
                q.append((ny, nx))
    garment = ~outside
    return near & garment, garment, bg


def thin_bg(im, tol=12.0, k=2):
    """细到 2k+1 px 就被腐蚀掉的背景结构（轮廓上的豁口/发丝缝）。

    大块外背景在 k 轮腐蚀后仍然存在，因此被自动排除。
    """
    H, W, _ = im.shape
    corners = np.array([im[0, 0], im[0, W - 1], im[H - 1, 0], im[H - 1, W - 1]], float)
    bg = corners.mean(0)
    near = np.abs(im.astype(float) - bg[None, None, :]).max(axis=2) <= tol
    thin = near & ~erode(near, k)
    holes, _g, _b = interior_bg(im, tol)
    return thin | holes


def crack_mask(im, mode="flat", dilate_px=3, tol=12.0):
    """裂缝掩码：flat = 细背景 + 内部洞（背景是纯色时用）；game = 暗细线 + 暗块。"""
    if mode == "flat":
        raw = thin_bg(im, tol=tol)
        _holes, garment, _bg = interior_bg(im, tol)
    else:
        raw, _c1, _t = thin_mask(im)
        raw |= dark_blocks(im)[0]
        garment = np.ones(raw.shape, bool)
    return dilate(raw, dilate_px) & garment, raw, garment


# ---------------------------------------------------------------- 截面环数 ---------------
def load_geom(p):
    z = np.load(p, allow_pickle=True)
    return (np.asarray(z["positions"], np.float64),
            np.asarray(z["triangles"], np.int64).reshape(-1, 3))


def sections(pos, tri, axis, nplanes):
    """沿 axis 切 nplanes 个平面，把交线串成闭环，数每个平面的环数。"""
    a = pos[:, axis]
    lo, hi = float(a.min()), float(a.max())
    out = []
    for k in range(nplanes):
        t = lo + (hi - lo) * (k + 0.5) / nplanes
        segs = []
        for T in tri:
            P = pos[T]
            d = P[:, axis] - t
            if d.max() < 0 or d.min() > 0:
                continue
            pts = []
            for i, j in ((0, 1), (1, 2), (2, 0)):
                if (d[i] <= 0 < d[j]) or (d[j] <= 0 < d[i]):
                    s = d[i] / (d[i] - d[j])
                    pts.append(P[i] + s * (P[j] - P[i]))
            if len(pts) == 2:
                segs.append((pts[0], pts[1]))
        key = lambda p: (round(float(p[0]), 6), round(float(p[1]), 6), round(float(p[2]), 6))  # noqa: E731
        adj = {}
        for p, q in segs:
            kp, kq = key(p), key(q)
            adj.setdefault(kp, []).append(kq)
            adj.setdefault(kq, []).append(kp)
        seen = set()
        nloop = 0
        for p in list(adj.keys()):
            if p in seen:
                continue
            stack = [p]
            seen.add(p)
            while stack:
                cur = stack.pop()
                for nx in adj[cur]:
                    if nx not in seen:
                        seen.add(nx)
                        stack.append(nx)
            nloop += 1
        out.append(dict(k=k, plane_mm=round(t * 1000, 2), segs=len(segs), rings=nloop))
    return out


# ---------------------------------------------------------------- 子命令 ----------------
def cmd_thin(a):
    im = load_rgb(a.png)
    alpha = np.asarray(Image.open(a.png).convert("RGBA"))[:, :, 3]
    tm, comps, thin = thin_mask(im, a.drop, a.radius, a.width, a.min_area)
    if alpha.min() < 250:                       # 有透明通道时只算衣物像素
        tm &= alpha > 128
    bm, _c2, blocks = dark_blocks(im, a.min_block, a.drop, a.radius)
    if alpha.min() < 250:
        bm &= alpha > 128
    rep = dict(png=a.png, params=dict(radius=a.radius, drop=a.drop, width=a.width,
                                      min_area=a.min_area, min_block=a.min_block),
               px_dark=int((luminance(im) < box_mean(luminance(im), a.radius) - a.drop).sum()),
               n_comp_all=len(comps),
               px_thin=int(tm.sum()), n_comp_thin=len(thin),
               len_thin_px=int(sum(c["longest"] for c in thin)),
               thin_largest=sorted([c["area"] for c in thin], reverse=True)[:10],
               px_block=int(bm.sum()), n_comp_block=len(blocks),
               block_largest=sorted([c["area"] for c in blocks], reverse=True)[:10],
               comps=comps[:400])
    if a.out:
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if a.mask_png:
        Image.fromarray(((tm | bm) * 255).astype(np.uint8)).save(a.mask_png)
    print("%-34s 暗像素 %6d | 细线 %6d px (%3d 块, 长 %5d px) | 暗块 %6d px (%3d 块) 最大 %s"
          % (os.path.basename(a.png), rep["px_dark"], rep["px_thin"], rep["n_comp_thin"],
             rep["len_thin_px"], rep["px_block"], rep["n_comp_block"], rep["block_largest"][:5]))
    return 0


def cmd_mask(a):
    im = load_rgb(a.png)
    m, raw, garment = crack_mask(im, a.mode, a.dilate, a.tol)
    rep = dict(png=a.png, mode=a.mode, dilate=a.dilate, tol=a.tol,
               garment_px=int(garment.sum()), raw_px=int(raw.sum()),
               mask_px=int(m.sum()), mask_share=round(float(m.sum() / max(garment.sum(), 1)), 6))
    if a.out:
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if a.mask_png:
        Image.fromarray((m * 255).astype(np.uint8)).save(a.mask_png)
    print("%-34s mode=%-4s 衣物 %7d px | 原始缝 %6d px | 掩码 %6d px (%.4f%%)"
          % (os.path.basename(a.png), a.mode, rep["garment_px"], rep["raw_px"],
             rep["mask_px"], 100 * rep["mask_share"]))
    return 0


def cmd_sections(a):
    P, T = load_geom(a.mesh)
    s1 = sections(P, T, a.axis, a.n)
    rep = dict(mesh=a.mesh, axis="xyz"[a.axis], n=a.n, sections=s1,
               rings=[r["rings"] for r in s1], total_segs=sum(r["segs"] for r in s1))
    print("== %s  %d 个平面（轴 %s）" % (os.path.basename(a.mesh), a.n, "xyz"[a.axis]))
    print("   每面环数：%s" % "+".join(str(r["rings"]) for r in s1))
    if a.mesh2:
        P2, T2 = load_geom(a.mesh2)
        s2 = sections(P2, T2, a.axis, a.n)
        diff = [i for i, (x, y) in enumerate(zip(s1, s2)) if x["rings"] != y["rings"]]
        rep.update(mesh2=a.mesh2, sections2=s2, rings2=[r["rings"] for r in s2],
                   rings_diff_planes=diff, rings_equal=bool(not diff))
        print("== %s" % os.path.basename(a.mesh2))
        print("   每面环数：%s" % "+".join(str(r["rings"]) for r in s2))
        print("   环数一致：%s（不同平面：%s）" % (not diff, diff))
    if a.out:
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("-> %s" % a.out)
    return 0


# ---------------------------------------------------------------- UV 空间 ---------------
def uv_px(uv, size):
    W, H = size
    return np.stack([uv[:, 0] * (W - 1), (1.0 - uv[:, 1]) * (H - 1)], 1)


def uv_area(uv, tri, size):
    D = uv_px(uv, size)[tri]
    return 0.5 * np.abs((D[:, 1, 0] - D[:, 0, 0]) * (D[:, 2, 1] - D[:, 0, 1]) -
                        (D[:, 1, 1] - D[:, 0, 1]) * (D[:, 2, 0] - D[:, 0, 0]))


def uv_signed(uv, tri, size):
    D = uv_px(uv, size)[tri]
    return ((D[:, 1, 0] - D[:, 0, 0]) * (D[:, 2, 1] - D[:, 0, 1]) -
            (D[:, 1, 1] - D[:, 0, 1]) * (D[:, 2, 0] - D[:, 0, 0]))


def tri_area_mm2(pos, tri):
    return 0.5 * np.linalg.norm(np.cross(pos[tri[:, 1]] - pos[tri[:, 0]],
                                         pos[tri[:, 2]] - pos[tri[:, 0]]), axis=1) * 1e6


def uv_islands(uv, tri, tol=0.05):
    n = len(uv)
    par = list(range(n))

    def f(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    e = edges_of(tri)
    for a, b in e[np.abs(uv[e[:, 0]] - uv[e[:, 1]]).max(1) <= tol]:
        ra, rb = f(int(a)), f(int(b))
        if ra != rb:
            par[rb] = ra
    lab = np.array([f(i) for i in range(n)], np.int64)
    _, inv = np.unique(lab, return_inverse=True)
    return inv, inv[tri[:, 0]]


def edges_of(tri):
    return np.unique(np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]),
                             axis=1), axis=0)


def load_uv(p):
    z = np.load(p, allow_pickle=True)
    P = np.asarray(z["positions"], np.float64)
    UV = np.asarray(z["uv0"], np.float64)
    T = np.asarray(z["triangles"], np.int64).reshape(-1, 3)
    return P, UV, T, z


def parse_bands(spec):
    """"foot:0:60,calf:60:250,thigh:250:" （mm；上限省略 = 无穷）"""
    out = []
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        parts = item.split(":")
        nm = parts[0]
        lo = float(parts[1]) / 1000.0
        hi = float(parts[2]) / 1000.0 if len(parts) > 2 and parts[2] != "" else 9.9
        out.append((nm, lo, hi))
    return out


def band_table(P, UV, T, bands, size, deg_px2):
    a = uv_area(UV, T, size)
    A = tri_area_mm2(P, T)
    yc = P[T, 1].mean(1)
    out = {}
    for nm, lo, hi in bands:
        m = (yc >= lo) & (yc < hi)
        if not m.any():
            out[nm] = dict(tris=0)
            continue
        dens = np.divide(a[m], np.maximum(A[m], 1e-12))
        out[nm] = dict(tris=int(m.sum()),
                       uv_px2=round(float(a[m].sum()), 1),
                       mm2=round(float(A[m].sum()), 1),
                       density=round(float(a[m].sum() / max(A[m].sum(), 1e-12)), 4),
                       local_density_p50=round(float(np.median(dens)), 4),
                       degenerate=int((a[m] < deg_px2).sum()),
                       degenerate_share=round(float((a[m] < deg_px2).mean()), 4))
    return out


def ring_uv(pos, uv, tri, axis, t):
    """在 axis=t 平面上取交线，返回若干闭环；每环是 (3D 点, UV 点) 序列。"""
    seg = {}
    for T in tri:
        d = pos[T, axis] - t
        if d.max() < 0 or d.min() > 0:
            continue
        pts = []
        for i, j in ((0, 1), (1, 2), (2, 0)):
            if (d[i] <= 0 < d[j]) or (d[j] <= 0 < d[i]):
                s = d[i] / (d[i] - d[j])
                p = pos[T[i]] + s * (pos[T[j]] - pos[T[i]])
                q = uv[T[i]] + s * (uv[T[j]] - uv[T[i]])
                pts.append((p, q))
        if len(pts) != 2:
            continue
        (p0, q0), (p1, q1) = pts
        k0 = (round(float(p0[0]), 6), round(float(p0[1]), 6), round(float(p0[2]), 6))
        k1 = (round(float(p1[0]), 6), round(float(p1[1]), 6), round(float(p1[2]), 6))
        seg.setdefault(k0, []).append((k1, q1))
        seg.setdefault(k1, []).append((k0, q0))
    seen = set()
    loops = []
    for start in list(seg.keys()):
        if start in seen:
            continue
        loop, cur, prev = [], start, None
        while True:
            seen.add(cur)
            nxt = None
            for k, q in seg.get(cur, []):
                if k == prev or k in seen:
                    continue
                nxt, qq = k, q
                break
            if nxt is None:
                break
            loop.append((np.array(nxt, float), qq))
            prev, cur = cur, nxt
            if cur == start:
                break
        if len(loop) >= 3:
            loops.append(loop)
    return loops


def isoperimetric(P, UV, T, cuts_mm, target_density, size):
    """等周上限：每个切高上的环，其 UV 周长 P 内接面积上限 = P²/4π。

    与“该高度以下需要的纹素面积（3D 面积 × 目标密度）”对比。超过上限 ⇒ 不开 UV 缝不可达。
    """
    a = uv_area(UV, T, size)
    A = tri_area_mm2(P, T)
    yc = P[T, 1].mean(1)
    rows = []
    for cut in cuts_mm:
        loops = ring_uv(P, UV, T, 1, cut / 1000.0)
        if not loops:
            rows.append(dict(cut_mm=cut, loops=0, verdict="no-ring"))
            continue
        per, per3 = [], []
        for lp in loops:
            q = uv_px(np.array([x[1] for x in lp], float), size)
            per.append(float(np.linalg.norm(q - np.roll(q, 1, axis=0), axis=1).sum()))
            p3 = np.array([x[0] for x in lp], float)
            per3.append(float(np.linalg.norm(p3 - np.roll(p3, 1, axis=0), axis=1).sum()))
        k = int(np.argmax(per3))                      # 按 **3D** 选主环（不随 UV 状态飘）
        Pm = per[k]
        below = yc < cut / 1000.0
        need = float(A[below].sum() * target_density)  # px²
        cap = Pm * Pm / (4.0 * np.pi)                  # px²
        rows.append(dict(cut_mm=cut, loops=len(loops), perimeter_px=round(Pm, 2),
                         perimeter3_mm=round(per3[k] * 1000, 2),
                         loop_perimeters_px=[round(x, 2) for x in sorted(per, reverse=True)],
                         area_below_mm2=round(float(A[below].sum()), 1),
                         needed_px2=round(need, 1), inscribed_max_px2=round(cap, 1),
                         ratio=round(need / max(cap, 1e-9), 3),
                         verdict="unsatisfiable" if need > cap else "ok",
                         density_below=round(float(a[below].sum() / max(A[below].sum(), 1e-12)), 4)))
    return rows


def island_mask(UV, T, size):
    W, H = size
    mask = np.zeros((H, W), bool)
    P = uv_px(UV, size)[T]
    for q in P:
        x0, x1 = int(np.floor(q[:, 0].min())), int(np.ceil(q[:, 0].max()))
        y0, y1 = int(np.floor(q[:, 1].min())), int(np.ceil(q[:, 1].max()))
        x0, x1 = max(x0, 0), min(x1, W - 1)
        y0, y1 = max(y0, 0), min(y1, H - 1)
        if x1 < x0 or y1 < y0:
            continue
        X, Y = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        d = [(q[j, 0] - q[i, 0]) * (Y - q[i, 1]) - (q[j, 1] - q[i, 1]) * (X - q[i, 0])
             for i, j in ((0, 1), (1, 2), (2, 0))]
        ins = ((d[0] >= 0) & (d[1] >= 0) & (d[2] >= 0)) | ((d[0] <= 0) & (d[1] <= 0) & (d[2] <= 0))
        mask[y0:y1 + 1, x0:x1 + 1] |= ins
    return mask


def overlap_px(UV, T, size):
    W, H = size
    cnt = np.zeros((H, W), np.uint8)
    P = uv_px(UV, size)[T]
    for q in P:
        x0, x1 = int(np.floor(q[:, 0].min())), int(np.ceil(q[:, 0].max()))
        y0, y1 = int(np.floor(q[:, 1].min())), int(np.ceil(q[:, 1].max()))
        x0, x1 = max(x0, 0), min(x1, W - 1)
        y0, y1 = max(y0, 0), min(y1, H - 1)
        if x1 < x0 or y1 < y0:
            continue
        X, Y = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        d = [(q[j, 0] - q[i, 0]) * (Y - q[i, 1]) - (q[j, 1] - q[i, 1]) * (X - q[i, 0])
             for i, j in ((0, 1), (1, 2), (2, 0))]
        ins = ((d[0] >= 0) & (d[1] >= 0) & (d[2] >= 0)) | ((d[0] <= 0) & (d[1] <= 0) & (d[2] <= 0))
        cnt[y0:y1 + 1, x0:x1 + 1] += ins
    return int((cnt >= 2).sum()), int((cnt >= 1).sum())


def _fit_h(im, h):
    w = max(1, int(round(im.shape[1] * h / im.shape[0])))
    return np.asarray(Image.fromarray(im).resize((w, h), Image.BILINEAR))


def montage(imgs, labels=None, h=420, gap=8):
    """横排拼图（左→右），统一高度，白缝分隔。"""
    rs = [_fit_h(im, h) for im in imgs]
    W = sum(r.shape[1] for r in rs) + gap * (len(rs) - 1)
    out = np.full((h, W, 3), 255, np.uint8)
    x = 0
    for r in rs:
        out[:, x:x + r.shape[1]] = r[:, :, :3]
        x += r.shape[1] + gap
    return out


# ---------------------------------------------------------------- 新子命令 --------------
def cmd_density(a):
    P, UV, T, _z = load_uv(a.mesh)
    size = tuple(int(x) for x in a.size.lower().split("x"))   # W x H
    bands = parse_bands(a.bands)
    tab = band_table(P, UV, T, bands, size, a.deg_px2)
    if a.accessory:
        _lab, tlab = uv_islands(UV, T, a.island_tol)
        cnt = np.bincount(tlab)
        big = set(int(x) for x in np.argsort(-cnt)[:2])
        m = ~np.isin(tlab, list(big))
        av, AA = uv_area(UV, T, size), tri_area_mm2(P, T)
        if m.any():
            tab["accessory"] = dict(tris=int(m.sum()), uv_px2=round(float(av[m].sum()), 1),
                                    mm2=round(float(AA[m].sum()), 1),
                                    density=round(float(av[m].sum() / max(AA[m].sum(), 1e-12)), 4),
                                    local_density_p50=round(float(np.median(
                                        av[m] / np.maximum(AA[m], 1e-12))), 4),
                                    degenerate=int((av[m] < a.deg_px2).sum()),
                                    degenerate_share=round(float((av[m] < a.deg_px2).mean()), 4))
    dens = [v["density"] for v in tab.values() if v.get("tris")]
    med = float(np.median(dens)) if dens else 0.0
    ratios = {k: round(v["density"] / med, 3) for k, v in tab.items() if v.get("tris")}
    deg_share = float((uv_area(UV, T, size) < a.deg_px2).mean())
    lab, tlab = uv_islands(UV, T, a.island_tol)
    e = edges_of(T)
    jump = int((np.abs(UV[e[:, 0]] - UV[e[:, 1]]).max(1) > a.island_tol).sum())
    rep = dict(mesh=a.mesh, size=list(size), bands=tab, deg_px2=a.deg_px2,
               band_median_density=round(med, 4), band_ratio_to_median=ratios,
               band_gate=bool(all(1.0 / a.median_tol <= v <= a.median_tol for v in ratios.values())),
               degenerate=int((uv_area(UV, T, size) < a.deg_px2).sum()),
               degenerate_share=round(deg_share, 5),
               degenerate_gate=bool(deg_share < a.max_deg_share),
               flipped=int((uv_signed(UV, T, size) < 0).sum()), islands=int(lab.max() + 1),
               seam_edges=jump, uv_min=[round(float(UV[:, 0].min()), 6), round(float(UV[:, 1].min()), 6)],
               uv_max=[round(float(UV[:, 0].max()), 6), round(float(UV[:, 1].max()), 6)])
    if a.base:
        P0, UV0, T0, _z0 = load_uv(a.base)
        a0, a1 = uv_area(UV0, T0, size), uv_area(UV, T, size)
        e0 = np.abs(UV0[e[:, 0]] - UV0[e[:, 1]]).max(1)
        e1 = np.abs(UV[e[:, 0]] - UV[e[:, 1]]).max(1)
        newj = (e1 > a.island_tol) & (e0 <= a.island_tol)
        moved = np.abs(UV - UV0).max(1) > 0 if len(UV) == len(UV0) else np.zeros(len(UV), bool)
        rep.update(base=a.base, moved_verts=int(moved.sum()),
                   byte_identical_share=round(float((~moved).mean()), 4),
                   degenerate_before=int((a0 < a.deg_px2).sum()),
                   new_jump_edges=int(newj.sum()),
                   new_jump_ratio_p50=round(float(np.median(e1[newj] / np.maximum(e0[newj], 1e-6))), 3)
                   if newj.any() else 0.0,
                   band_before=band_table(P0, UV0, T0, bands, size, a.deg_px2))
    if not a.no_overlap:
        ov, cov = overlap_px(UV, T, size)
        rep.update(overlap_px=ov, covered_px=cov,
                   covered_share=round(float(cov) / (size[0] * size[1]), 5))
    if a.iso:
        cuts = [float(x) for x in a.iso_cuts.split(",")] if a.iso_cuts else \
               sorted({round(v[1] * 1000, 1) for v in bands if 0 < v[1] * 1000} |
                      {round(v[2] * 1000, 1) for v in bands if 0 < v[2] * 1000 < 9000})
        rep["isoperimetric"] = isoperimetric(P, UV, T, cuts, a.target_density or med, size)

    print("== %s  %d v / %d tri  %dx%d  岛 %d  缝边 %d"
          % (os.path.basename(a.mesh), len(UV), len(T), size[0], size[1], rep["islands"], jump))
    for k, v in tab.items():
        if not v.get("tris"):
            continue
        print("   %-9s tri %5d | 密度 %7.3f px²/mm² (比中位 %5.2f) | 退化 %4d (%.2f%%) | 局部中位 %.3f"
              % (k, v["tris"], v["density"], ratios[k], v["degenerate"],
                 100 * v["degenerate_share"], v["local_density_p50"]))
    print("   中位密度 %.3f | 密度门禁 %s" % (med, "PASS" if rep["band_gate"] else "FAIL"))
    print("   退化 %d (%.2f%%, 门禁 <%.2f%%) %s | UV 翻转 %d | uv 区间 [%.4f,%.4f]-[%.4f,%.4f]"
          % (rep["degenerate"], 100 * deg_share, 100 * a.max_deg_share,
             "PASS" if rep["degenerate_gate"] else "FAIL", rep["flipped"], *rep["uv_min"], *rep["uv_max"]))
    if "degenerate_before" in rep:
        print("   vs 基线：退化 %d -> %d | 移动顶点 %d (%.2f%% 逐字节不动) | 新增缝边 %d (比值中位 %.2f)"
              % (rep["degenerate_before"], rep["degenerate"], rep["moved_verts"],
                 100 * rep["byte_identical_share"], rep["new_jump_edges"], rep["new_jump_ratio_p50"]))
    if "overlap_px" in rep:
        print("   图集：覆盖 %d px (%.2f%%) | 重叠 %d px"
              % (rep["covered_px"], 100 * rep["covered_share"], rep["overlap_px"]))
    for r in rep.get("isoperimetric", []):
        if r.get("verdict") == "no-ring":
            print("   等周 @ %.1f mm：无环" % r["cut_mm"])
            continue
        print("   等周 @ %6.1f mm：环 %d 个 周长 %7.2f px | 需 %9.1f px² > 上限 %8.1f px² ? %s (×%.2f)"
              % (r["cut_mm"], r["loops"], r["perimeter_px"], r["needed_px2"],
                 r["inscribed_max_px2"], r["verdict"], r["ratio"]))
    if a.out:
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("-> %s" % a.out)
    return 0


def cmd_atlas(a):
    P, UV, T, _z = load_uv(a.mesh)
    img = np.asarray(Image.open(a.png).convert("RGB"))
    H, W = img.shape[:2]
    size = (W, H)
    mask = island_mask(UV, T, size)
    nb = (img.max(2) < a.black_max) & mask
    share = float(nb.sum()) / max(int(mask.sum()), 1)
    lab, tlab = uv_islands(UV, T, a.island_tol)
    a_uv = uv_area(UV, T, size)
    A3 = tri_area_mm2(P, T)
    isl = []
    for c in range(int(lab.max() + 1)):
        m = tlab == c
        if m.sum() == 0:
            continue
        isl.append(dict(island=int(c), tris=int(m.sum()),
                        uv_px2=round(float(a_uv[m].sum()), 1),
                        mm2=round(float(A3[m].sum()), 1),
                        density=round(float(a_uv[m].sum() / max(A3[m].sum(), 1e-12)), 4)))
    isl.sort(key=lambda r: -r["uv_px2"])
    # 拉伸只看“有面积”的岛：UV 面积 < 1 px² 或 3D 面积 = 0 的岛密度无意义
    ds = [r["density"] for r in isl if r["mm2"] > 1.0 and r["uv_px2"] >= 1.0]
    rep = dict(mesh=a.mesh, png=a.png, size=[W, H], black_max=a.black_max,
               island_px=int(mask.sum()), island_share=round(float(mask.sum()) / (W * H), 5),
               in_island_near_black_px=int(nb.sum()), in_island_near_black_share=round(share, 6),
               islands=len(isl), island_table=isl[:40],
               island_density_p50=round(float(np.median(ds)), 4) if ds else None,
               island_density_min=round(float(np.min(ds)), 4) if ds else None,
               island_density_max=round(float(np.max(ds)), 4) if ds else None,
               # 拉伸比用 p95/p05（极值会被一两个碎片岛拉飞）
               island_density_p05=round(float(np.percentile(ds, 5)), 4) if ds else None,
               island_density_p95=round(float(np.percentile(ds, 95)), 4) if ds else None,
               island_stretch_ratio=round(float(np.percentile(ds, 95) / max(np.percentile(ds, 5), 1e-9)), 2)
               if ds else None,
               islands_measured=len(ds))
    floor = a.floor
    if a.ref:
        r = np.asarray(Image.open(a.ref).convert("RGB"))
        if a.ref_mesh:
            _P, ruv, rt, _rz = load_uv(a.ref_mesh)
            rmask = island_mask(ruv, rt, (r.shape[1], r.shape[0]))
            rshare = float(((r.max(2) < a.black_max) & rmask).sum()) / max(int(rmask.sum()), 1)
            rep["ref_region"] = "islands"
        else:
            rshare = float((r.max(2) < a.black_max).mean())
            rep["ref_region"] = "whole-image"
        rep.update(ref_png=a.ref, ref_size=[r.shape[1], r.shape[0]],
                   ref_near_black_share=round(rshare, 6))
        if r.shape[:2] == img.shape[:2]:
            d = np.abs(r.astype(np.int16) - img.astype(np.int16))
            ident = float((d.max(2) == 0).mean())
            rep.update(ref_identity_share=round(ident, 6),
                       ref_mean_abs_diff=round(float(d.mean()), 4),
                       ref_identical=bool(ident == 1.0))
        floor = rshare if floor is None else floor
        rep["floor_source"] = "ref" if a.floor is None else "cli"
    else:
        rep["floor_source"] = "cli"
    if floor is not None:
        rep.update(floor=round(float(floor), 6), gate_pass=bool(share <= floor))
    if rep.get("ref_identical"):
        # 与参照图逐字逐字节相同 ⇒ “黑洞”就是作者画的黑，贴图本身无罪
        rep.update(gate_pass=True, gate_reason="identical-to-ref")

    print("== %s  %dx%d  岛 %d  岛掩码 %d px (%.2f%%)"
          % (os.path.basename(a.png), W, H, rep["islands"], mask.sum(), 100 * rep["island_share"]))
    print("   岛内纯黑 %d px = %.4f%% | 下限 %s -> %s%s"
          % (nb.sum(), 100 * share,
             ("%.4f%% (%s/%s)" % (100 * floor, rep.get("floor_source"),
                                  rep.get("ref_region", "-"))) if floor is not None else "未给",
             ("PASS" if rep.get("gate_pass") else "FAIL") if (floor is not None or rep.get("gate_pass")) else "-",
             "  [与参照图逐像素相同 %s]" % ("100.0000%" if rep.get("ref_identical") else
                                          ("%.4f%%" % (100 * rep["ref_identity_share"])
                                           if "ref_identity_share" in rep else "尺寸不同"))
                    if a.ref and "ref_identity_share" in rep else ""))
    print("   逐岛密度 p50 %.3f / p05-p95 %.3f-%.3f（%d 岛）| 拉伸比 p95/p05 %.2f | 大岛：%s"
          % (rep["island_density_p50"] or 0, rep["island_density_p05"] or 0,
             rep["island_density_p95"] or 0, rep.get("islands_measured", 0),
             rep["island_stretch_ratio"] or 0,
             " ".join("%d:%.2f" % (r["island"], r["density"]) for r in isl[:4])))
    if a.mask_png:
        Image.fromarray((mask * 255).astype(np.uint8)).save(a.mask_png)
    if a.montage:
        imgs = [img]
        if a.ref:
            imgs.append(np.asarray(Image.open(a.ref).convert("RGB")))
        Image.fromarray(montage(imgs, h=a.montage_height)).save(a.montage)
        print("   并排目视图 -> %s" % a.montage)
    if a.out:
        json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("-> %s" % a.out)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="裂缝的看图口径：暗细线/暗块计数、裂缝掩码、截面环数表（渲染口径 mw preview render）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
               "  python tools/cloth_crack_view.py thin --png view.png --out thin.json\n"
               "  python tools/cloth_crack_view.py mask --png view.png --out m.json --mask-png m.png\n"
               "  python tools/cloth_crack_view.py sections --mesh a.npz --mesh2 b.npz --axis 1\n"
               "  python tools/cloth_crack_view.py density --mesh a.npz --bands 'foot:0:60,calf:60:250'\n"
               "  python tools/cloth_crack_view.py atlas --mesh a.npz --png atlas.png --ref artwork.png\n")
    sub = ap.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("thin", help="暗细线 + 背景暗块计数")
    t.add_argument("--png", required=True)
    t.add_argument("--out")
    t.add_argument("--mask-png")
    t.add_argument("--radius", type=int, default=8, help="局部均值窗口半径（px，默认 8）")
    t.add_argument("--drop", type=float, default=30.0, help="比局部均值低多少算暗（默认 30）")
    t.add_argument("--width", type=float, default=3.0, help="细长判据：面积/最长边 ≤ 此值（默认 3）")
    t.add_argument("--min-area", dest="min_area", type=int, default=6,
                   help="细线最小面积（px，默认 6）")
    t.add_argument("--min-block", dest="min_block", type=int, default=20,
                   help="暗块最小面积（px，默认 20）")
    t.set_defaults(func=cmd_thin)

    m = sub.add_parser("mask", help="裂缝掩码（单张图）")
    m.add_argument("--png", required=True)
    m.add_argument("--out")
    m.add_argument("--mask-png")
    m.add_argument("--mode", default="flat", choices=["flat", "game"])
    m.add_argument("--dilate", type=int, default=3, help="掩码膨胀轮数（默认 3）")
    m.add_argument("--tol", type=float, default=12.0, help="背景色容差（默认 12）")
    m.set_defaults(func=cmd_mask)

    s = sub.add_parser("sections", help="截面环数表")
    s.add_argument("--mesh", required=True)
    s.add_argument("--mesh2")
    s.add_argument("--axis", type=int, default=1, choices=[0, 1, 2], help="0=x 1=y 2=z")
    s.add_argument("--n", type=int, default=28)
    s.add_argument("--out")
    s.set_defaults(func=cmd_sections)

    d = sub.add_parser("density", help="纹素密度 / 退化三角形 / 等周上限（网格层面）")
    d.add_argument("--mesh", required=True)
    d.add_argument("--base", default=None, help="对比基线网格（报告前后、新增缝边）")
    d.add_argument("--size", default="2048x1024", help="图集尺寸 WxH（默认 2048x1024）")
    d.add_argument("--bands", default="foot:0:60,calf:60:250,thigh:250:",
                   help="高度分带 nm:lo_mm:hi_mm，逗号分隔（默认足/小腿/大腿）")
    d.add_argument("--deg-px2", dest="deg_px2", type=float, default=1.5,
                   help="退化判据：UV 面积小于此值（px²，默认 1.5）")
    d.add_argument("--max-deg-share", dest="max_deg_share", type=float, default=0.005,
                   help="退化三角形占比门禁（默认 0.5%%）")
    d.add_argument("--median-tol", dest="median_tol", type=float, default=2.0,
                   help="分带密度相对中位数的允许倍数（默认 2.0，即 [1/2, 2]）")
    d.add_argument("--island-tol", dest="island_tol", type=float, default=0.05,
                   help="UV 岛/缝的跳变阈值（默认 0.05）")
    d.add_argument("--iso", action="store_true", help="同时算等周上限")
    d.add_argument("--iso-cuts", dest="iso_cuts", default="",
                   help="等周检查的切高 mm，逗号分隔（默认取分带边界）")
    d.add_argument("--target-density", dest="target_density", type=float, default=0.0,
                   help="等周检查的目标密度 px²/mm²（默认用分带中位数）")
    d.add_argument("--no-overlap", dest="no_overlap", action="store_true",
                   help="不算图集重叠（快）")
    d.add_argument("--out")
    d.add_argument("--no-accessory", dest="accessory", action="store_false",
                   help="不把“非最大两个岛”的三角形归为附件带（默认归，否则小岛密度会把中位数带偏）")
    d.set_defaults(func=cmd_density, accessory=True)

    al = sub.add_parser("atlas", help="图集内容门禁（岛内纯黑 vs 参照下限 + 岛拉伸 + 并排目视）")
    al.add_argument("--mesh", required=True)
    al.add_argument("--png", required=True)
    al.add_argument("--ref", default=None, help="参照图（源 artwork / 上一版图集）")
    al.add_argument("--ref-mesh", dest="ref_mesh", default=None,
                    help="参照图的 UV 网格：给了就把下限算在参照图自己的岛内（更严）；不给则算整图")
    al.add_argument("--floor", type=float, default=None,
                    help="纯黑占比上限（不结且无 --ref 时不判）；给了 --ref 时默认用它的整图纯黑占比")
    al.add_argument("--black-max", dest="black_max", type=int, default=8,
                    help="纯黑判据：max(r,g,b) 小于此值（默认 8）")
    al.add_argument("--island-tol", dest="island_tol", type=float, default=0.05)
    al.add_argument("--mask-png", dest="mask_png", default=None)
    al.add_argument("--montage", default=None, help="输出 png|ref 并排目视图")
    al.add_argument("--montage-height", dest="montage_height", type=int, default=420)
    al.add_argument("--out")
    al.set_defaults(func=cmd_atlas)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
