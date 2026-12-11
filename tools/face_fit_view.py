# -*- coding: utf-8 -*-
"""Overlay the fitted game head on the aligned source face (orthographic front / side / 3q).

    python tools/face_fit_view.py --fit out/hc/fit2 --out out/hc/fit2/view.png
Gray fill = game default head; blue fill = game head at the fitted sliders; red wire = source face.
"""
import argparse
import json
import os
import numpy as np
from PIL import Image, ImageDraw

import face_forward as ff
import face_param_fit as fp

ROOT = ff.ROOT


def p(*a):
    return os.path.join(ROOT, *a)


def rot_y(P, deg):
    a = np.deg2rad(deg); c, s = np.cos(a), np.sin(a)
    R = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    return P @ R.T


def draw_view(dr, P2, T, fill=None, wire=None, width=1):
    if fill is not None:
        for t in T:
            pts = [tuple(P2[i]) for i in t]
            dr.polygon(pts, fill=fill)
    if wire is not None:
        for t in T:
            pts = [tuple(P2[i]) for i in t] + [tuple(P2[t[0]])]
            dr.line(pts, fill=wire, width=width)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", default="out/hc/fit2")
    ap.add_argument("--out", default=None)
    ap.add_argument("--size", type=int, default=760)
    args = ap.parse_args()
    fit = p(args.fit)
    m = ff.FaceModel()
    d = np.load(p(fit, "fit.npz"))
    Vf = d["V"]; v = d["values"]
    P0, _, _ = m.skin(m.base)
    al = np.load(p(fit, "align.npz")); s, R, t = float(al["s"]), al["R"], al["t"]
    Vs, Ts, _, _ = fp.load_source()
    Vs = s * (R @ Vs.T).T + t
    regions = json.load(open(p("out/scratch/fitbase/stock_regions.json"), encoding="utf-8"))["loops"]
    rims = {r["class"]: np.array(r["verts"]) for r in regions if r["class"] in ("eye_rim_L", "eye_rim_R", "mouth_rim")}

    S = args.size
    views = [("front", 0.0), ("side", 90.0), ("3q", 35.0)]
    img = Image.new("RGB", (S * 3, S), (250, 250, 250))
    dr = ImageDraw.Draw(img)
    allP = np.concatenate([P0, Vf, Vs])
    for vi, (name, yaw) in enumerate(views):
        A = rot_y(P0, yaw)[:, [0, 1]]; B = rot_y(Vf, yaw)[:, [0, 1]]; C = rot_y(Vs, yaw)[:, [0, 1]]
        if name == "side":
            A = P0[:, [2, 1]]; B = Vf[:, [2, 1]]; C = Vs[:, [2, 1]]
        A = A * [1, -1]; B = B * [1, -1]; C = C * [1, -1]
        lo = np.concatenate([A, B, C]).min(0); hi = np.concatenate([A, B, C]).max(0)
        sc = (S - 60) / max(hi - lo)
        off = np.array([vi * S + 30.0, 30.0]) - lo * sc
        def mp(P):
            return P * sc + off
        draw_view(dr, mp(B), m.T, fill=(170, 200, 235))
        draw_view(dr, mp(A), m.T, wire=(150, 150, 150), width=1)
        draw_view(dr, mp(C), Ts, wire=(220, 40, 40), width=1)
        for cls, idx in rims.items():
            pts = [tuple(mp(B[i])) for i in idx] + [tuple(mp(B[idx[0]]))]
            dr.line(pts, fill=(20, 60, 160), width=2)
        dr.text((vi * S + 10, 8), "%s  blue=fitted gray=base red=source" % name, fill=(0, 0, 0))
    out = args.out or p(fit, "view.png")
    img.save(out)
    print("wrote", out)


if __name__ == "__main__":
    main()