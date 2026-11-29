# -*- coding: utf-8 -*-
"""fit_view.py — orthographic software render of head + hair meshes (numpy z-buffer).

Purpose: judge visually/quantitatively whether the hair covers the scalp and where
skin shows through / gaps appear, without launching the game.

Usage:
  fit_view.py --head A.npz [--head2 B.npz] [--hair f.npz] [--hair2 b.npz]
              --out DIR [--tag name] [--hair-off 0,-0.0281,-0.0055]

All inputs are mesh-space npz from geom_dump.py. Hair meshes are shifted into head
space by --hair-off (the prefab-root local translation of the hair bundle).
Views rendered (camera looks along -axis at the model, Y up):
  front (+Z), back (-Z), left (-X), right (+X), top (+Y), q34 (+Z+... )
Colors: head=skin, hair=dark brown. Pixels count per material for coverage stats.
"""
import argparse, os
import numpy as np
from PIL import Image

SKIN = (238, 206, 188)
SKIN2 = (200, 160, 150)
HAIR = (70, 50, 45)
HAIR2 = (40, 28, 26)
BG = (255, 255, 255)


def rot_for(view):
    """Return (Rcam, name) mapping world->camera coords: cam x right, y up, z toward viewer."""
    # rows = (right, up, near); near = -viewdir, so +cam z is closest to the camera
    if view == "front":
        R = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
    elif view == "back":
        R = np.array([[-1, 0, 0], [0, 1, 0], [0, 0, -1]], float)
    elif view == "left":
        R = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], float)
    elif view == "right":
        R = np.array([[0, 0, -1], [0, 1, 0], [1, 0, 0]], float)
    elif view == "top":
        R = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)
    elif view == "q34":
        # front-left three-quarter: orbit the camera 35 deg around Y
        a = np.deg2rad(35)
        Rz = np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
        R = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1]], float) @ Rz
    else:
        raise SystemExit("bad view " + view)
    return R


def render(meshes, R, W, center, span, shade="flat"):
    """meshes: list of (verts Nx3, tris Mx3, color, color2). Returns (img, idbuf)."""
    img = np.zeros((W, W, 3), np.uint8)
    img[:, :] = BG
    zbuf = np.full((W, W), -1e9, float)
    idbuf = np.zeros((W, W), np.uint8)
    scale = W / span
    for mi, (v, t, c, c2) in enumerate(meshes):
        if v is None or len(t) == 0:
            continue
        p = (v - center) @ R.T  # camera coords: x right, y up, z toward viewer
        sx = p[:, 0] * scale + W / 2
        sy = -p[:, 1] * scale + W / 2
        sz = p[:, 2]
        tri = t.reshape(-1, 3)
        X = sx[tri]
        Y = sy[tri]
        Z = sz[tri]
        minx = np.clip(np.floor(X.min(1)).astype(int), 0, W - 1)
        maxx = np.clip(np.ceil(X.max(1)).astype(int), 0, W - 1)
        miny = np.clip(np.floor(Y.min(1)).astype(int), 0, W - 1)
        maxy = np.clip(np.ceil(Y.max(1)).astype(int), 0, W - 1)
        # bounding-box rejection
        keep = (maxx >= minx) & (maxy >= miny) & (maxx < W) & (maxy < W)
        for ti in np.nonzero(keep)[0]:
            x0, x1, y0, y1 = minx[ti], maxx[ti], miny[ti], maxy[ti]
            xs = np.arange(x0, x1 + 1) + 0.5
            ys = np.arange(y0, y1 + 1) + 0.5
            if len(xs) == 0 or len(ys) == 0:
                continue
            gx, gy = np.meshgrid(xs, ys)
            ax, bx, cx = X[ti]
            ay, by, cy = Y[ti]
            d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(d) < 1e-12:
                continue
            w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / d
            w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / d
            w2 = 1 - w0 - w1
            inside = (w0 >= -0.02) & (w1 >= -0.02) & (w2 >= -0.02)
            if not inside.any():
                continue
            z = w0 * Z[ti][0] + w1 * Z[ti][1] + w2 * Z[ti][2]
            sub = zbuf[y0:y1 + 1, x0:x1 + 1]
            better = inside & (z > sub)
            if not better.any():
                continue
            sub[better] = z[better]
            region = img[y0:y1 + 1, x0:x1 + 1]
            if shade == "normal":
                # simple face-normal shading for readability
                n = np.cross(v[tri[ti]][1] - v[tri[ti]][0], v[tri[ti]][2] - v[tri[ti]][0])
                ln = np.linalg.norm(n)
                n = n / ln if ln > 0 else np.array([0, 0, 1.0])
                lit = np.clip(0.35 + 0.65 * abs(n @ np.array([0.3, 0.4, 0.85])), 0, 1)
                col = tuple(int(c[i] * lit) for i in range(3))
            else:
                col = c
            region[better] = col
            idr = idbuf[y0:y1 + 1, x0:x1 + 1]
            idr[better] = mi + 1
    return img, idbuf


def load(path):
    if not path or not os.path.exists(path):
        return None, None
    z = np.load(path)
    return z["positions"], z["triangles"].reshape(-1, 3).astype(np.int64)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--head", required=True)
    ap.add_argument("--head2", default=None)
    ap.add_argument("--hair", default=None)
    ap.add_argument("--hair2", default=None)
    ap.add_argument("--hair-off", default="0,-0.0281,-0.0055")
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="fit")
    ap.add_argument("--views", default="front,back,left,right,top,q34")
    ap.add_argument("--size", type=int, default=700)
    ap.add_argument("--span", type=float, default=0.42)
    ap.add_argument("--center", default="0,0.08,0")
    ap.add_argument("--shade", default="flat")
    args = ap.parse_args()

    off = np.array([float(x) for x in args.hair_off.split(",")])
    center = np.array([float(x) for x in args.center.split(",")])
    meshes = []
    names = []
    hv, ht = load(args.head)
    if hv is not None:
        meshes.append((hv, ht, SKIN, SKIN))
        names.append("head")
    if args.head2:
        v, t = load(args.head2)
        if v is not None:
            meshes.append((v, t, SKIN2, SKIN2))
            names.append("head2")
    for key in ("hair", "hair2"):
        p = getattr(args, key)
        if p:
            v, t = load(p)
            if v is not None:
                meshes.append((v + off, t, HAIR if key == "hair" else HAIR2,
                               HAIR if key == "hair" else HAIR2))
                names.append(key)

    os.makedirs(args.out, exist_ok=True)
    stats = {}
    for view in args.views.split(","):
        R = rot_for(view)
        img, idbuf = render(meshes, R, args.size, center, args.span, args.shade)
        out = os.path.join(args.out, "%s_%s.png" % (args.tag, view))
        Image.fromarray(img).save(out)
        cnt = {names[i]: int((idbuf == i + 1).sum()) for i in range(len(names))}
        stats[view] = cnt
        print("VIEW %-6s -> %s  %s" % (view, out, cnt))
    # how much of the head's silhouette is exposed when hair present
    if "head" in names and len(meshes) > 1:
        print("NOTE: pixel counts are of the *visible* surface after z-buffering.")


if __name__ == "__main__":
    main()
