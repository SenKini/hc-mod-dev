# -*- coding: utf-8 -*-
"""Render the packed glove bundle (mesh read back out of the .unity3d, textured) on the body.

This is the "does it look right in game" check that can be done offline: the mesh comes
from the bundle itself (geom_dump), the colours come from the PNG that was written into the
bundle, sampled through the mesh's own UVs.  If the UV atlas were off, the glove would show
the wrong part of 衣服.png here.

usage:
  python tools/glove_view.py <packed.npz> work/verify/body.npz <atlas.png> <outdir>
"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm

GARMENT, BODY, ATLAS, OUT = sys.argv[1:5]
X0 = 0.47
VIEWS = [("top", 0, 70), ("back", 0, 6), ("palm", 180, 6), ("three", 35, 12)]
PANEL = (560, 430)
DIST = 0.34
FOV = 30.0
BODY_COL = [0.80, 0.68, 0.62]


def main():
    g = np.load(GARMENT, allow_pickle=True)
    G = g["positions"].astype(float)
    GT = g["triangles"].reshape(-1, 3).astype(np.int64)
    UV = g["uv0"].astype(float)
    b = hm.load_npz(BODY)
    BV, BT = b["V"], b["T"]

    tex = np.asarray(Image.open(ATLAS).convert("RGB"), dtype=np.float32) / 255.0
    th, tw = tex.shape[:2]
    tri_uv = UV[GT].mean(axis=1)
    px = np.clip((tri_uv[:, 0] % 1.0) * (tw - 1), 0, tw - 1).astype(int)
    py = np.clip((1.0 - tri_uv[:, 1] % 1.0) * (th - 1), 0, th - 1).astype(int)
    face_col = tex[py, px] * 0.85 + 0.15 * np.array([0.62, 0.66, 0.60])  # keep a cloth tint

    os.makedirs(OUT, exist_ok=True)
    tiles = []
    for side in (1, -1):
        gsel = (side * G[:, 0] > X0)[GT].all(axis=1)
        bsel = (side * BV[:, 0] > X0)[BT].all(axis=1)
        cen = np.array([side * 0.578, 1.346, -0.036])
        row = []
        for name, yaw, pitch in VIEWS:
            view, eye = hm.orbit_view(yaw * (1 if side > 0 else -1), pitch, cen, DIST)
            W, H = PANEL
            lt = (-0.4 * side, 0.65, 0.65)
            bi = hm.rasterize(BV, BT[bsel], view, eye, FOV, W, H,
                              face_color=np.tile(BODY_COL, (len(BT[bsel]), 1)), cull=True, light=lt)
            gi = hm.rasterize(G, GT[gsel], view, eye, FOV, W, H,
                              face_color=face_col[gsel], cull=True, light=lt)
            bd, gd = bi["depth"], gi["depth"]
            m = np.isfinite(gd) & (~np.isfinite(bd) | (gd <= bd + 0.0005))
            out = np.where(m[..., None], gi["rgb"], bi["rgb"])
            img = Image.fromarray(out)
            ImageDraw.Draw(img).text((8, 8), "%s hand / %s" % ("right" if side > 0 else "left", name),
                                     fill=(255, 255, 255))
            row.append(img)
        tiles.append(row)

    W, H = PANEL
    m = Image.new("RGB", (W * len(VIEWS), H * 2), (16, 16, 18))
    for r, row in enumerate(tiles):
        for c, im in enumerate(row):
            m.paste(im, (c * W, r * H))
    p = os.path.join(OUT, "glove_in_game.png")
    m.save(p)
    print("wrote", p)


if __name__ == "__main__":
    main()
