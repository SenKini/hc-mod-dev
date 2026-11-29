# -*- coding: utf-8 -*-
"""Orthographic multi-view render of a placed asset on a body (no Blender, no GPU).

Used to look at a rigid baseline: body + one or more placed pieces, three orthographic
views per sheet, optional hip/waist zoom and an optional A/B sheet (two placements of
the same piece side by side).

    python tools/baseline_view.py --body work/verify/body.npz --out work/views \
        --piece "top=work/probe/geom_top.npz:1.309893:0.000284,-0.1147,-0.028069:62,110,196" \
        --piece "bottom=work/probe/geom_bot.npz:1.31:0,-0.0805,-0.0403:198,70,70" \
        --zoom "bottom=0.94,0.62" \
        --ref  "bottom=0,-0.1305,-0.0403"

Placement is always `p = s * A * p + t` with the frozen axis prior A = (x, z, -y),
i.e. Blender Z-up source -> game Y-up target. No fitting, no deformation.
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fit_view import rot_for, render  # noqa: E402

A_PRIOR = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
BG = (255, 255, 255)


def load(path):
    z = np.load(path, allow_pickle=True)
    return z["positions"].astype(np.float64), z["triangles"].reshape(-1, 3).astype(np.int64)


def place(G, s, t):
    return s * (G @ A_PRIOR.T) + np.asarray(t, float)


def parse_piece(spec):
    name, rest = spec.split("=", 1)
    path, s, t, color = rest.split(":")
    return dict(name=name, path=path, s=float(s),
                t=np.array([float(x) for x in t.split(",")]),
                color=tuple(int(x) for x in color.split(",")))


def parse_triple(spec):
    name, rest = spec.split("=", 1)
    return name, np.array([float(x) for x in rest.split(",")])


def sheet(tiles, path):
    h, w = tiles[0].shape[:2]
    out = np.full((h, w * len(tiles) + 20 * (len(tiles) - 1), 3), 255, np.uint8)
    for i, t in enumerate(tiles):
        out[:, i * (w + 20):i * (w + 20) + w] = t
    Image.fromarray(out).save(path)
    print("wrote", path)


def frames(body, pieces, center=None, span=None):
    pts = [body[0]] + [p["Q"] for p in pieces]
    pts = np.vstack(pts)
    if center is None:
        center = (pts.min(0) + pts.max(0)) / 2.0
    if span is None:
        span = float(max(pts.max(0)[1] - pts.min(0)[1],
                         pts.max(0)[0] - pts.min(0)[0])) * 1.06
    return center, span


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--body", required=True, help="target body npz (positions/triangles)")
    ap.add_argument("--out", required=True, help="output dir")
    ap.add_argument("--piece", action="append", default=[],
                    help="name=path:s:tx,ty,tz:r,g,b  (repeatable)")
    ap.add_argument("--ref", action="append", default=[],
                    help="name=tx,ty,tz  -> A/B sheet against the piece's current t")
    ap.add_argument("--zoom", action="append", default=[],
                    help="name=center_y,span  -> extra zoomed sheet at that framing")
    ap.add_argument("--views", default="front,left,back")
    ap.add_argument("--size", type=int, default=760)
    ap.add_argument("--gray", default="200,200,206")
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    body = load(a.body)
    if len(body[0]) == 0:
        raise SystemExit("empty body")
    gray = tuple(int(x) for x in a.gray.split(","))
    pieces = []
    for spec in a.piece:
        p = parse_piece(spec)
        p["G"], p["T"] = load(p["path"])
        p["Q"] = place(p["G"], p["s"], p["t"])
        pieces.append(p)

    refs = dict(parse_triple(x) for x in a.ref)
    zooms = {n: [float(v) for v in r.split(",")] for n, r in (x.split("=", 1) for x in a.zoom)}

    def render_views(center, span, tag):
        tiles = []
        meshes = [(body[0], body[1], gray, None)] + \
                 [(p["Q"], p["T"], p["color"], None) for p in pieces]
        for view in a.views.split(","):
            img, _ = render(meshes, rot_for(view), a.size, center, span, shade="normal")
            Image.fromarray(img).save(os.path.join(a.out, "%s_%s.png" % (tag, view)))
            tiles.append(img)
        sheet(tiles, os.path.join(a.out, "%s_3view.png" % tag))

    center, span = frames(body, pieces)
    render_views(center, span, "+".join(p["name"] for p in pieces))

    for name, (cy, zspan) in zooms.items():
        render_views(np.array([0.0, cy, -0.01]), zspan, name + "_zoom")

    for name, t in refs.items():
        p = next((q for q in pieces if q["name"] == name), None)
        if p is None:
            print("WARN --ref %s: no such piece" % name)
            continue
        tiles = []
        for tt in (t, p["t"]):
            Q = place(p["G"], p["s"], tt)
            meshes = [(body[0], body[1], gray, None), (Q, p["T"], p["color"], None)]
            c, s = frames(body, [dict(Q=Q)])
            img, _ = render(meshes, rot_for("front"), 700, c, s, shade="normal")
            tiles.append(img)
        sheet(tiles, os.path.join(a.out, "%s_ab.png" % name))


if __name__ == "__main__":
    main()
