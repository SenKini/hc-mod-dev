# -*- coding: utf-8 -*-
"""饰品摆位：把源模型里的刚性配件，按"源头部 -> 游戏头部"的配准搬到游戏头骨坐标。

配准只解平移：旋转用固定的轴先验，尺度用角色尺度（与服装线同一个数）。
理由是头部无法用单一尺度同时对上宽度和高度（源是 MMD 头，脸窄颅小；HC 头更宽更高），
所以尺度取角色尺度、形状差交给平移最小二乘，残差单独报出来。

**左右手性（重要）**：源是 Blender 右手系、模型脸朝 −Y，游戏是 Unity 左手系、脸朝 +Z。
两套系的"角色的左/右"是反的（源：右手在 −X；游戏：右手在 +X，见 cf_j_hand_R 在 x=+0.53）。
所以轴映射必须带一个 x 取反（det = −1 的镜像）：
    source (x,y,z) → game (−x, z, −y)
    源 (1,0,0)=角色左 → 游戏 (−1,0,0)=角色左 ✓
只做 (x,z,−y) 会把整件左右翻（对称的衣服/头发看不出来，单边饰品一眼可见）。
`--no-mirror-x` 保留旧的保手性映射，只在确认源模型本身就是镜像件时用。

用法:
  python tools/acc_place_mask.py --src-head work/acc/head_src.npz \
      --src-mask work/acc/mask_src.json --game-face work/acc/face_game.npz \
      --out work/acc/mask_place.json [--scale 1.309893] [--anchor 0,0.1281,0.106]
      [--gap 0.0152] [--no-nudge] [--no-mirror-x]

输出 positions 是 **a_n_head 局部坐标**（游戏里饰品 prefab 挂在 a_n_head 上）。
--gap 把"最小间隙"补回源件的值（源面具是戴在头发上的，素体上会显得浮空）；
给 0 或 --no-nudge 就保持配准结果不动。
"""
import argparse
import json
import sys

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, sys.path[0] or "tools")
from mw.core.mesh import SurfaceQuery  # noqa: E402

# MMD(Blender, Z-up, 脸朝 −Y) -> HC(Unity, Y-up, 脸朝 +Z)，带 x 取反保证左右不翻
AXIS_MIRROR = np.array([[-1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
AXIS_PLAIN = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src-head", required=True, help="源头部 npz（blend_geom_export 产物）")
    ap.add_argument("--src-mask", required=True, help="源配件 JSON（cloth_src_export 产物）")
    ap.add_argument("--game-face", required=True, help="游戏面部网格 npz（geom_dump cf_O_face）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--scale", type=float, default=1.309893)
    ap.add_argument("--anchor", default="0,0.1281,0.106", help="a_n_head 在头骨局部的坐标")
    ap.add_argument("--gap", type=float, default=0.0152, help="目标最小间隙（米），0 = 不挪")
    ap.add_argument("--no-nudge", action="store_true")
    ap.add_argument("--no-rel", action="store_true", help="不把相对头部的位姿归一到源件")
    ap.add_argument("--no-mirror-x", action="store_true",
                    help="不做 x 取反（保留旧的保手性映射；只有源件本身就是镜像件时才用）")
    ap.add_argument("--face-mats", default="脸,眉毛,眼白,眼睛")
    a = ap.parse_args()

    AXIS = AXIS_PLAIN if a.no_mirror_x else AXIS_MIRROR
    print("PLACE> axis map %s (x %s)" % (
        "(-x, z, -y)" if not a.no_mirror_x else "(x, z, -y)",
        "取反：源左→游戏左" if not a.no_mirror_x else "不取反：会左右翻"))
    anchor = np.array([float(x) for x in a.anchor.split(",")])
    h = np.load(a.src_head, allow_pickle=True)
    V = h["positions"].astype(float) @ AXIS.T
    T = h["triangles"].reshape(-1, 3)
    mats = list(h["materials"])
    keep = [i for i, n in enumerate(mats) if n in a.face_mats.split(",")]
    tv = V[np.unique(T[np.isin(h["tri_mat"], keep)].reshape(-1))]
    tv = tv[tv[:, 1] > tv[:, 1].mean()]          # 只拿颅骨（眼线以上）
    g = np.load(a.game_face, allow_pickle=True)
    GV = g["positions"].astype(float)
    GT = g["triangles"].reshape(-1, 3)

    tree = cKDTree(GV)
    t = GV.mean(0) - a.scale * tv.mean(0)
    for it in range(80):
        Q = a.scale * tv + t
        d, idx = tree.query(Q)
        keepm = d < np.percentile(d, 70)         # 去掉耳朵/下巴这些拉偏的点
        delta = (GV[idx[keepm]] - Q[keepm]).mean(0)
        t += 0.7 * delta
        if np.linalg.norm(delta) < 1e-7:
            break
    Q = a.scale * tv + t
    d, _ = tree.query(Q)
    print("PLACE> fit it=%d t=%s  residual med %.4f p90 %.4f" % (it, np.round(t, 5), np.median(d), np.percentile(d, 90)))

    src = json.load(open(a.src_mask, encoding="utf-8"))
    MV = np.asarray(src["verts"], float) @ AXIS.T
    T = np.asarray(src["tris"], int)
    if not a.no_mirror_x:
        # 镜像（det = −1）会把三角形的缠绕方向一起翻过来，法向就朝内了；
        # HC 的饰品 shader 单面渲染（Cull Back），不翻回来会只看见背面/整件消失。
        T = T[:, ::-1].copy()
    P = a.scale * MV + t - anchor               # 世界 -> a_n_head 局部

    # 头部尺度不同（HC 头比源 MMD 头高 ~1.39 倍，不是角色尺度 1.31），配准用的平移会把
    # 配件放到"按颅骨贴合"的位置，相对头部就偏低。这里再把配件的相对位姿归一到源件的值：
    # 以头骨包围盒中心和高度为单位，源件在哪个相对位置，成品就在哪个相对位置。
    if not a.no_rel:
        sc = (V.max(0) + V.min(0)) / 2
        sh = float((V.max(0) - V.min(0))[1])
        gc = (GV.max(0) + GV.min(0)) / 2
        gh = float((GV.max(0) - GV.min(0))[1])
        rel_src = (MV.mean(0) - sc) / sh
        rel_now = (P.mean(0) + anchor - gc) / gh
        D = (rel_src - rel_now) * gh
        P = P + D
        print("PLACE> rel-pose match: src %s now %s -> shift %s" % (
            np.round(rel_src, 3), np.round(rel_now, 3), np.round(D, 4)))

    sq = SurfaceQuery(GV, GT)
    sd = sq.signed(P + anchor)[0]
    print("PLACE> raw gap min %.4f p05 %.4f inside %d" % (sd.min(), np.percentile(sd, 5), (sd < 0).sum()))
    if not a.no_nudge and a.gap > 0 and abs(sd.min() - a.gap) > 1e-4:
        _, cp, nr, _ = sq.signed(P + anchor)
        i = int(np.argmin(sd))
        D = nr[i] * -(sd[i] - a.gap)
        P = P + D
        sd = sq.signed(P + anchor)[0]
        print("PLACE> nudged %.4f m along normal %s -> min %.4f, inside %d" % (
            np.linalg.norm(D), np.round(nr[i], 3), sd.min(), (sd < 0).sum()))

    out = {"positions": P.tolist(), "triangles": T.tolist(),
           "uv0": [[0.0, 0.0]] * len(P),
           "meta": {"scale": a.scale, "translate": t.tolist(), "anchor": anchor.tolist(),
                    "gap_min": float(sd.min()), "gap_p05": float(np.percentile(sd, 5)),
                    "gap_med": float(np.median(sd)), "inside": int((sd < 0).sum())}}
    json.dump(out, open(a.out, "w", encoding="utf-8"))
    print("PLACE> anchor-local bbox %s .. %s -> %s" % (
        np.round(P.min(0), 4), np.round(P.max(0), 4), a.out))


if __name__ == "__main__":
    main()
