# -*- coding: utf-8 -*-
"""Render both hands of one garment with mirrored cameras + per-side numbers.

The previous previews framed the +x hand only.  This renders +x and -x with the same
framing (yaw negated on the -x side, so both are seen the same way round) and prints
per-side coverage / penetration / symmetry so the two hands can be compared directly.

usage:
  python tools/glove_hands.py <mesh.npz> work/verify/body.npz work/render/HANDS
"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm

GARMENT = sys.argv[1]
BODY = sys.argv[2]
OUT = sys.argv[3] if len(sys.argv) > 3 else "work/render/HANDS"
X0 = 0.47
VIEWS = [("top", 0, 70), ("bottom", 0, -70), ("back", 0, 6), ("palm", 180, 6), ("three", 35, 12)]
PANEL = (620, 470)
DIST = 0.34
FOV = 30.0

GLOVE_COL = [0.62, 0.66, 0.60]
BODY_COL = [0.80, 0.68, 0.62]


def load(path):
    d = np.load(path, allow_pickle=True)
    return d["positions"].astype(float), d["triangles"].reshape(-1, 3).astype(np.int64), d


def main():
    G, GT, gd = load(GARMENT)
    b = hm.load_npz(BODY)
    BV, BT = b["V"], b["T"]
    bN = hm.vertex_normals(BV, BT)

    os.makedirs(OUT, exist_ok=True)
    tiles = []
    for side in (1, -1):
        gmask = side * G[:, 0] > X0
        gsel = gmask[GT].all(axis=1)
        GT_s = GT[gsel]
        bmask = side * BV[:, 0] > X0
        bsel = bmask[BT].all(axis=1)
        BT_s = BT[bsel]
        cen = np.array([side * 0.578, 1.346, -0.036])

        # ---- numbers ------------------------------------------------------
        sq = hm.SurfaceQuery(G[gmask], remap(GT[gsel], gmask))
        sd = sq.signed(BV[bmask])[0]
        pen = int((sd > 0.0005).sum())
        print("\n== side %+d  glove %d v / %d t   body(hand) %d v"
              % (side, int(gmask.sum()), len(GT_s), int(bmask.sum())))
        print("   body through glove (>0.5mm): %d / %d   mean offset %.2f mm  p95 %.2f mm  max %.2f mm"
              % (pen, int(bmask.sum()), 1000 * (-sd).mean(), 1000 * np.percentile(-sd, 95), 1000 * (-sd).max()))

        row = []
        for name, yaw, pitch in VIEWS:
            y = yaw * (1 if side > 0 else -1)
            view, eye = hm.orbit_view(y, pitch, cen, DIST)
            W, H = PANEL
            lt = (-0.4 * side, 0.65, 0.65)
            bi = hm.rasterize(BV, BT_s, view, eye, FOV, W, H, face_color=np.tile(BODY_COL, (len(BT_s), 1)),
                              cull=True, light=lt)
            gi = hm.rasterize(G, GT_s, view, eye, FOV, W, H, face_color=np.tile(GLOVE_COL, (len(GT_s), 1)),
                              cull=True, light=lt)
            bd, gdep = bi["depth"], gi["depth"]
            body_px = np.isfinite(bd)
            covered = np.isfinite(gdep) & (gdep <= bd + 0.0005)
            bare = body_px & ~covered
            print("   %-7s body %6d  glove %6d  bare %5d" % (name, body_px.sum(),
                                                             int(np.isfinite(gdep).sum()), int(bare.sum())))
            out = np.where(np.isfinite(gdep)[..., None] & (gdep <= bd + 0.0005)[..., None], gi["rgb"], bi["rgb"])
            out[bare] = (235, 40, 40)
            img = Image.fromarray(out)
            dr = ImageDraw.Draw(img)
            dr.text((8, 8), "%s hand  %s  bare %d px" % ("right" if side > 0 else "left", name, int(bare.sum())),
                    fill=(255, 255, 255))
            row.append(img)

        tiles.append(row)

    W, H = PANEL
    m = Image.new("RGB", (W * len(VIEWS), H * 2), (16, 16, 18))
    for r, row in enumerate(tiles):
        for c, im in enumerate(row):
            m.paste(im, (c * W, r * H))
    p = os.path.join(OUT, "right+left.png")
    m.save(p)
    print("\nwrote", p)

    # ---- symmetry: is the -x hand a mirror of the +x one? -----------------
    from scipy.spatial import cKDTree
    pos = G[G[:, 0] > X0]
    neg = G[G[:, 0] < -X0] * np.array([-1.0, 1.0, 1.0])
    if len(pos) == len(neg):
        d, _ = cKDTree(neg).query(pos)
        print("MIRROR> %d pairs  dev mean %.3f mm  p95 %.3f mm  max %.3f mm"
              % (len(pos), 1000 * d.mean(), 1000 * np.percentile(d, 95), 1000 * d.max()))
    uv = gd["uv0"].astype(float)
    if len(pos) == len(neg):
        pi = np.where(G[:, 0] > X0)[0]
        ni = np.where(G[:, 0] < -X0)[0]
        _, j = cKDTree(G[ni] * np.array([-1.0, 1.0, 1.0])).query(G[pi])
        du = np.abs(uv[pi] - uv[ni[j]])
        du = np.minimum(du, 1.0 - du)
        print("MIRROR> uv dev mean %.4f  p95 %.4f  max %.4f" % (du.mean(), np.percentile(du, 95), du.max()))


def remap(T, keep):
    idx = np.where(keep)[0]
    r = -np.ones(len(keep), dtype=np.int64)
    r[idx] = np.arange(len(idx))
    return r[T]


if __name__ == "__main__":
    main()
