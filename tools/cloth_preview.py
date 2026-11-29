# -*- coding: utf-8 -*-
"""Render body + garment (game space): shaded views, penetration heat views, mat id views.

The garment may be given either as
  * a source export (.json, Blender space) plus --align <align.json> (or manual s/t), or
  * an already placed mesh (.npz from cloth_fix.py).

usage:
  python tools/cloth_preview.py work/art/top_src.json work/geom/body.npz work/render/a --align work/fit/top_align.json
  python tools/cloth_preview.py work/fit/top_fixed.npz work/geom/body.npz work/render/b --heat
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
import hcmesh as hm

VIEWS = {
    "front": (0, 6), "back": (180, 6), "side": (90, 6), "side2": (270, 6),
    "three": (35, 12), "threeb": (145, 12), "top": (0, 70), "bottom": (0, -70),
    "low": (0, -35),
    "waist": (0, -12), "waistb": (180, -12),
}
PALETTE = np.array([
    [0.85, 0.25, 0.30], [0.25, 0.45, 0.85], [0.30, 0.75, 0.40],
    [0.90, 0.75, 0.20], [0.65, 0.35, 0.80], [0.20, 0.75, 0.80], [0.95, 0.55, 0.25],
])
BODY_COL = [0.80, 0.68, 0.62]


def heat_colors(sd, vmin=-0.02, vmax=0.02):
    t = np.clip((sd - vmin) / (vmax - vmin), 0, 1)[:, None]
    lo = np.array([0.85, 0.10, 0.10])
    mid = np.array([0.95, 0.90, 0.20])
    hi = np.array([0.20, 0.45, 0.95])
    return np.where(t < 0.5, lo + (mid - lo) * (t * 2), mid + (hi - mid) * ((t - 0.5) * 2))


def sample_atlas(path, V, T):
    """Per-triangle colour from a PNG atlas at the UV centroid (checks the atlas and its V direction)."""
    from PIL import Image
    img = np.asarray(Image.open(path).convert("RGB"), dtype=float) / 255.0
    h, w = img.shape[:2]
    uv = sample_atlas.uv[T].mean(axis=1)
    u = np.clip((uv[:, 0] % 1.0) * (w - 1), 0, w - 1).astype(int)
    v = np.clip((1.0 - uv[:, 1] % 1.0) * (h - 1), 0, h - 1).astype(int)
    return img[v, u]


def load_garment(path, a):
    if path.endswith(".npz"):
        d = np.load(path, allow_pickle=True)
        return d["positions"].astype(float), d["triangles"].astype(int).reshape(-1, 3), d["tri_mat"].astype(int), \
            [str(m) for m in d["mats"]]
    if path.endswith(".json"):
        d = json.load(open(path, encoding="utf-8"))
        if "positions" in d:      # a fit json (already in game space)
            return np.array(d["positions"], dtype=float), np.array(d["triangles"], dtype=int), \
                np.array(d["tri_mat"], dtype=int), list(d["mats"])
    g = hm.load_src(path)
    if a.align:
        al = json.load(open(a.align, encoding="utf-8"))
        s, tx, ty, tz = al["s"], al["tx"], al["ty"], al["tz"]
    else:
        s, tx, ty, tz = a.s, a.tx, a.ty, a.tz
    V = np.stack([g["V"][:, 0], g["V"][:, 2], -g["V"][:, 1]], axis=1) * s + np.array([tx, ty, tz])
    return V, g["T"], g["tri_mat"], g["mats"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("garment")
    ap.add_argument("body")
    ap.add_argument("outdir")
    ap.add_argument("--align", default=None)
    ap.add_argument("--s", type=float, default=1.0)
    ap.add_argument("--tx", type=float, default=0.0)
    ap.add_argument("--ty", type=float, default=0.241)
    ap.add_argument("--tz", type=float, default=0.0)
    ap.add_argument("--tag", default="cloth")
    ap.add_argument("--size", type=int, default=720)
    ap.add_argument("--views", default="front,side,back,three")
    ap.add_argument("--center", default="0,1.02,0")
    ap.add_argument("--dist", type=float, default=2.6)
    ap.add_argument("--fov", type=float, default=30.0)
    ap.add_argument("--heat", action="store_true")
    ap.add_argument("--tex", default=None, help="PNG atlas: colour each triangle from its UV centroid")
    ap.add_argument("--flat", action="store_true", help="no shading: pure material ids")
    ap.add_argument("--cull", action="store_true",
                    help="drop back faces (what the game shader does); use when judging a closed shell")
    ap.add_argument("--pose", default=None, help="pose preset name; needs --fit for skinning weights")
    ap.add_argument("--fit", default=None, help="fit json with weights4/bones (for posing)")
    ap.add_argument("--skel", default="work/geom/body_skel.json")
    a = ap.parse_args()

    V, T, tri_mat, mats = load_garment(a.garment, a)
    if a.tex:
        if a.garment.lower().endswith(".npz"):
            sample_atlas.uv = np.array(np.load(a.garment, allow_pickle=True)["uv0"], dtype=float)
        else:
            d = json.load(open(a.garment, encoding="utf-8"))
            sample_atlas.uv = np.array(d["uv0"], dtype=float)
    b = hm.load_npz(a.body)
    bV = b["V"]

    if a.pose:
        import cloth_pose as cp
        d = json.load(open(a.skel, encoding="utf-8"))
        sk = cp.Skeleton(a.skel, prefer_pids=d["bone_pid"])
        sk.set_anchors(d["bone_pid"])
        sk.set_pose(cp.POSE_PRESETS[a.pose])
        bV = sk.skin_indexed(b["V"], b["W"], b["I"], d["bones"])
        if a.fit:
            fit = json.load(open(a.fit, encoding="utf-8"))
            V = sk.skin_named(V, fit["weights4"])
        else:
            print("PREVIEW> --fit missing: garment not skinned, body only is posed")

    center = np.array([float(x) for x in a.center.split(",")])
    os.makedirs(a.outdir, exist_ok=True)

    sq = hm.SurfaceQuery(b["V"], b["T"])
    sd, cp_, nrm, ti = sq.signed_parity(V)

    body_col = np.tile(BODY_COL, (len(b["T"]), 1))
    if a.heat:
        cloth_col = heat_colors(sd[T].mean(axis=1))
    elif a.tex:
        cloth_col = sample_atlas(a.tex, V, T)
    else:
        cloth_col = PALETTE[tri_mat % len(PALETTE)]

    out = []
    for name in a.views.split(","):
        yaw, pitch = VIEWS.get(name, (0, 6))
        view, eye = hm.orbit_view(yaw, pitch, center, a.dist)
        H = a.size
        W = int(H * 0.65)
        bimg = hm.rasterize(bV, b["T"], view, eye, a.fov, W, H, face_color=body_col,
                            shade=not a.flat, cull=a.cull)
        cimg = hm.rasterize(V, T, view, eye, a.fov, W, H, face_color=cloth_col,
                            shade=not a.flat, cull=a.cull)
        rgb = bimg["rgb"].copy()
        mask = cimg["mask"] & (cimg["depth"] < bimg["depth"])
        rgb[mask] = cimg["rgb"][mask]
        hidden = cimg["mask"] & ~mask
        rgb[hidden] = (rgb[hidden] * 0.35 + np.array([0.1, 0.1, 0.12]) * 0.65)
        tag = a.tag + ("_%s" % a.pose if a.pose else "")
        path = os.path.join(a.outdir, "%s_%s%s.png" % (tag, name, "_heat" if a.heat else ""))
        hm.save_png(path, rgb)
        out.append(path)
    print("PREVIEW> pen verts %d / %d  max %.1f mm  median sd %.1f mm"
          % ((sd < -0.001).sum(), len(sd), -sd.min() * 1000, np.median(sd) * 1000))
    print("PREVIEW> montage", hm.montage(out, os.path.join(
        a.outdir, "%s_%s_montage%s.png" % (a.tag + ("_%s" % a.pose if a.pose else ""),
                                           "+".join(a.views.split(",")), "_heat" if a.heat else ""))))


if __name__ == "__main__":
    main()
