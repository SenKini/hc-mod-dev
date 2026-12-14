# -*- coding: utf-8 -*-
"""逐连通件：顶点数、半径、到素体/布面间隙、角向覆盖，找出离腿最远的那几件。"""
import json
import sys

import numpy as np

sys.path.insert(0, "tools")
import cloth_pose as cp
from mw.core import mesh as hm

TRUTH = "work/probe/on/845620.json"


def comps(V, T):
    parent = list(range(len(V)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for t in T:
        a, b, c = t
        ra = find(a)
        parent[find(b)] = ra
        parent[find(c)] = ra
    return np.array([find(i) for i in range(len(V))])


def main():
    d = json.load(open(TRUTH, encoding="utf-8"))
    node = [n for n in d["nodes"] if (n.get("renderer") or {}).get("boneLocalToWorld")][0]
    r = node["renderer"]
    mats = np.array(r["boneLocalToWorld"], float).reshape(-1, 4, 4)
    sk = cp.Skeleton("work/verify/body_skel.json")
    sk.anchor_score = {}
    posed = {}
    for p, M in zip(r["bonePaths"], mats):
        pid = sk.name_pid.get(p.split("/")[-1])
        if pid is not None:
            posed[pid] = M
    bs = json.load(open("work/verify/body_skel.json", encoding="utf-8"))["bones"]
    b = hm.load_npz("work/verify/body.npz")
    sq = hm.SurfaceQuery(sk.skin_indexed(b["V"], b["W"], b["I"], bs, posed=posed), b["T"])

    for name in ("trim_L", "trim_R", "trim_L_low"):
        d0 = np.load("work/socks/%s.npz" % name)
        V, T = d0["positions"].astype(float), d0["triangles"].reshape(-1, 3)
        lab = comps(V, T)
        Vp = sk.skin_indexed(V, d0["weights"], d0["bone_indices"], bs, posed=posed)
        dist, *_ = sq.closest(Vp)
        print("== %s  件数 %d" % (name, len(np.unique(lab))))
        rows = []
        for c in np.unique(lab):
            m = lab == c
            if m.sum() < 6:
                continue
            P = V[m]
            cen = P.mean(0)
            rad = np.linalg.norm(P[:, [0, 2]] - cen[[0, 2]], axis=1)
            ang = np.degrees(np.arctan2(P[:, 2] - cen[2], P[:, 0] - cen[0])) % 360
            cover = len(np.unique((ang // 30).astype(int)))
            rows.append((int(c), int(m.sum()), float(rad.mean() * 1000),
                         float(dist[m].min() * 1000), float(np.median(dist[m]) * 1000),
                         float(dist[m].max() * 1000), cover, float(Vp[m, 1].mean())))
        rows.sort(key=lambda t: -t[4])
        print("  件号 顶点  半径mm   min   中位    max  覆盖  y")
        for t in rows[:10]:
            print("  %3d %4d %7.1f %6.2f %6.2f %6.2f %3d %6.3f" % t)


if __name__ == "__main__":
    main()
