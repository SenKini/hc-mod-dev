# -*- coding: utf-8 -*-
"""Verify a placed HC hair set: sinking (into the scalp), floating (gap to the scalp) and
off-body (tails through the shoulders/back), then render the set on the game head+body.

Numbers first, pictures second: the render is for the eye, the numbers are the gate.

usage:
  python tools/hair_check.py --fit work/hair/fit/f.json --fit work/hair/fit/b.json \
      --head work/hair/src/hc_face.npz --body work/hair/src/hc_body.npz \
      --head-bone work/hair/src/hc_head_bone.json --out work/hair/check \
      [--view work/hair/view/set] [--size 800]
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mw.core import mesh as hm


def load_npz(p):
    d = np.load(p, allow_pickle=True)
    V = np.asarray(d["positions"], dtype=np.float64)
    T = np.asarray(d["triangles"], dtype=np.int64)
    if T.ndim == 1:
        T = T.reshape(-1, 3)
    return V, T


def load_fit(p):
    d = json.load(open(p, encoding="utf-8"))
    V = np.asarray(d.get("positions", d.get("verts")), dtype=np.float64)
    T = np.asarray(d.get("triangles", d.get("tris")), dtype=np.int64).reshape(-1, 3)
    UV = np.asarray(d.get("uv0", d.get("uv")), dtype=np.float64)
    return V, T, UV


def tri_colors(tex_png, uv, tris):
    img = np.asarray(Image.open(tex_png).convert("RGB"), dtype=np.float64) / 255.0
    h, w = img.shape[:2]
    tris = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    cu = uv[tris][:, :, 0].mean(axis=1)
    cv = uv[tris][:, :, 1].mean(axis=1)
    x = np.clip((cu * (w - 1)).astype(int), 0, w - 1)
    y = np.clip(((1.0 - cv) * (h - 1)).astype(int), 0, h - 1)
    return img[y, x]


def sunk_stats(d, cap=0.05):
    """Penetration that means something: the nearest surface must be close (<= cap).

    A vertex 20 cm from the nearest triangle is "inside" only because the reference mesh is
    open there (the game body has no head, the head has no neck), and counting it would hide
    the real cases."""
    pen = (d < -0.0005) & (np.abs(d) <= cap)
    return {"sunk_verts": int(pen.sum()),
            "max_sink_mm": float(d[pen].min() * 1000) if pen.any() else 0.0,
            "min_mm": float(d.min() * 1000),
            "p1_mm": float(np.percentile(d, 1) * 1000),
            "p5_mm": float(np.percentile(d, 5) * 1000),
            "p50_mm": float(np.percentile(d, 50) * 1000),
            "near_verts": int((np.abs(d) < 0.0015).sum())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", action="append", required=True, help="fit json (head-local), repeatable")
    ap.add_argument("--tex", action="append", default=[], help="texture per --fit, same order")
    ap.add_argument("--head", required=True)
    ap.add_argument("--body", default=None)
    ap.add_argument("--head-bone", default=None, help="json with the head bone's character position")
    ap.add_argument("--out", required=True, help="prefix for check.json")
    ap.add_argument("--view", default=None, help="prefix for the renders")
    ap.add_argument("--size", type=int, default=800)
    ap.add_argument("--dist", type=float, default=None, help="camera distance; default fits the set")
    ap.add_argument("--views", default="front,left,back,right,q34,top")
    a = ap.parse_args()

    Vh, Th = load_npz(a.head)
    qh = hm.SurfaceQuery(Vh, Th)
    Vbody, Tbody = (None, None)
    if a.body:
        Vb, Tb = load_npz(a.body)
        off = np.zeros(3)
        if a.head_bone:
            hb = json.load(open(a.head_bone, encoding="utf-8"))
            off = np.asarray(hb["cf_j_head"], dtype=np.float64)
        Vbody, Tbody = Vb - off, Tb
        qb = hm.SurfaceQuery(Vbody, Tbody)

    fits, res = [], []
    for i, fp in enumerate(a.fit):
        V, T, UV = load_fit(fp)
        fits.append((V, T, UV, a.tex[i] if i < len(a.tex) else None))
        dh, cph, nrmh, tih = qh.signed(V)
        rec = {"fit": os.path.abspath(fp), "verts": int(len(V)), "tris": int(len(T)),
               "bbox": [np.round(V.min(0), 4).tolist(), np.round(V.max(0), 4).tolist()],
               "head": sunk_stats(dh)}
        if Vbody is not None:
            db, cpb, nrmb, tib = qb.signed(V)
            rec["body"] = sunk_stats(db)
        res.append(rec)

    print("CHECK> %d hair parts" % len(res))
    gate = True
    for r in res:
        h = r["head"]
        flag = "PASS"
        if h["sunk_verts"] or h["max_sink_mm"] < -0.5:
            flag = "HARD"
            gate = False
        print("  %-58s %s" % (os.path.basename(r["fit"]), flag))
        print("     head: sink %d verts (%.2f mm) | clearance p1 %.1f p5 %.1f p50 %.1f mm | near(<1.5mm) %d"
              % (h["sunk_verts"], h["max_sink_mm"], h["p1_mm"], h["p5_mm"], h["p50_mm"], h["near_verts"]))
        if "body" in r:
            b = r["body"]
            fl = "PASS" if b["sunk_verts"] == 0 else "HARD"
            if b["sunk_verts"]:
                gate = False
            print("     body: sink %d verts (%.2f mm)  %s" % (b["sunk_verts"], b["max_sink_mm"], fl))

    json.dump(res, open(a.out + "_check.json", "w", encoding="utf-8"), indent=1)
    print("CHECK> %s -> %s" % ("PASS" if gate else "HARD", a.out + "_check.json"))

    if a.view:
        # 预览只出「头 + 发」：素体一概不画；取景按头的 bbox 定，长马尾自然出画（不切几何——
        # 按高度横切会在马尾上留一道齐口，看着像模型被剪断）。
        Vs, Ts, cols = [], [], []
        base = 0
        Vs.append(Vh)
        Ts.append(Th)
        cols.append(np.tile([0.78, 0.74, 0.72], (len(Th), 1)))
        base = len(Vh)
        for V, T, UV, tex in fits:
            c = tri_colors(tex, UV, T) if tex else np.tile([0.35, 0.3, 0.32], (len(T), 1))
            Vs.append(V)
            Ts.append(T + base)
            cols.append(c)
            base += len(V)
        V = np.vstack(Vs)
        T = np.vstack(Ts)
        col = np.vstack(cols)
        # The distance is derived from the FOV: half-height at distance d is d*tan(fov/2), and a
        # camera closer than the subject makes the perspective divide blow up into fans.
        FOV = 30.0
        lo_h, hi_h = Vh.min(0), Vh.max(0)
        h = float(hi_h[1] - lo_h[1])
        ctr = (lo_h + hi_h) / 2.0
        ctr[1] -= 0.20 * h                      # 往下让一点，带进脖颈与肩头
        frame_h = 2.1 * h                       # 头占画面约一半，其余给刘海与马尾
        dist = a.dist if a.dist else (frame_h / 2.0) / np.tan(np.radians(FOV / 2.0))
        print("VIEW> center %s dist %.2f m" % (np.round(ctr, 3), dist))
        os.makedirs(os.path.dirname(os.path.abspath(a.view)), exist_ok=True)
        for name in a.views.split(","):
            yaw, pitch = {"front": (0, 0), "left": (90, 0), "back": (180, 0), "right": (-90, 0),
                          "q34": (35, 10), "top": (0, 80)}[name]
            view, eye = hm.orbit_view(yaw, pitch, ctr, dist)
            img = hm.rasterize(V, T, view, eye, 30.0, a.size, a.size, face_color=col)
            p = "%s_%s.png" % (a.view, name)
            hm.save_png(p, img["rgb"])
            print("VIEW>", p)


if __name__ == "__main__":
    main()