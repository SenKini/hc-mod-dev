# -*- coding: utf-8 -*-
"""Overlay the game head's UV island boundaries on a candidate face atlas, to judge a texture transfer.

Reports, for the `cf_O_face` atlas, where the eye openings / mouth opening / nose land in UV, so a
transferred art can be checked against the geometry it will be wrapped on.
"""
import argparse
import os

import numpy as np
from PIL import Image, ImageDraw


def edges_of(T):
    E = set()
    for tri in T:
        for i in range(3):
            a, b = int(tri[i]), int(tri[(i + 1) % 3])
            E.add((min(a, b), max(a, b)))
    return np.array(sorted(E))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mesh", default="out/hc/game/head/head_mesh.npz")
    ap.add_argument("--tex", default="out/hc/face/build/cf_face_00_t_axis.png")
    ap.add_argument("--out", default="out/hc/face/build/atlas_check_axis.png")
    ap.add_argument("--size", type=int, default=1024)
    a = ap.parse_args()
    g = np.load(a.mesh, allow_pickle=True)
    S = a.size
    base = Image.open(a.tex).convert("RGBA").resize((S, S))
    dr = ImageDraw.Draw(base)

    def uv2px(uv):
        return (float(uv[0]) * S, (1.0 - float(uv[1])) * S)

    UV = g["UV_cf_O_face"]
    T = g["T_cf_O_face"]
    E = edges_of(T)
    for a_, b_ in E:
        dr.line([uv2px(UV[a_]), uv2px(UV[b_])], fill=(255, 0, 255, 90))
    # hole rims = boundary edges (used by exactly one triangle)
    from collections import Counter
    c = Counter()
    for tri in T:
        for i in range(3):
            a_, b_ = int(tri[i]), int(tri[(i + 1) % 3])
            c[(min(a_, b_), max(a_, b_))] += 1
    border = [e for e, n in c.items() if n == 1]
    for a_, b_ in border:
        dr.line([uv2px(UV[a_]), uv2px(UV[b_])], fill=(0, 255, 0, 255), width=2)
    base.save(a.out)
    print("wrote", a.out, "border edges", len(border))


if __name__ == "__main__":
    main()