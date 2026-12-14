# -*- coding: utf-8 -*-
"""Render a placed hair fit (head-local) against the game head, with its own texture.

This is the offline "does it sit on the skull" check: same geometry, same texture, no engine.
Five views (front / left / back / right / q34) plus a top view, with the head in grey so that
scalp poke-through and gaps are obvious.

usage:
  python tools/hair_view.py --fit work/hair/fit/f.json --tex work/hair/src/tex_f/tex_00.png \
      --head work/hair/src/hc_face.npz --out work/hair/view/f [--dist 0.55] [--size 700]
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mw.core import mesh as hm


def tri_colors(tex_png, uv, tris):
    img = np.asarray(Image.open(tex_png).convert("RGB"), dtype=np.float64) / 255.0
    h, w = img.shape[:2]
    cu = uv[tris][:, :, 0].mean(axis=1)
    cv = uv[tris][:, :, 1].mean(axis=1)
    x = np.clip((cu * (w - 1)).astype(int), 0, w - 1)
    y = np.clip(((1.0 - cv) * (h - 1)).astype(int), 0, h - 1)
    return img[y, x]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", required=True)
    ap.add_argument("--tex", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--out", required=True, help="output prefix")
    ap.add_argument("--dist", type=float, default=0.55)
    ap.add_argument("--size", type=int, default=700)
    ap.add_argument("--views", default="front,left,back,right,q34,top")
    ap.add_argument("--flip", action="store_true", help="draw hair back faces too")
    ap.add_argument("--zup", action="store_true",
                    help="input is Blender Z-up (front -Y); rotate it into HC head-local first")
    a = ap.parse_args()

    import json
    fit = json.load(open(a.fit, encoding="utf-8"))
    kv = lambda *ks: next((fit[k] for k in ks if k in fit), None)
    V = np.asarray(kv("positions", "verts"), dtype=np.float64)
    T = np.asarray(kv("triangles", "tris"), dtype=np.int64)
    UV = np.asarray(kv("uv0", "uv"), dtype=np.float64)
    hd = np.load(a.head, allow_pickle=True)
    Vg = np.asarray(hd["positions"], dtype=np.float64)
    Tg = np.asarray(hd["triangles"], dtype=np.int64)
    if Tg.ndim == 1:
        Tg = Tg.reshape(-1, 3)
    if a.zup:
        R0 = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])
        V = V @ R0.T
        Vg = Vg @ R0.T

    hc = tri_colors(a.tex, UV, T)
    VV = np.vstack([Vg, V])
    TT = np.vstack([Tg, T + len(Vg)])
    col = np.vstack([np.tile([0.70, 0.68, 0.66], (len(Tg), 1)), hc])

    lo = np.minimum(V.min(0), Vg.min(0))
    hi = np.maximum(V.max(0), Vg.max(0))
    ctr = (lo + hi) / 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    shots = []
    for name in a.views.split(","):
        yaw, pitch = {"front": (0, 0), "left": (90, 0), "back": (180, 0), "right": (-90, 0),
                      "q34": (35, 10), "top": (0, 78)}[name]
        view, eye = hm.orbit_view(yaw, pitch, ctr, a.dist)
        img = hm.rasterize(VV, TT, view, eye, 32.0, a.size, a.size, face_color=col)
        p = "%s_%s.png" % (a.out, name)
        hm.save_png(p, img["rgb"])
        shots.append(p)
        print("VIEW>", p)
    if a.flip:
        TT2 = np.vstack([T[:, ::-1] + 0, T + len(Vg)])
        print("VIEW> (flipped-hair pass not needed for solid shells)")


if __name__ == "__main__":
    main()