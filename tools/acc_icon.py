# -*- coding: utf-8 -*-
"""饰品缩略图：把打包后的网格按 UV 采样包内贴图，渲染一张 128² 的正方形图标。

为什么不用整件包围盒直接出图：饰品的包围盒常常是"横着的"（面具、发带），
直接套正方形画布会一边贴边一边留白。这里先按像素包围盒居中裁切、留 pad，
再缩到 128——不管件多扁，图标都是居中的。

用法:
  python tools/acc_icon.py --mesh work/acc/m.npz --atlas tex.png --out assets/icon/x.png
      [--yaw 40] [--pitch -6] [--size 128] [--pad 0.08] [--subdiv 2] [--sheet out.png]

--sheet 会把几个候选视角拼成一行先给你挑（yaw/pitch 用 ; 分隔）。
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm  # noqa: E402
from glove_refine import subdivide  # noqa: E402


def render(V, T, UV, tex, yaw, pitch, S=512, dist_mul=3.0):
    th, tw = tex.shape[:2]
    u = UV[T].mean(axis=1)
    px = np.clip((u[:, 0] % 1.0) * (tw - 1), 0, tw - 1).astype(int)
    py = np.clip((1.0 - u[:, 1] % 1.0) * (th - 1), 0, th - 1).astype(int)
    col = tex[py, px] * 0.92 + 0.08 * np.array([0.5, 0.5, 0.52])
    c = (V.max(0) + V.min(0)) / 2
    size = float((V.max(0) - V.min(0)).max())
    view, eye = hm.orbit_view(yaw, pitch, c, size * dist_mul)
    r = hm.rasterize(V, T, view, eye, 30.0, S, S, face_color=col, cull=True)
    return r, c, size


def crop128(rgb, depth, size, pad, alpha=False):
    m = depth < 1e8
    if not m.any():
        return Image.new("RGBA" if alpha else "RGB", (size, size),
                         (255, 255, 255, 0) if alpha else (255, 255, 255))
    ys, xs = np.nonzero(m)
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    p = int(pad * max(x1 - x0, y1 - y0))
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    half = max(x1 - x0, y1 - y0) // 2 + p + 1
    if alpha:
        # 原版缩略图是 DXT5（带 alpha）的白底透明图，列表里不该出现白方块。
        # 透明像素的 RGB 先填成前景均色再缩：否则 LANCZOS 会把黑边混进轮廓。
        mean = rgb[m].mean(0).astype(np.uint8)
        canvas = np.zeros((rgb.shape[0], rgb.shape[1], 4), np.uint8)
        canvas[:, :, :3] = mean
        canvas[m, :3] = rgb[m]
        canvas[m, 3] = 255
    else:
        canvas = np.full(rgb.shape, 255, np.uint8)
        canvas[m] = rgb[m]
    im = Image.fromarray(canvas)
    box = (max(0, cx - half), max(0, cy - half), min(im.width, cx + half), min(im.height, cy + half))
    return im.crop(box).resize((size, size), Image.LANCZOS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--atlas", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--yaw", type=float, default=40.0)
    ap.add_argument("--pitch", type=float, default=-6.0)
    ap.add_argument("--size", type=int, default=128)
    ap.add_argument("--pad", type=float, default=0.08)
    ap.add_argument("--subdiv", type=int, default=2)
    ap.add_argument("--dist", type=float, default=3.0)
    ap.add_argument("--flat-bg", action="store_true",
                    help="白底输出（默认透明底：原版缩略图是带 alpha 的，白底在列表里是个白方块）")
    ap.add_argument("--sheet", default="", help="候选视角拼图，格式 'yaw,pitch;yaw,pitch;...'")
    ap.add_argument("--node-rot", default="",
                    help="网格节点相对挂点的旋转（如 y180）。图标渲染默认 cull=True，"
                         "不补这个旋转会把后裙这类件从'背面'看，大片面料被剔除后中间就空了")
    a = ap.parse_args()

    d = np.load(a.mesh, allow_pickle=True)
    V = d["positions"].astype(float)
    T = d["triangles"].reshape(-1, 3).astype(int)
    UV = d["uv0"].astype(float)
    if a.node_rot:
        ax, deg = a.node_rot[0].lower(), float(a.node_rot[1:])
        th = np.deg2rad(deg)
        c, s = np.cos(th), np.sin(th)
        Rm = {"x": np.array([[1, 0, 0], [0, c, -s], [0, s, c]]),
              "y": np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]),
              "z": np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])}[ax]
        V = V @ Rm.T
    for _ in range(a.subdiv):
        V, T, UV = subdivide(V, T, UV)
    tex = np.asarray(Image.open(a.atlas).convert("RGB"), dtype=np.float32) / 255.0

    if a.sheet:
        cands = []
        for seg in a.sheet.split(";"):
            if not seg.strip():
                continue
            y, p = [float(x) for x in seg.split(",")]
            cands.append((y, p))
        tiles = []
        for y, p in cands:
            r, _, _ = render(V, T, UV, tex, y, p, dist_mul=a.dist)
            tiles.append(np.asarray(crop128(r["rgb"], r["depth"], a.size, a.pad, alpha=not a.flat_bg).convert("RGBA"))[:, :, :3])
        out = Image.new("RGB", (a.size * len(tiles) + 6 * (len(tiles) - 1), a.size), (255, 255, 255))
        for i, t in enumerate(tiles):
            out.paste(Image.fromarray(t), (i * (a.size + 6), 0))
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        out.save(a.out)
        print("ICON> sheet %s  %s" % (a.out, cands))
        return

    r, _, _ = render(V, T, UV, tex, a.yaw, a.pitch, dist_mul=a.dist)
    im = crop128(r["rgb"], r["depth"], a.size, a.pad, alpha=not a.flat_bg)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    im.save(a.out)
    print("ICON> %s %dx%d (yaw %.0f pitch %.0f)" % (a.out, a.size, a.size, a.yaw, a.pitch))


if __name__ == "__main__":
    main()
