# -*- coding: utf-8 -*-
"""Rebuild the padded sock atlas from the donor texture.

The sock's UV field spills a few pixels past its own chart (a fattened convex-hull foot
and a cylindrical leg unwrap both do that).  If the padding between charts carries a flat
background colour, every spill shows up as a pale blotch on the fabric.  Instead of a
background, every non-chart pixel is filled with the colour of the nearest chart pixel, so
a spill continues the fabric it came from.

    python tools/sock_texpad.py --src work/socks/tex/tex_00.png \
        --out work/socks/tex/tex_pad.png

Chart pixels themselves are copied untouched: the atlas only gains padding content.
"""
import argparse
import io
import json

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

AW, AH = 2048, 1024


def chart_mask(cols=("left", "right")):
    m = np.zeros((AH, AW), bool)
    for side in cols:
        p = "work/socks/src_%s.json" % side
        d = json.load(io.open(p, encoding="utf-8"))
        UV = np.array(d["uv"], float)
        T = np.array(d["tris"], int).reshape(-1, 3)
        P = np.stack([(UV[:, 0] % 1.0) * (AW - 1), (1.0 - UV[:, 1] % 1.0) * (AH - 1)], 1)
        for a, b, c in T:
            t = P[[a, b, c]]
            x0, x1 = int(np.floor(t[:, 0].min())), int(np.ceil(t[:, 0].max()))
            y0, y1 = int(np.floor(t[:, 1].min())), int(np.ceil(t[:, 1].max()))
            x0, x1 = max(x0, 0), min(x1, AW - 1)
            y0, y1 = max(y0, 0), min(y1, AH - 1)
            if x1 < x0 or y1 < y0:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)

            def edge(p1, p2):
                return (gx - p1[0]) * (p2[1] - p1[1]) - (gy - p1[1]) * (p2[0] - p1[0])

            e0, e1, e2 = edge(t[0], t[1]), edge(t[1], t[2]), edge(t[2], t[0])
            s = np.sign(e0 + e1 + e2)
            m[y0:y1 + 1, x0:x1 + 1] |= (np.sign(e0) == s) & (np.sign(e1) == s) & (np.sign(e2) == s)
    return ndi.binary_closing(m, np.ones((3, 3)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="work/socks/tex/tex_00.png")
    ap.add_argument("--out", default="work/socks/tex/tex_pad.png")
    a = ap.parse_args()

    img = np.asarray(Image.open(a.src).convert("RGB")).copy()
    m = chart_mask()
    print("TEX> chart coverage %.1f%%" % (100.0 * m.mean()))
    edt, inds = ndi.distance_transform_edt(~m, return_indices=True)
    out = img[inds[0], inds[1]]
    out[m] = img[m]
    Image.fromarray(out.astype(np.uint8)).save(a.out)
    print("TEX> wrote %s  (padding filled from nearest chart pixel, max reach %.1f px)"
          % (a.out, edt.max()))


if __name__ == "__main__":
    main()
