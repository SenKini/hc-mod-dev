# -*- coding: utf-8 -*-
"""出 R5 离线预检图：r5_legs（整腿）、r5_cuff（袜口剖面+特写）、r5_ring（R3 包 vs 终稿，同机位）。"""
import json
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, "tools")
import tex_render as TR

MESH = "work/socks/pkg/sock_mesh.json"
W = H = 900
EYE_LEGS = np.array([0.0, 0.62, -1.05])
TGT_LEGS = np.array([0.0, 0.40, 0.0])
W_CUF, H_CUF = 700, 700


def old_verts():
    d = json.load(open("work/view/old_r3_snap.json", encoding="utf-8"))
    for n in d["nodes"]:
        r = n.get("renderer") or {}
        if "verticesLocal" in r:
            return np.array(r["verticesLocal"], float).reshape(-1, 3)
    raise SystemExit("no verts in old snapshot")


def rim_profile(V, T, band=0.030):
    E = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    u, c = np.unique(E, axis=0, return_counts=True)
    idx = np.unique(u[c == 1].reshape(-1))
    P = V[idx]
    P = P[P[:, 1] > P[:, 1].max() - band]
    cen = P[:, [0, 2]].mean(0)
    th = np.arctan2(P[:, 2] - cen[1], P[:, 0] - cen[0])
    b = ((np.degrees(th) % 360) // 15).astype(int) % 24
    prof = np.full(24, np.nan)
    for k in range(24):
        m = b == k
        if m.any():
            prof[k] = P[m, 1].max() * 1000
    ok = ~np.isnan(prof)
    prof = np.interp(np.arange(24), np.arange(24)[ok], prof[ok], period=24)
    prof -= prof.mean()
    return np.roll(prof, -int(np.argmax(prof)))


def chart(ps, pm, out):
    w, h = 900, 340
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    lo = min(ps.min(), pm.min()) - 2
    hi = max(ps.max(), pm.max()) + 2

    def y(v):
        return int(h - 30 - (v - lo) / (hi - lo) * (h - 60))

    for i in range(25):
        x = 40 + i * (w - 70) / 24
        d.line([(x, h - 30), (x, h - 26)], fill=(160, 160, 160))
    d.text((44, 8), "red = source src_right    blue = this build (24 x 15 deg, mean-removed, mm)",
           fill=(0, 0, 0))
    for prof, col in ((ps, (220, 0, 0)), (pm, (0, 60, 220))):
        pts = [(40 + i * (w - 70) / 24, y(prof[i])) for i in range(24)]
        d.line(pts + [pts[0]], fill=col, width=2)
        for p in pts:
            d.ellipse([p[0] - 2, p[1] - 2, p[0] + 2, p[1] + 2], fill=col)
    img.save(out)
    return img


def main():
    m = json.load(open(MESH, encoding="utf-8"))
    T = np.array(m["triangles"], int).reshape(-1, 3)
    UV = np.array(m["uv0"], float).reshape(-1, 2)
    atlas = np.asarray(Image.open("work/socks/tex/tex_pad.png").convert("RGB")).astype(np.float32) / 255

    new = np.array(m["positions"], float).reshape(-1, 3)
    old = old_verts()
    body = np.load("work/socks/pose_body.npz")
    bodyp = (body["positions"], body["triangles"].reshape(-1, 3), None,
             np.array([228, 196, 180], float), None)
    sockcol = np.array([255, 255, 255], float)

    def legs(V, out):
        img = TR.render([bodyp, (V, T, UV, sockcol, None)], EYE_LEGS, TGT_LEGS, 34.0, W, H,
                        atlas=atlas)
        Image.fromarray(np.asarray(img).astype("uint8")).save(out)
        return Image.open(out)

    a = legs(old, "work/view/legs/r5_old.png")
    b = legs(new, "work/view/legs/r5_new.png")
    sheet = Image.new("RGB", (W * 2 + 10, H), (255, 255, 255))
    sheet.paste(a, (0, 0))
    sheet.paste(b, (W + 10, 0))
    sheet.save("out/acceptance/r5_ring.png")
    print("-> out/acceptance/r5_ring.png（左 R3 包，右 终稿）")

    src = json.load(open("work/socks/src_right.json", encoding="utf-8"))
    Vs = np.array(src["verts"], float)
    Ts = np.array(src.get("tris") or src.get("triangles"), int).reshape(-1, 3)
    Vs = np.c_[Vs[:, 0], Vs[:, 2], -Vs[:, 1]]
    ps = rim_profile(Vs, Ts)
    pm = rim_profile(new[:4123], np.array(m["triangles"], int).reshape(-1, 3)[:7864])
    ch = chart(ps, pm, "work/view/legs/r5_profile_chart.png")
    print("源件剖面", np.round(ps, 1), "\n本件剖面", np.round(pm, 1))

    atlas2 = np.ones((8, 8, 3), np.float32) * 0.95
    tiles = []
    for eye, tgt in ((np.array([0.0, 0.79, -0.55]), np.array([0.0, 0.775, 0.0])),
                     (np.array([-0.55, 0.79, 0.0]), np.array([0.0, 0.775, 0.0]))):
        img = TR.render([(new[:4123], T[:7864], UV[:4123], sockcol, None)], eye, tgt, 30.0,
                        W_CUF, H_CUF, atlas=atlas2)
        tiles.append(Image.fromarray(np.asarray(img).astype("uint8")))
    sheet2 = Image.new("RGB", (W_CUF * 2 + 10, H_CUF + 340), (255, 255, 255))
    sheet2.paste(ch, (10, 0))
    sheet2.paste(tiles[0], (10, 340))
    sheet2.paste(tiles[1], (W_CUF + 20, 340))
    sheet2.save("out/acceptance/r5_cuff.png")
    print("-> out/acceptance/r5_cuff.png")

    Image.open("work/view/legs/pose_legs.png/pose_legs_legs.png").save("out/acceptance/r5_legs.png")
    print("-> out/acceptance/r5_legs.png")


if __name__ == "__main__":
    main()
