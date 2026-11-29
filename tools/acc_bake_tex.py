# -*- coding: utf-8 -*-
"""把配件 UV 覆盖的那块图集烘成独立贴图，并把 UV 重映射到 [0,1]（含边距）。

为什么不直接按 UV 包围盒裁矩形：UV 岛在图集里是斜的，矩形裁剪会把邻居色带进来。
这里逐三角形做重心采样，只取本部件的面，再向外膨胀若干像素防止双线性/ mip 吃到背景。

注意 UV 方向：Unity 的 v 向上，PNG 的行向下。裁剪/采样时必须用 y=(1-v)·H，
否则拿到的是图集另一头的图案（这一步错了会得到"看起来像布"的错贴图，很难一眼看出）。

**为什么还要 --repack**：只把 UV 包围盒缩放填满正方形时，岛的分布会原样保留——
一件配件的岛可能散落在半个图集里（实测腰饰 UV 占了图集 u 0.13~0.63、v 0.16~0.99），
烘到 256² 后每个岛只剩一两个像素，覆盖率只有 4%，其余全是黑底；mip 一生成立刻糊成黑块。
`--repack` 先按 UV 拓扑拆岛，再以**统一比例**把岛密排进正方形，覆盖率和有效分辨率都上去了
（腰饰 4% → 70%+），同时也修掉了"u/v 各缩各的"造成的各向异性拉伸。

用法:
  python tools/acc_bake_tex.py --atlas work/acc/tex/tex_00.png --src work/acc/mask_src.json \
      --out-tex work/acc/mask_tex.png --out-uv work/acc/mask_uv.json \
      [--size 256] [--margin 6] [--repack] [--fill-bg]
"""
import argparse
import json

import numpy as np
from PIL import Image


def bilinear(img, u, v):
    h, w = img.shape[:2]
    x = np.clip(u * (w - 1), 0, w - 1)
    y = np.clip(v * (h - 1), 0, h - 1)
    x0 = np.floor(x).astype(int)
    y0 = np.floor(y).astype(int)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (x - x0)[:, None]
    fy = (y - y0)[:, None]
    return (img[y0, x0] * (1 - fx) * (1 - fy) + img[y0, x1] * fx * (1 - fy) +
            img[y1, x0] * (1 - fx) * fy + img[y1, x1] * fx * fy)


def uv_islands(UV, T):
    """按共享 UV 顶点做并查集，返回每个顶点的岛编号（0..k-1）。"""
    n = len(UV)
    parent = np.arange(n)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for t in T:
        for a, b in ((t[0], t[1]), (t[1], t[2])):
            ra, rb = find(int(a)), find(int(b))
            if ra != rb:
                parent[rb] = ra
    lab = np.array([find(i) for i in range(n)], int)
    _, inv = np.unique(lab, return_inverse=True)
    return inv


def repack(UV, T, atlas_w, atlas_h, size, pad):
    """按岛密排。返回 (uv2, 覆盖率报告)。统一比例缩放，不各向异性拉伸。"""
    isl = uv_islands(UV, T)
    k_isl = isl.max() + 1
    img = np.stack([UV[:, 0] * atlas_w, (1.0 - UV[:, 1]) * atlas_h], 1)
    boxes = []
    for g in range(k_isl):
        m = isl == g
        if not m.any():
            continue
        x0, y0 = img[m].min(0)
        x1, y1 = img[m].max(0)
        boxes.append([g, float(x0), float(y0), float(max(x1 - x0, 1e-6)), float(max(y1 - y0, 1e-6))])

    def shelf(k):
        pos, x, y, rowh = {}, 0.0, 0.0, 0.0
        for g, _x0, _y0, w0, h0 in sorted(boxes, key=lambda b: -b[4] * k):
            w = w0 * k + 2 * pad
            h = h0 * k + 2 * pad
            if w > size:
                return None
            if x + w > size:
                x, y, rowh = 0.0, y + rowh, 0.0
            pos[g] = (x + pad, y + pad)
            x += w
            rowh = max(rowh, h)
        if y + rowh > size:
            return None
        return pos

    lo, hi = 1e-4, max(size / max(atlas_w, 1), size / max(atlas_h, 1)) * 4.0
    best = None
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        p = shelf(mid)
        if p is None:
            hi = mid
        else:
            lo, best = mid, (mid, p)
    if best is None:
        raise SystemExit("repack failed: 连最小比例都排不下（岛太多？）")
    k, pos = best

    uv2 = np.zeros_like(UV)
    for g, x0, y0, _w, _h in boxes:
        m = isl == g
        ox, oy = pos[g]
        nx = ox + (img[m, 0] - x0) * k
        ny = oy + (img[m, 1] - y0) * k
        uv2[m, 0] = np.clip(nx / size, 0.0, 1.0)
        uv2[m, 1] = np.clip(1.0 - ny / size, 0.0, 1.0)
    print("BAKE> repack %d islands  scale %.4f (atlas px -> tex px)" % (len(boxes), k))
    return uv2


def fill_background(out, cov):
    """把没覆盖的像素用最近岛色铺满（防 mip 把 0 平均进边缘）。"""
    try:
        from scipy.ndimage import distance_transform_edt
        _, (iy, ix) = distance_transform_edt(~cov, return_indices=True)
        return out[iy, ix]
    except ImportError:
        # 无 scipy 时的兜底：反复向外扩散，直到铺满。S²×8 邻域，512² 大约几十轮。
        S = cov.shape[0]
        for _ in range(4 * S):
            if cov.all():
                break
            nb = np.zeros_like(out)
            cnt = np.zeros_like(out[:, :, 0])
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                sy = slice(max(0, dy), S + min(0, dy))
                sx = slice(max(0, dx), S + min(0, dx))
                ty = slice(max(0, -dy), S + min(0, -dy))
                tx = slice(max(0, -dx), S + min(0, -dx))
                nb[ty, tx] += out[sy, sx] * cov[sy, sx][..., None]
                cnt[ty, tx] += cov[sy, sx]
            grow = (~cov) & (cnt > 0)
            out[grow] = nb[grow] / cnt[grow][:, None]
            cov = cov | grow
        return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--atlas", required=True)
    ap.add_argument("--src", required=True, help="cloth_src_export JSON（含 uv / tris）")
    ap.add_argument("--out-tex", required=True)
    ap.add_argument("--out-uv", required=True)
    ap.add_argument("--size", type=int, default=256)
    ap.add_argument("--margin", type=int, default=6)
    ap.add_argument("--dilate", type=int, default=10)
    ap.add_argument("--repack", action="store_true",
                    help="按 UV 岛密排进正方形（统一比例），覆盖率和分辨率都高得多")
    ap.add_argument("--repack-pad", type=int, default=2, help="密排时岛间留白（像素）")
    ap.add_argument("--fill-bg", action="store_true",
                    help="把没被覆盖的背景全部用最近的岛色填满（防 mip/双线性把黑底混进边缘）")
    a = ap.parse_args()

    atlas_img = Image.open(a.atlas).convert("RGB")
    atlas = np.asarray(atlas_img, dtype=np.float64) / 255.0
    src = json.load(open(a.src, encoding="utf-8"))
    UV = np.asarray(src["uv"], float)
    T = np.asarray(src["tris"], int)

    S = a.size
    if a.repack:
        uv2 = repack(UV, T, atlas_img.width, atlas_img.height, S, a.repack_pad)
    else:
        lo, hi = UV.min(0), UV.max(0)
        m = a.margin / a.size
        uv2 = (UV - lo) / (hi - lo) * (1 - 2 * m) + m
    UVimg = np.stack([uv2[:, 0] * S, (1.0 - uv2[:, 1]) * S], 1)

    out = np.zeros((S, S, 3))
    cov = np.zeros((S, S), bool)
    for tri in T:
        p = UVimg[tri] - 0.5
        x0 = max(0, int(np.floor(p[:, 0].min())) - 1)
        x1 = min(S - 1, int(np.ceil(p[:, 0].max())) + 1)
        y0 = max(0, int(np.floor(p[:, 1].min())) - 1)
        y1 = min(S - 1, int(np.ceil(p[:, 1].max())) + 1)
        if x1 < x0 or y1 < y0:
            continue
        xs, ys = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
        px = np.stack([xs.ravel() + 0.5, ys.ravel() + 0.5], 1)
        A, B, C = p
        d = (B[1] - C[1]) * (A[0] - C[0]) + (C[0] - B[0]) * (A[1] - C[1])
        if abs(d) < 1e-12:
            continue
        w0 = ((B[1] - C[1]) * (px[:, 0] - C[0]) + (C[0] - B[0]) * (px[:, 1] - C[1])) / d
        w1 = ((C[1] - A[1]) * (px[:, 0] - C[0]) + (A[0] - C[0]) * (px[:, 1] - C[1])) / d
        w2 = 1 - w0 - w1
        ins = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not ins.any():
            continue
        u = w0 * UV[tri[0], 0] + w1 * UV[tri[1], 0] + w2 * UV[tri[2], 0]
        v = w0 * UV[tri[0], 1] + w1 * UV[tri[1], 1] + w2 * UV[tri[2], 1]
        out[ys.ravel()[ins], xs.ravel()[ins]] = bilinear(atlas, u[ins], 1.0 - v[ins])
        cov[ys.ravel()[ins], xs.ravel()[ins]] = True
    print("BAKE> coverage %.2f%% (%d px, %dx%d)" % (100.0 * cov.mean(), cov.sum(), S, S))

    for _ in range(a.dilate):
        nb = np.zeros_like(out)
        cnt = np.zeros((S, S))
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            sy = slice(max(0, dy), S + min(0, dy))
            sx = slice(max(0, dx), S + min(0, dx))
            ty = slice(max(0, -dy), S + min(0, -dy))
            tx = slice(max(0, -dx), S + min(0, -dx))
            nb[ty, tx] += out[sy, sx] * cov[sy, sx][..., None]
            cnt[ty, tx] += cov[sy, sx]
        grow = (~cov) & (cnt > 0)
        out[grow] = nb[grow] / cnt[grow][:, None]
        cov = cov | grow

    if a.fill_bg:
        # 剩下的背景用最近岛的像素整体铺满：mip 生成时不会把 0（黑）平均进来。
        empty = 100.0 * (~cov).mean()
        out = fill_background(out, cov)
        print("BAKE> bg filled from nearest island (%.1f%% was empty)" % empty)

    Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8)).save(a.out_tex)
    json.dump({"uv0": uv2.tolist()}, open(a.out_uv, "w"))
    print("BAKE> %s %dx%d, uv %.3f..%.3f" % (a.out_tex, S, S, uv2.min(), uv2.max()))


if __name__ == "__main__":
    main()
