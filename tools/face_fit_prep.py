# -*- coding: utf-8 -*-
"""Measure matching facial landmarks on the game head and on the source head, in head-local space.

Frame: x = right, y = up, z = forward, origin = the head prefab root (`p_cf_jm_head_00`, which is
instantiated under `cf_j_head`, so the prefab's own space *is* head-bone space). Metres.
Source mesh (Blender: x right, y back, z up) is mapped to that frame with
    p = (src.x, src.z - 1.2002, -(src.y) + 0.0147)      # 1.2002 / 0.0147 = the 頭 bone origin
i.e. the same "subtract the head bone origin" rule both rigs need.

usage: python tools/face_fit_prep.py
"""
import json
import os
from collections import defaultdict

import numpy as np

GAME_NPZ = "out/hc/game/head/head_mesh.npz"
SRC_NPZ = "out/hc/src/head_src.npz"
SRC_HEAD_ORIGIN = np.array([0.0, 0.0147, 1.2002])   # 頭 bone head, Blender coords (m)


def mm(v):
    if np.isscalar(v):
        return round(float(v) * 1000, 2)
    return [round(float(x) * 1000, 2) for x in v]


def boundary_loops(T):
    cnt = defaultdict(int)
    for t in T:
        for k in range(3):
            a, b = int(t[k]), int(t[(k + 1) % 3])
            cnt[(min(a, b), max(a, b))] += 1
    adj = defaultdict(list)
    for (a, b), c in cnt.items():
        if c == 1:
            adj[a].append(b)
            adj[b].append(a)
    seen, loops = set(), []
    for s in list(adj):
        if s in seen:
            continue
        loop, cur, prev = [s], s, None
        seen.add(s)
        while True:
            nx = [x for x in adj[cur] if x != prev and x not in seen]
            if not nx:
                break
            prev, cur = cur, nx[0]
            seen.add(cur)
            loop.append(cur)
        if len(loop) >= 6:
            loops.append(loop)
    return loops


def region_stats(P, tag, out):
    out[tag] = dict(n=int(len(P)), centre=mm(P.mean(0)), lo=mm(P.min(0)), hi=mm(P.max(0)),
                    ext=mm(P.max(0) - P.min(0)))


def main():
    g = np.load(GAME_NPZ, allow_pickle=True)
    V = g["V_cf_O_face"].astype(np.float64)
    T = g["T_cf_O_face"]
    UV = g["UV_cf_O_face"]
    print("== game cf_O_face  V=%d T=%d" % (len(V), len(T)))
    print("   bbox %s .. %s mm  ext %s" % (mm(V.min(0)), mm(V.max(0)), mm(V.max(0) - V.min(0))))

    loops = boundary_loops(T)
    print("   boundary loops: %d" % len(loops))
    info = []
    for lp in loops:
        P = V[lp]
        c = P.mean(0)
        sz = P.max(0) - P.min(0)
        info.append((len(lp), c, sz, lp))
    for n, c, sz, _ in sorted(info, key=lambda x: -x[2][0])[:10]:
        print("     n=%3d centre=%s size=%s" % (n, mm(c), mm(sz)))

    # eye sockets = the two mirrored loops in the upper half with 20..48 verts
    sockets = [x for x in info if 20 <= x[0] <= 48 and x[1][1] > 0.0 and x[2][0] < 0.07 and x[2][1] < 0.05]
    sockets.sort(key=lambda x: x[1][1], reverse=True)
    print("   eye socket candidates:")
    for n, c, sz, _ in sockets[:6]:
        print("     n=%3d centre=%s size=%s" % (n, mm(c), mm(sz)))

    # mouth hole: loop near x=0, y<0
    mouths = [x for x in info if abs(x[1][0]) < 0.01 and -0.05 < x[1][1] < 0.02 and x[2][0] > 0.005]
    print("   mouth candidates:")
    for n, c, sz, _ in mouths[:6]:
        print("     n=%3d centre=%s size=%s" % (n, mm(c), mm(sz)))

    # 3D extremes
    print("   chin   (min y, |x|<5mm): %s" % mm(V[np.abs(V[:, 0]) < 0.005].min(0)))
    print("   skull  (min/max y):      %s / %s" % (mm(V.min(0)), mm(V.max(0))))
    nose = V[(np.abs(V[:, 0]) < 0.012) & (V[:, 1] > -0.01) & (V[:, 1] < 0.05)]
    print("   nose   (max z, |x|<12mm, y in [-10,50]mm): %s" % mm(nose.max(0)))

    # per-region vertex means by dominant bone (from weights)
    W = g["W_cf_O_face"]; WI = g["WI_cf_O_face"]; BN = [str(x) for x in g["B_cf_O_face"]]
    dom = WI[np.arange(len(V)), np.argmax(W, axis=1)]
    print("\n   dominant-bone regions:")
    out = {}
    for bi, name in enumerate(BN):
        sel = dom == bi
        if sel.sum() < 10:
            continue
        region_stats(V[sel], name, out)
    for k in sorted(out, key=lambda k: -out[k]["n"])[:20]:
        r = out[k]
        print("     %-20s n=%4d centre=%s ext=%s" % (k, r["n"], r["centre"], r["ext"]))

    # ---------------- source
    s = np.load(SRC_NPZ, allow_pickle=True)
    Vs = s["V"].astype(np.float64)
    mats = [str(x) for x in s["mats"]]
    vmat = s["vmat"]
    # Blender -> head-local game axes
    Ps = np.stack([Vs[:, 0],
                   Vs[:, 2] - SRC_HEAD_ORIGIN[2],
                   -Vs[:, 1] + SRC_HEAD_ORIGIN[1]], axis=1)
    print("\n== src 花火头  V=%d  (head-local, mm)" % len(Vs))
    print("   bbox %s .. %s mm  ext %s" % (mm(Ps.min(0)), mm(Ps.max(0)), mm(Ps.max(0) - Ps.min(0))))
    src_out = {}
    for mi, m in enumerate(mats):
        sel = np.nonzero(vmat == mi)[0]
        if not len(sel):
            continue
        region_stats(Ps[sel], m, src_out)
        r = src_out[m]
        print("     mat %-6s n=%4d centre=%s ext=%s" % (m, r["n"], r["centre"], r["ext"]))

    sloops = boundary_loops(s["T"])
    cand = []
    for lp in sloops:
        P = Ps[lp]
        c = P.mean(0); sz = P.max(0) - P.min(0)
        if 20 <= len(lp) <= 48 and 0.02 < sz[0] < 0.06 and 0.008 < sz[1] < 0.04 and c[1] > 0.02:
            cand.append((len(lp), c, sz))
    cand.sort(key=lambda x: -x[2][0])
    print("   eye-socket-sized loops:")
    for n, c, sz in cand[:6]:
        print("     n=%3d centre=%s size=%s" % (n, mm(c), mm(sz)))

    # source landmarks by material / region
    face = np.nonzero(vmat == mats.index("脸"))[0]
    Pf = Ps[face]
    print("   face mat: chin(min y |x|<5mm) %s" % mm(Pf[np.abs(Pf[:, 0]) < 0.005].min(0)))
    mouth = np.nonzero(vmat == mats.index("口腔"))[0]
    Pm = Ps[mouth]
    print("   mouth cavity centre %s  ext %s" % (mm(Pm.mean(0)), mm(Pm.max(0) - Pm.min(0))))
    iris = np.nonzero(vmat == mats.index("眼睛"))[0]
    print("   iris centre(s) %s" % [mm(Ps[iris][Ps[iris][:, 0] > 0].mean(0)),
                                    mm(Ps[iris][Ps[iris][:, 0] < 0].mean(0))])
    brow = np.nonzero(vmat == mats.index("眉毛"))[0]
    Pb = Ps[brow]
    print("   brow y-range %s..%s  |x| max %.2f mm" % (mm(Pb[:, 1].min()), mm(Pb[:, 1].max()),
                                                       mm(np.abs(Pb[:, 0]).max())))
    out_j = {"game": {"face_ext": mm(V.max(0) - V.min(0)), "regions": out},
             "src": {"face_ext": mm(Ps.max(0) - Ps.min(0)), "regions": src_out}}
    os.makedirs("out/hc/fit", exist_ok=True)
    json.dump(out_j, open("out/hc/fit/landmarks.json", "w", encoding="utf-8"), indent=1)
    print("\nwrote out/hc/fit/landmarks.json")


if __name__ == "__main__":
    main()