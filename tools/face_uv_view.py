# -*- coding: utf-8 -*-
"""Draw UV wireframes of the game's head parts next to the stock textures they sample.

Only a tool for the face texture work: it shows where each part lands in its atlas, so art can be
placed where the mesh actually reads it.
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image, ImageDraw
import UnityPy

ROOT = r"D:\game_copy\HC\abdata"
GAME = os.path.join(ROOT, "chara", "bo_head_00.unity3d")


def load_stock(mesh_z, tex_path, tex_names, outdir=None, size=1024):
    env = UnityPy.load(tex_path)
    got = {}
    for o in env.objects:
        if o.type.name != "Texture2D":
            continue
        d = o.read()
        if d.m_Name in tex_names:
            got[d.m_Name] = d.image.convert("RGBA").resize((size, size))
    return got


def wire(z, part, bg, size=1024, color=(255, 0, 255, 255)):
    UV = z["UV_" + part]
    T = z["T_" + part]
    img = bg.copy() if bg is not None else Image.new("RGBA", (size, size), (20, 20, 20, 255))
    dr = ImageDraw.Draw(img)
    for tri in T:
        pts = [(float(UV[i, 0]) * size, (1.0 - float(UV[i, 1])) * size) for i in tri]
        dr.polygon(pts, outline=color)
    return img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mesh", default="out/hc/game/head/head_mesh.npz")
    ap.add_argument("--out-dir", default="out/hc/face/uv")
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    z = np.load(a.mesh, allow_pickle=True)

    jobs = [
        ("cf_O_face", GAME, {"cf_face_00_t"}, "face_t"),
        ("cf_O_face", GAME, {"cf_face_00_mc"}, "face_mc"),
        ("cf_O_hitomi_L", os.path.join(ROOT, "chara", "mt_eye_00.unity3d"), {"cf_eye_09"}, "eye"),
        ("cf_O_mayuge", os.path.join(ROOT, "chara", "mt_eyebrow_00.unity3d"), {"cf_eyebrow_00"}, "brow"),
        ("cf_O_eyelash_up", os.path.join(ROOT, "chara", "mt_eyeline_up_00.unity3d"), {"cf_eyelash_up_02"}, "lash"),
        ("cf_O_eyelid", os.path.join(ROOT, "chara", "mt_eyelid_00.unity3d"), {"cf_eyelid_00_00"}, "lid"),
    ]
    for part, texb, names, tag in jobs:
        texs = load_stock(z, texb, names)
        bg = None
        for n, im in texs.items():
            bg = im
            im.save(os.path.join(a.out_dir, "stock_%s.png" % tag))
        img = wire(z, part, bg, color=(255, 0, 255, 160))
        p = os.path.join(a.out_dir, "uv_%s.png" % tag)
        img.save(p)
        print(p, "tex", list(texs), "->", os.path.join(a.out_dir, "stock_%s.png" % tag))


if __name__ == "__main__":
    main()