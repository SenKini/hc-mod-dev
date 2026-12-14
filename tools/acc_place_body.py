# -*- coding: utf-8 -*-
"""身体侧刚性饰品摆位：把源配件按"骨骼锚点 -> 游戏挂点"搬到挂点局部坐标。

思路和面具（acc_place_mask.py）不同：头部可以用脸做 ICP，身体件（腰饰、后裙、发圈）
没有可靠的贴合面，改用**骨锚点**——

    v_local = s · M · (v_src − b_src) + (b_game − anchor)

  s          角色尺度（与服装线同源，1.309893）
  M          源(Blender, 脸朝 −Y, 角色左=+X) -> 游戏(Unity, 脸朝 +Z, 角色左=−X) 的轴映射
             必须带 x 取反（见 docs/parts/27-挂点-饰品与配饰.md），否则单边件会翻到另一侧
  b_src      源骨架上的锚点（Blender 世界坐标，如 上半身 / 頭），由 --src-anchor 给
  b_game     游戏骨架上的对应骨（世界坐标，如 cf_j_waist01 / cf_j_head），由 --game-anchor 给
  anchor     挂点在游戏世界的坐标（a_n_* 的 T-pose 位置，由 --anchor 给）

挂点坐标怎么来的：`oo_base.unity3d` 里 GameObject 名就是挂点名（a_n_waist 等），
用 Transform 链累乘就能算出 T-pose 位置——实测 a_n_head=(0,0.1281,0.106) 与已知值一致。
本工具只用 (b_game − anchor) 这一项来对齐"骨骼与挂点之间的距离"，两者可互换填同一个点。

用法:
  python tools/acc_place_body.py --src work/acc2/腰饰_src.json \
      --src-anchor 0,-0.0117,0.8625 --game-anchor 0,1.1483,0 --anchor 0,1.1483,0 \
      --out work/acc2/腰饰_place.json [--scale 1.309893] [--no-mirror-x] [--body work/verify/body.npz]
"""
import argparse
import json
import sys

import numpy as np

sys.path.insert(0, sys.path[0] or "tools")
from mw.core.mesh import SurfaceQuery  # noqa: E402

AXIS_MIRROR = np.array([[-1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
AXIS_PLAIN = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)


def vec(s):
    return np.array([float(x) for x in s.split(",")], float)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="cloth_src_export 的 JSON")
    ap.add_argument("--t", default="", help="服装线已标定的平移 tx,ty,tz（给了就优先用，等价于 --src-anchor/--game-anchor 的差）")
    ap.add_argument("--src-anchor", default="", help="源骨架锚点（Blender 世界坐标）x,y,z")
    ap.add_argument("--game-anchor", default="", help="游戏骨架对应骨（世界坐标）x,y,z")
    ap.add_argument("--anchor", required=True, help="挂点 a_n_* 的 T-pose 世界坐标 x,y,z")
    ap.add_argument("--out", required=True)
    ap.add_argument("--scale", type=float, default=1.309893)
    ap.add_argument("--no-mirror-x", action="store_true", help="不做 x 取反（源件本身是镜像件时才用）")
    ap.add_argument("--body", default="", help="可选：游戏素体 npz，用来报间隙/穿透读数")
    a = ap.parse_args()

    M = AXIS_PLAIN if a.no_mirror_x else AXIS_MIRROR
    anc = vec(a.anchor)
    if a.t:
        tt = vec(a.t)
        bs = bg = None
        print("PLACE> 用服装线标定的 s/t：t=%s" % np.round(tt, 5))
    else:
        if not (a.src_anchor and a.game_anchor):
            sys.exit("要么给 --t，要么同时给 --src-anchor 和 --game-anchor")
        bs, bg = vec(a.src_anchor), vec(a.game_anchor)
        tt = bg - a.scale * (M @ bs)

    src = json.load(open(a.src, encoding="utf-8"))
    V = np.asarray(src["verts"], float)
    T = np.asarray(src["tris"], int)
    if not a.no_mirror_x:
        T = T[:, ::-1].copy()          # 镜像要反向缠绕，否则法向朝内（见 docs/parts/27-挂点-饰品与配饰.md）

    P = a.scale * (V @ M.T) + tt - anc
    print("PLACE> axis %s  s=%.6f  t=%s  a_n %s" % (
        "(-x,z,-y)" if not a.no_mirror_x else "(x,z,-y)", a.scale,
        np.round(tt, 5), np.round(anc, 4)))
    print("PLACE> local bbox %s .. %s  (件心 %s)" % (
        np.round(P.min(0), 4), np.round(P.max(0), 4), np.round(P.mean(0), 4)))

    meta = dict(scale=a.scale, axis=("-x,z,-y" if not a.no_mirror_x else "x,z,-y"),
                translate=tt.tolist(), anchor=anc.tolist())
    if bs is not None:
        meta.update(src_anchor=bs.tolist(), game_anchor=bg.tolist())
    if a.body:
        b = np.load(a.body, allow_pickle=True)
        BV = np.asarray(b["positions"], float)
        BT = b["triangles"].reshape(-1, 3).astype(np.int64)
        sd = SurfaceQuery(BV, BT).signed(P + anc)[0]      # P 是挂点局部，比之前先回世界
        meta.update(gap_min=float(sd.min()), gap_p05=float(np.percentile(sd, 5)),
                    gap_med=float(np.median(sd)), inside=int((sd < 0).sum()), verts=int(len(P)))
        print("PLACE> vs body: gap min %+.4f p05 %+.4f med %+.4f  inside %d/%d" % (
            sd.min(), np.percentile(sd, 5), np.median(sd), (sd < 0).sum(), len(sd)))

    json.dump({"positions": P.tolist(), "triangles": T.tolist(),
               "uv0": [[0.0, 0.0]] * len(P), "meta": meta},
              open(a.out, "w", encoding="utf-8"))
    print("PLACE> wrote %s" % a.out)


if __name__ == "__main__":
    main()
