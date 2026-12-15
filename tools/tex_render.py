# -*- coding: utf-8 -*-
"""Per-pixel textured software renderer for the sock line (perspective, z-buffered).

The flat per-triangle colour used by the quick look tools hides fabric detail: a smooth
gradient survives it, an argyle lattice turns into noise.  This one interpolates UV across
each triangle and samples the atlas bilinearly, which is the only way to judge whether a
texture transfer is continuous.

    python work/socks/tex_render.py --atlas work/socks/tex/tex_pad.png \
        --body work/verify/body.npz --sock work/socks/mod_R.npz --sock work/socks/mod_L.npz \
        --views legs,ankleL --out work/socks/render --tag tex
"""
import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mw.core import mesh as hm  # noqa: E402

SKIN = np.array([228, 196, 180], float)


def bilinear(atlas, u, v):
    H, W = atlas.shape[:2]
    x = (u % 1.0) * (W - 1)
    y = (1.0 - v % 1.0) * (H - 1)
    x0 = np.clip(np.floor(x).astype(int), 0, W - 1)
    y0 = np.clip(np.floor(y).astype(int), 0, H - 1)
    x1 = np.clip(x0 + 1, 0, W - 1)
    y1 = np.clip(y0 + 1, 0, H - 1)
    fx = (x - x0)[:, None]
    fy = (y - y0)[:, None]
    c = (atlas[y0, x0] * (1 - fx) * (1 - fy) + atlas[y0, x1] * fx * (1 - fy) +
         atlas[y1, x0] * (1 - fx) * fy + atlas[y1, x1] * fx * fy)
    return c


def render(pieces, eye, target, fov, W, H, atlas=None, light=(-0.35, 0.75, 0.55)):
    view, e = hm.look_at(eye, target)
    img = np.full((H, W, 3), 255.0)
    zbuf = np.full((H, W), np.inf)
    f = 0.5 * H / np.tan(np.radians(fov) * 0.5)
    L = np.array(light, float)
    L /= np.linalg.norm(L)
    for V, T, UV, col, NN in pieces:
        cam = (V - e) @ view.T
        z = -cam[:, 2]
        xs = W * 0.5 + f * cam[:, 0] / z
        ys = H * 0.5 - f * cam[:, 1] / z
        N = NN if NN is not None else hm.vertex_normals(V, T)
        shade = np.clip(N @ L, 0.25, 1.0) if UV is not None else np.ones(len(V))
        for ti in range(len(T)):
            a, b, c = T[ti]
            if z[a] <= 0 or z[b] <= 0 or z[c] <= 0:
                continue
            x0 = max(0, int(np.floor(min(xs[a], xs[b], xs[c]))))
            x1 = min(W - 1, int(np.ceil(max(xs[a], xs[b], xs[c]))))
            y0 = max(0, int(np.floor(min(ys[a], ys[b], ys[c]))))
            y1 = min(H - 1, int(np.ceil(max(ys[a], ys[b], ys[c]))))
            if x1 < x0 or y1 < y0:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
            ax, bx, cx = xs[a], xs[b], xs[c]
            ay, by, cy = ys[a], ys[b], ys[c]
            d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(d) < 1e-12:
                continue
            w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / d
            w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / d
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
            if not inside.any():
                continue
            iz = w0 / z[a] + w1 / z[b] + w2 / z[c]
            with np.errstate(divide="ignore"):
                zz = 1.0 / iz
            sub = zbuf[y0:y1 + 1, x0:x1 + 1]
            better = inside & np.isfinite(zz) & (zz < sub)
            if not better.any():
                continue
            sub[better] = zz[better]
            if UV is None:
                cc = np.tile(col, (int(better.sum()), 1))
            else:
                uu = (w0[better] / z[a]) * UV[a, 0] + (w1[better] / z[b]) * UV[b, 0] + \
                     (w2[better] / z[c]) * UV[c, 0]
                vv = (w0[better] / z[a]) * UV[a, 1] + (w1[better] / z[b]) * UV[b, 1] + \
                     (w2[better] / z[c]) * UV[c, 1]
                uu = uu / (w0[better] / z[a] + w1[better] / z[b] + w2[better] / z[c])
                vv = vv / (w0[better] / z[a] + w1[better] / z[b] + w2[better] / z[c])
                cc = bilinear(atlas, uu, vv)
            sh = (w0[better] * shade[a] + w1[better] * shade[b] + w2[better] * shade[c])
            cc = cc * sh[:, None]
            sl = img[y0:y1 + 1, x0:x1 + 1]
            sl[better] = np.clip(cc, 0, 255)
    return np.clip(img, 0, 255).astype(np.uint8)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--atlas", default=None)
    ap.add_argument("--body", default="work/verify/body.npz")
    ap.add_argument("--sock", action="append", default=[])
    ap.add_argument("--out", default="work/socks/render")
    ap.add_argument("--tag", default="tex")
    ap.add_argument("--views", default="legs")
    ap.add_argument("--size", type=int, default=760)
    ap.add_argument("--sock-color", default="150,60,70")
    ap.add_argument("--no-body", action="store_true")
    ap.add_argument("--cameras", default=None,
                    help="额外相机表 json：{view名: [eye[3], target[3], fov]}，与内置 VIEWS 合并（同名覆盖）")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    atlas = None
    if a.atlas:
        atlas = np.asarray(Image.open(a.atlas).convert("RGB"), float)

    VIEWS = {
        "legs": ((0.0, 0.45, 0.95), (0.0, 0.28, 0.0), 30.0),
        "full": ((0.0, 0.78, 1.55), (0.0, 0.40, 0.0), 30.0),
        "footS": ((0.55, 0.16, 0.02), (0.09, 0.05, 0.0), 26.0),
        "footF": ((0.10, 0.13, 0.55), (0.09, 0.05, 0.03), 26.0),
        "sole": ((0.09, -0.55, 0.02), (0.09, 0.06, 0.0), 30.0),
        "ankleL": ((-0.42, 0.42, 0.52), (-0.085, 0.17, 0.0), 26.0),
        # right-leg counterparts of the ankle / leg cameras (mirror x onto +0.09)
        "ankleR": ((0.42, 0.42, 0.52), (0.085, 0.17, 0.0), 26.0),
        "legR": ((0.95, 0.62, 0.55), (0.06, 0.45, 0.0), 30.0),
        # left-leg side views: legL frames the whole limb; legL_up is the T03 upper segment
        # (garter band / bows at y 0.69-0.82, knee rings at 0.34) seen from outside-left.
        "legL": ((-0.95, 0.62, 0.55), (-0.06, 0.45, 0.0), 30.0),
        # legL_up: the T03 upper segment (knee rings y~0.35 up to garter bows y~0.82) framed
        # on the LEFT thigh from outside-left; target at mid-thigh so both bands are in frame.
        "legL_up": ((-0.72, 0.55, -0.10), (-0.085, 0.55, -0.03), 22.0),
        # debug-only views for the lead's camera check (probe tag):
        "dbg_front": ((-0.085, 0.60, 0.85), (-0.085, 0.55, 0.0), 24.0),
        "dbg_back": ((-0.085, 0.60, -0.85), (-0.085, 0.55, 0.0), 24.0),
        "dbg_left": ((-0.85, 0.60, -0.03), (-0.085, 0.55, -0.03), 24.0),        # the left foot needs its own cameras: the foot views above aim at x = +0.09
        "footSL": ((-0.55, 0.16, 0.02), (-0.09, 0.05, 0.0), 26.0),
        "footFL": ((-0.10, 0.13, 0.55), (-0.09, 0.05, 0.03), 26.0),
        "soleL": ((-0.09, -0.55, 0.02), (-0.09, 0.06, 0.0), 30.0),
        "leg": ((-0.95, 0.62, 0.55), (-0.06, 0.45, 0.0), 30.0),
        "top": ((0.0, 0.95, 0.55), (0.10, 0.76, 0.0), 26.0),
        "back": ((0.0, 0.62, -1.05), (0.0, 0.35, 0.0), 30.0),
        "icon": ((0.02, 0.34, 0.75), (0.0, 0.13, 0.0), 26.0),
    }
    if a.cameras:
        with open(a.cameras, encoding="utf-8") as f:
            extra = json.load(f)
        for k2, v2 in extra.items():
            VIEWS[k2] = (tuple(v2[0]), tuple(v2[1]), float(v2[2]))

    pieces = []
    if not a.no_body:
        b = hm.load_npz(a.body)
        pieces.append((b["V"], b["T"], None, SKIN, None))
    sockcol = np.array([float(x) for x in a.sock_color.split(",")])
    for p in a.sock:
        d = np.load(p, allow_pickle=True)
        V = d["positions"].astype(float)
        T = d["triangles"].astype(int).reshape(-1, 3)
        UV = d["uv0"].astype(float) if ("uv0" in d.files and atlas is not None) else None
        NN = d["normals"].astype(float) if "normals" in d.files else None
        pieces.append((V, T, UV, sockcol, NN))

    for name in a.views.split(","):
        eye, target, fov = VIEWS[name]
        img = render(pieces, np.array(eye), np.array(target), fov, a.size, a.size, atlas=atlas)
        out = os.path.join(a.out, "%s_%s.png" % (a.tag, name))
        Image.fromarray(img).save(out)
        print("VIEW %-7s -> %s" % (name, out))


if __name__ == "__main__":
    main()
