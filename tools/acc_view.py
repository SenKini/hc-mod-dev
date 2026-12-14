# -*- coding: utf-8 -*-
"""从打包后的 bundle 读回饰品网格、用包内贴图按 UV 采样渲染五视图。

这是"离线能看到的最接近游戏内"的一张：网格来自 bundle 本身（geom_dump），颜色来自写进
bundle 的那张 PNG，按网格自己的 UV 采样——UV 或贴图任一处错位，这里就会显示成错的图案。

用法:
  python tools/acc_view.py --mesh mask.npz --atlas mask_tex.png --face work/acc/face_game.npz \
      --out work/acc/render [--node-scale 1.1] [--node-offset 0,-0.005,-0.025]
      [--anchor 0,0.1281,0.106] [--tag acc]
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm  # noqa: E402
from glove_refine import subdivide  # noqa: E402

VIEWS = [("front", 0, 6), ("left", 90, 6), ("q34", 38, 12), ("back", 180, 6), ("top", 0, 62)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mesh", required=True, help="geom_dump 的 npz（positions/triangles/uv0）")
    ap.add_argument("--atlas", required=True, help="写进 bundle 的贴图 PNG")
    ap.add_argument("--face", required=True, help="游戏面部网格 npz（geom_dump cf_O_face）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--node-scale", type=float, default=1.0)
    ap.add_argument("--node-offset", default="0,0,0")
    ap.add_argument("--anchor", default="0,0,0")
    ap.add_argument("--tag", default="acc")
    ap.add_argument("--node-rot", default="", help="网格节点相对挂点的旋转 x90/y180/z90")
    ap.add_argument("--center", default="0.02,0.10,0", help="相机看向的点（身体件要改，例如 0,0.75,-0.25）")
    ap.add_argument("--dist", type=float, default=0.62, help="相机距离（身体件要放大）")
    ap.add_argument("--subdiv", type=int, default=2, help="预览用细分轮数（贴图细节）")
    ap.add_argument("--double", action="store_true", help="双面渲染（布片单面网格从背面看会被剔除）")
    ap.add_argument("--extra", default="",
                    help="额外的参照网格（逗号分隔的 npz，可带 :RRGGBB 颜色），画在配件之下，"
                         "用来检查配件与头发/其它件的互穿，例如 work/acc/hair_f.npz:4a2b33")
    a = ap.parse_args()

    off = np.array([float(x) for x in a.node_offset.split(",")])
    anchor = np.array([float(x) for x in a.anchor.split(",")])
    Rm = np.eye(3)
    if a.node_rot:
        ax, deg = a.node_rot[0].lower(), float(a.node_rot[1:])
        th = np.deg2rad(deg)
        c, s = np.cos(th), np.sin(th)
        Rm = {"x": np.array([[1, 0, 0], [0, c, -s], [0, s, c]]),
              "y": np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]),
              "z": np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])}[ax]
    d = np.load(a.mesh, allow_pickle=True)
    V = d["positions"].astype(float)
    T = d["triangles"].reshape(-1, 3).astype(int)
    UV = d["uv0"].astype(float)
    for _ in range(a.subdiv):
        V, T, UV = subdivide(V, T, UV)
    Vh = (V * a.node_scale) @ Rm.T + off + anchor  # 网格节点 -> 挂点局部 -> 世界

    tex = np.asarray(Image.open(a.atlas).convert("RGB"), dtype=np.float32) / 255.0
    th, tw = tex.shape[:2]
    u = UV[T].mean(axis=1)                        # Unity 的 v 向上，PNG 行向下
    px = np.clip((u[:, 0] % 1.0) * (tw - 1), 0, tw - 1).astype(int)
    py = np.clip((1.0 - u[:, 1] % 1.0) * (th - 1), 0, th - 1).astype(int)
    col = tex[py, px] * 0.88 + 0.12 * np.array([0.55, 0.55, 0.58])

    f = np.load(a.face, allow_pickle=True)
    FV = f["positions"].astype(float)
    FT = f["triangles"].reshape(-1, 3)
    extras = []
    for spec in [s for s in a.extra.split(",") if s.strip()]:
        path, _, hexc = spec.partition(":")
        e = np.load(path, allow_pickle=True)
        EV = e["positions"].astype(float)
        ET = e["triangles"].reshape(-1, 3)
        rgb = np.array([int(hexc[i:i + 2], 16) for i in (0, 2, 4)], np.float32) / 255.0 \
            if hexc else np.array([0.30, 0.22, 0.26], np.float32)
        extras.append((EV, ET, np.tile(rgb, (len(ET), 1))))
    os.makedirs(a.out, exist_ok=True)
    center = np.array([float(x) for x in a.center.split(",")])
    tiles = []
    for name, yaw, pitch in VIEWS:
        view, eye = hm.orbit_view(yaw, pitch, center, a.dist)
        W = H = 460
        bi = hm.rasterize(FV, FT, view, eye, 30.0, W, H,
                          face_color=np.tile([0.80, 0.68, 0.62], (len(FT), 1)), cull=True)
        img = bi["rgb"].astype(np.float32)
        depth = bi["depth"]
        for EV, ET, ECOL in extras:                  # 参照件：先画，配件压在上面
            ei = hm.rasterize(EV, ET, view, eye, 30.0, W, H, face_color=ECOL, cull=True)
            m = ei["depth"] < depth
            img[m] = ei["rgb"][m]
            depth = np.where(m, ei["depth"], depth)
        if a.double:
            T2 = np.concatenate([T, T[:, ::-1]])
            col2 = np.concatenate([col, col])
        else:
            T2, col2 = T, col
        gi = hm.rasterize(Vh, T2, view, eye, 30.0, W, H, face_color=col2, cull=True)
        m = gi["depth"] < depth
        img[m] = gi["rgb"][m]
        img = img.astype(np.uint8)
        Image.fromarray(img).save(os.path.join(a.out, "%s_%s.png" % (a.tag, name)))
        tiles.append(img)
    h, w = tiles[0].shape[:2]
    sheet = np.full((h, w * len(tiles) + 8 * (len(tiles) - 1), 3), 255, np.uint8)
    for i, t in enumerate(tiles):
        sheet[:, i * (w + 8):i * (w + 8) + w] = t
    Image.fromarray(sheet).save(os.path.join(a.out, "%s_montage.png" % a.tag))
    print("VIEW> wrote %s" % a.out)


if __name__ == "__main__":
    main()
