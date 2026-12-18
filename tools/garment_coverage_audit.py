# -*- coding: utf-8 -*-
"""运行时覆盖复核：正交投影下统计设计覆盖区内的可见素体像素。

净空读数只说明件没有进入素体，不说明件盖住了素体。本工具以前/后正交视图
分别栅格化素体、当前件与参考件（源或已验收版本）的深度，统计参考件覆盖区内
仍可见素体的像素。参考件掩膜可按像素内缩以排除轮廓采样；输出 JSON 与叠加图。

用法：
  python tools/garment_coverage_audit.py \
      --body <live_body.txt> --garment <live_top.txt> --ref <ref_top.txt> \
      --view both --bounds -0.32,0.32,1.10,1.34 \
      --out-dir <out>/coverage --json <out>/coverage.json
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from runtime_fit_audit import load_mesh_file  # noqa: E402

EMPTY_Z = -1e9


def raster_depth(V, T, W, H, xlim, ylim, front):
    """正交深度栅格：front 取 +z 近，back 取 -z 近；返回深度图。"""
    zb = np.full((H, W), EMPTY_Z, float)
    x0, x1 = xlim
    y0, y1 = ylim
    sx = (V[:, 0] - x0) / (x1 - x0) * (W - 1)
    sy = (1.0 - (V[:, 1] - y0) / (y1 - y0)) * (H - 1)
    sz = V[:, 2] * (1.0 if front else -1.0)
    for tri in T:
        a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
        ax, ay = sx[a], sy[a]
        bx, by = sx[b], sy[b]
        cx, cy = sx[c], sy[c]
        minx = int(max(0, np.floor(min(ax, bx, cx))))
        maxx = int(min(W - 1, np.ceil(max(ax, bx, cx))))
        miny = int(max(0, np.floor(min(ay, by, cy))))
        maxy = int(min(H - 1, np.ceil(max(ay, by, cy))))
        if maxx < minx or maxy < miny:
            continue
        den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(den) < 1e-12:
            continue
        X, Y = np.meshgrid(np.arange(minx, maxx + 1) + 0.0,
                           np.arange(miny, maxy + 1) + 0.0)
        w0 = ((by - cy) * (X - cx) + (cx - bx) * (Y - cy)) / den
        w1 = ((cy - ay) * (X - cx) + (ax - cx) * (Y - cy)) / den
        w2 = 1.0 - w0 - w1
        m = (w0 >= -0.02) & (w1 >= -0.02) & (w2 >= -0.02)
        if not m.any():
            continue
        z = w0 * sz[a] + w1 * sz[b] + w2 * sz[c]
        sub = zb[miny:maxy + 1, minx:maxx + 1]
        upd = m & (z > sub)
        if upd.any():
            sub[upd] = z[upd]
    return zb


def erode(mask, steps):
    m = mask.copy()
    for _ in range(max(0, steps)):
        p = np.pad(m, 1, mode="constant", constant_values=False)
        m = (p[1:-1, 1:-1] & p[:-2, 1:-1] & p[2:, 1:-1]
             & p[1:-1, :-2] & p[1:-1, 2:])
    return m


def px_bbox(mask, W, H, xlim, ylim):
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return None
    x0, x1 = xlim
    y0, y1 = ylim
    return [round(float(x0 + xs.min() / (W - 1) * (x1 - x0)), 4),
            round(float(x0 + xs.max() / (W - 1) * (x1 - x0)), 4),
            round(float(y1 - ys.max() / (H - 1) * (y1 - y0)), 4),
            round(float(y1 - ys.min() / (H - 1) * (y1 - y0)), 4)]


def analyze_view(view, bV, bT, gV, gT, rV, rT, size, bounds, erode_px, out_dir):
    W, H = size
    xlim = (bounds[0], bounds[1])
    ylim = (bounds[2], bounds[3])
    front = view == "front"
    bz = raster_depth(bV, bT, W, H, xlim, ylim, front)
    gz = raster_depth(gV, gT, W, H, xlim, ylim, front)
    bvalid = bz > EMPTY_Z
    gvalid = gz > EMPTY_Z
    g_covers = bvalid & gvalid & (gz > bz)
    # 素体可见：无件遮挡，或素体深度在件之前
    body_vis = bvalid & (~gvalid | (bz > gz))
    body_infront = bvalid & gvalid & (bz > gz)
    res = {
        "view": view,
        "size": [W, H],
        "bounds": [float(x) for x in bounds],
        "erode_px": int(erode_px),
        "body_valid_px": int(bvalid.sum()),
        "garment_valid_px": int(gvalid.sum()),
        "body_visible_px": int(body_vis.sum()),
        "body_infront_garment_px": int(body_infront.sum()),
    }
    img = np.full((H, W, 3), 35, np.uint8)
    img[bvalid] = (150, 112, 96)
    img[gvalid] = (62, 92, 168)
    if rV is not None:
        rz = raster_depth(rV, rT, W, H, xlim, ylim, front)
        rvalid = rz > EMPTY_Z
        # 参考件真正遮住素体的像素：像素有素体且参考件位于素体之前
        r_covers = bvalid & rvalid & (rz > bz)
        r_eroded = erode(r_covers, erode_px)
        exposure = body_vis & r_covers
        exposure_int = body_vis & r_eroded
        lost = r_covers & ~g_covers
        new = g_covers & ~r_covers
        res.update({
            "ref_valid_px": int(rvalid.sum()),
            "ref_cover_body_px": int(r_covers.sum()),
            "ref_cover_eroded_px": int(r_eroded.sum()),
            "exposure_px": int(exposure.sum()),
            "exposure_ratio_of_ref_cover": float(exposure.sum() / max(1, r_covers.sum())),
            "exposure_interior_px": int(exposure_int.sum()),
            "exposure_interior_ratio": float(exposure_int.sum() / max(1, r_eroded.sum())),
            "exposure_interior_bbox_world": px_bbox(exposure_int, W, H, xlim, ylim),
            "lost_cover_px": int(lost.sum()),
            "new_cover_px": int(new.sum()),
        })
        img[exposure] = (242, 64, 48)
        img[lost] = (238, 196, 52)
    else:
        img[body_vis] = (242, 64, 48)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        Image.fromarray(img).save(os.path.join(out_dir, "coverage_%s.png" % view))
    return res


def main():
    ap = argparse.ArgumentParser(description="运行时覆盖复核：正交投影可见素体像素")
    ap.add_argument("--body", required=True, help="素体 meshDump 文本或 npz")
    ap.add_argument("--garment", required=True, help="当前件 meshDump 文本或 npz")
    ap.add_argument("--ref", default="", help="参考件 meshDump 文本或 npz（源件或已验收版本）")
    ap.add_argument("--view", choices=("front", "back", "both"), default="both")
    ap.add_argument("--bounds", default="", help="xmin,xmax,ymin,ymax（米）；空 = 三网格联合包围盒")
    ap.add_argument("--width", type=int, default=900)
    ap.add_argument("--height", type=int, default=760)
    ap.add_argument("--erode-px", type=int, default=2, help="参考掩膜内缩像素，排除轮廓采样")
    ap.add_argument("--out-dir", default="", help="保存覆盖差异叠加图的目录")
    ap.add_argument("--json", default="", help="JSON 输出路径")
    args = ap.parse_args()

    for label, path in (("--body", args.body), ("--garment", args.garment), ("--ref", args.ref)):
        if path and not os.path.exists(path):
            raise SystemExit("%s 文件不存在: %s" % (label, path))
    bV, bT, _ = load_mesh_file(args.body)
    gV, gT, gmeta = load_mesh_file(args.garment)
    if args.ref:
        rV, rT, rmeta = load_mesh_file(args.ref)
        if rmeta.get("source") == "meshDump" and rmeta.get("mode") != "baked":
            print("WARN> 参考件 mode=%s，非运行时 BakeMesh" % rmeta.get("mode"))
    else:
        rV = rT = None
    if args.bounds:
        vals = [float(x) for x in args.bounds.split(",")]
        if len(vals) != 4:
            raise SystemExit("--bounds 需要 xmin,xmax,ymin,ymax 四个数")
        bounds = vals
    else:
        meshes = [bV, gV] + ([rV] if rV is not None else [])
        allv = np.vstack(meshes)
        bounds = [float(allv[:, 0].min()), float(allv[:, 0].max()),
                  float(allv[:, 1].min()), float(allv[:, 1].max())]
    if bounds[0] >= bounds[1] or bounds[2] >= bounds[3]:
        raise SystemExit("--bounds 范围无效: %s" % bounds)
    if gmeta.get("source") == "meshDump" and gmeta.get("mode") != "baked":
        print("WARN> 当前件 mode=%s，非运行时 BakeMesh" % gmeta.get("mode"))
    views = ("front", "back") if args.view == "both" else (args.view,)
    out = {
        "body": os.path.abspath(args.body),
        "garment": os.path.abspath(args.garment),
        "ref": os.path.abspath(args.ref) if args.ref else None,
        "bounds": [float(x) for x in bounds],
        "views": {},
    }
    for view in views:
        r = analyze_view(view, bV, bT, gV, gT, rV, rT,
                         (args.width, args.height), bounds, args.erode_px, args.out_dir)
        out["views"][view] = r
        print("VIEW %s: body_vis %d px, body_infront %d px"
              % (view, r["body_visible_px"], r["body_infront_garment_px"]))
        if "exposure_px" in r:
            print("  ref_covers_body %d px | exposure %d px (interior %d px) | lost_cover %d px | new_cover %d px"
                  % (r["ref_cover_body_px"], r["exposure_px"], r["exposure_interior_px"],
                     r["lost_cover_px"], r["new_cover_px"]))
            if r["exposure_interior_bbox_world"]:
                print("  exposure interior bbox: %s" % r["exposure_interior_bbox_world"])
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("saved", args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
