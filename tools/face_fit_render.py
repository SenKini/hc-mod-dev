# -*- coding: utf-8 -*-
"""Offline skinned render of the game head with an optional shape-table delta applied.

Purpose: iterate the face fit without going in-game. The framing is deliberately identical to
`out/hc/src/ref/*.png` (1024², ortho, 0.1835 mm/px, centred on head-local (0, 66.5) mm) so the two
can be diffed or overlaid pixel for pixel.

usage:
  python tools/face_fit_render.py --out out/hc/fit/render_now.png
  python tools/face_fit_render.py --delta out/hc/fit/delta_hanabi.json --out out/hc/fit/render_delta.png
  python tools/face_fit_render.py --delta ... --view side|three --out ...
"""
import argparse
import json
import os

import numpy as np
from PIL import Image

GAME_NPZ = "out/hc/game/head/head_mesh.npz"
GAME_BONES = "out/hc/game/head/bones.json"

RES = 1024
MMPX = 0.1835          # mm per pixel, same as out/hc/src/ref
CY = 66.5              # head-local y (mm) at image centre


def quat_to_mat(q):
    x, y, z, w = q
    n = np.sqrt(x * x + y * y + z * z + w * w)
    if n < 1e-12:
        return np.eye(3)
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def trs(loc, rot, scl):
    M = np.eye(4)
    M[:3, :3] = quat_to_mat(rot) @ np.diag(scl)
    M[:3, 3] = loc
    return M


def world_matrices(bones, local_override=None):
    """local_override: {bone: (loc, rot, scl)} replaces the rest TRS."""
    local = {}
    for n, b in bones.items():
        loc = np.array(b["localPosition"], float)
        rot = np.array(b["localRotation"], float)
        scl = np.array(b["localScale"], float)
        if local_override and n in local_override:
            d = local_override[n]
            loc = loc + np.array(d.get("dp", [0, 0, 0]), float)
            # dp is in the parent frame; dr/ds are in the bone's own axes
            if any(d.get("dr", [0, 0, 0])):
                rx, ry, rz = [np.radians(x) for x in d["dr"]]
                cx, sx = np.cos(rx / 2), np.sin(rx / 2)
                cy, sy = np.cos(ry / 2), np.sin(ry / 2)
                cz, sz = np.cos(rz / 2), np.sin(rz / 2)
                q = np.array([sx * cy * cz - cx * sy * sz, cx * sy * cz + sx * cy * sz,
                              cx * cy * sz - sx * sy * cz, cx * cy * cz + sx * sy * sz])
                rot = rot + q
            scl = scl * np.array(d.get("ds", [1, 1, 1]), float)
        local[n] = trs(loc, rot, scl)
    world = {}
    def solve(n):
        if n in world:
            return world[n]
        b = bones[n]
        p = b["parent"]
        world[n] = local[n] if p is None else solve(p) @ local[n]
        return world[n]
    for n in bones:
        solve(n)
    return world


def skin(g, world, part):
    V = g["V_" + part].astype(np.float64)
    W = g["W_" + part].astype(np.float64)
    WI = g["WI_" + part].astype(np.int64)
    BP = g["BP_" + part].astype(np.float64)
    BN = [str(x) for x in g["B_" + part]]
    out = np.zeros_like(V)
    wsum = np.zeros(len(V))
    M = np.stack([world[n] if n in world else np.eye(4) for n in BN])  # (nb,4,4)
    for k in range(W.shape[1]):
        w = W[:, k]
        sel = w > 1e-6
        if not sel.any():
            continue
        m = M[WI[sel, k]] @ BP[WI[sel, k]]
        v = np.concatenate([V[sel], np.ones((sel.sum(), 1))], axis=1)[:, :, None]
        out[sel] += (m @ v)[:, :3, 0] * w[sel, None]
        wsum[sel] += w[sel]
    nz = wsum > 1e-6
    out[nz] /= wsum[nz, None]
    out[~nz] = V[~nz]
    return out


def project(P, view):
    """head-local metres -> pixel (u,v) + depth."""
    mm = P * 1000.0
    if view == "front":
        u = RES / 2 + mm[:, 0] / MMPX
        v = RES / 2 - (mm[:, 1] - CY) / MMPX
        d = mm[:, 2]
    elif view == "three":
        a = np.radians(32.0)
        x = mm[:, 0] * np.cos(a) - mm[:, 2] * np.sin(a)
        z = mm[:, 0] * np.sin(a) + mm[:, 2] * np.cos(a)
        u = RES / 2 + x / MMPX
        v = RES / 2 - (mm[:, 1] - CY) / MMPX
        d = z
    else:  # side, from +x looking -x  (source ref "left" looks from -x; mirrored on purpose)
        u = RES / 2 - mm[:, 2] / MMPX
        v = RES / 2 - (mm[:, 1] - CY) / MMPX
        d = -mm[:, 0]
    return u, v, d


PARTS = [
    ("cf_O_face", (0.98, 0.85, 0.82)),
    ("cf_O_mayuge", (0.25, 0.15, 0.12)),
    ("cf_O_eyelash_up", (0.15, 0.10, 0.10)),
    ("cf_O_hitomi_L", (0.25, 0.45, 0.85)),
    ("cf_O_hitomi_R", (0.25, 0.45, 0.85)),
    ("cf_O_eyelid", (0.85, 0.65, 0.75)),
    ("cf_O_tooth", (0.95, 0.95, 0.95)),
    ("o_tango", (0.85, 0.45, 0.50)),
]


def render(V, T, view, bg=(0.72, 0.72, 0.72), base=(0.98, 0.85, 0.82), target=None):
    """Rasterise V/T into `target` = (img, zbuf). One shared z-buffer keeps the parts in order."""
    u, v, d = project(V, view)
    if target is None:
        img = np.zeros((RES, RES, 3), np.float32) + np.array(bg, np.float32)
        zb = np.full((RES, RES), -1e9, np.float32)
    else:
        img, zb = target
    # lamp from camera, slightly up-left
    L = np.array([-0.35, 0.45, 1.0]); L /= np.linalg.norm(L)
    for t in T:
        i0, i1, i2 = int(t[0]), int(t[1]), int(t[2])
        p = np.array([[u[i0], v[i0]], [u[i1], v[i1]], [u[i2], v[i2]]])
        dz = np.array([d[i0], d[i1], d[i2]])
        x0, y0 = np.floor(p.min(0)).astype(int)
        x1, y1 = np.ceil(p.max(0)).astype(int)
        x0, y0 = max(x0, 0), max(y0, 0)
        x1, y1 = min(x1, RES - 1), min(y1, RES - 1)
        if x1 < x0 or y1 < y0:
            continue
        A = np.array([[p[1, 0] - p[0, 0], p[2, 0] - p[0, 0]],
                      [p[1, 1] - p[0, 1], p[2, 1] - p[0, 1]]])
        det = A[0, 0] * A[1, 1] - A[0, 1] * A[1, 0]
        if abs(det) < 1e-9:
            continue
        ai = np.linalg.inv(A)
        xs, ys = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
        px = xs - p[0, 0]; py = ys - p[0, 1]
        l1 = ai[0, 0] * px + ai[0, 1] * py
        l2 = ai[1, 0] * px + ai[1, 1] * py
        l0 = 1.0 - l1 - l2
        inside = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6)
        if not inside.any():
            continue
        zz = l0 * dz[0] + l1 * dz[1] + l2 * dz[2]
        sub = zb[y0:y1 + 1, x0:x1 + 1]
        upd = inside & (zz > sub)
        if not upd.any():
            continue
        n = np.cross(np.array([p[1, 0] - p[0, 0], p[1, 1] - p[0, 1], 0.0]),
                     np.array([p[2, 0] - p[0, 0], p[2, 1] - p[0, 1], 0.0]))
        # normal in 3D for shading
        n3 = np.array([n[0], n[1], 0.02])
        if n3[2] < 0 and view != "side":
            n3 = -n3
        n3 /= (np.linalg.norm(n3) + 1e-9)
        sh = 0.55 + 0.45 * max(0.0, float(np.dot(n3, L)))
        col = np.array(base) * sh
        sub[upd] = zz[upd]
        img[y0:y1 + 1, x0:x1 + 1][upd] = col
    return (img, zb)


def outline(path):
    """Green outline of a 1024² mask/alpha image (used to overlay the source head)."""
    im = Image.open(path).convert("RGBA")
    a = np.array(im)[:, :, 3]
    if a.min() == 255:
        rgb = np.array(im.convert("RGB"))
        a = (np.abs(rgb.astype(int) - rgb[0, 0].astype(int)).sum(2) > 8).astype(np.uint8) * 255
    m = a > 32
    e = np.zeros_like(m)
    e[1:-1, 1:-1] = m[1:-1, 1:-1] & ~(m[:-2, 1:-1] & m[2:, 1:-1] & m[1:-1, :-2] & m[1:-1, 2:])
    return e


def load_delta(path):
    d = json.load(open(path, encoding="utf-8"))
    out = {}
    for k, v in d.items():
        if k.startswith("_"):
            continue
        v = list(v) + [0] * (9 - len(v))
        out[k] = {"dp": v[0:3], "dr": v[3:6], "ds": v[6:9] if any(v[6:9]) is not None else [1, 1, 1]}
        if not any(out[k]["ds"]):
            out[k]["ds"] = [1, 1, 1]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--delta", default=None)
    ap.add_argument("--view", default="front", choices=["front", "side", "three"])
    ap.add_argument("--parts", default=None, help="comma list; default = skin+features")
    ap.add_argument("--outline", default=None, help="1024² PNG whose silhouette is drawn in green")
    ap.add_argument("--out", default="out/hc/fit/render.png")
    a = ap.parse_args()

    g = np.load(GAME_NPZ, allow_pickle=True)
    B = json.load(open(GAME_BONES, encoding="utf-8"))
    bones = B["bones"]
    ov = load_delta(a.delta) if a.delta else None
    world = world_matrices(bones, ov)
    if ov:
        print("applying %d bones: %s" % (len(ov), ", ".join(sorted(ov))))

    if a.parts:
        parts = [(p.strip(), (0.98, 0.85, 0.82)) for p in a.parts.split(",")]
    else:
        parts = PARTS
    img = np.zeros((RES, RES, 3), np.float32) + np.array((0.72, 0.72, 0.72), np.float32)
    zbuf = np.full((RES, RES), -1e9, np.float32)
    for part, col in parts:
        V = skin(g, world, part)
        T = g["T_" + part]
        render(V, T, a.view, base=col, target=(img, zbuf))
    if a.outline and os.path.exists(a.outline):
        e = outline(a.outline)
        img[e] = np.array((0.1, 0.9, 0.2), np.float32)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).save(a.out)
    print("wrote", a.out)


if __name__ == "__main__":
    main()