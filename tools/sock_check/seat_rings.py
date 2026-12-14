# -*- coding: utf-8 -*-
"""把 4 个跑到腿外的环件投影到宿主面 + 1 mm：在姿态空间投影，再用每顶点蒙皮矩阵的逆变换回静止空间。"""
import json
import sys

import numpy as np

sys.path.insert(0, "tools")
import cloth_pose as cp
from mw.core import mesh as hm

TRUTH = "work/probe/on/845620.json"
MESH = "work/socks/pkg/sock_mesh.json"
SPLIT = {"trim_L": (5701, 6100), "trim_R": (5537, 5701), "trim_L_low": (6100, 6424)}
HOST = {"trim_L": "body", "trim_R": "mod_R", "trim_L_low": "mod_L"}
RINGS = {"trim_L": [328, 371, 396], "trim_R": [161], "trim_L_low": []}
OFF = 1.0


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
    Ms = sk.skin_matrices(bs, posed)

    body = hm.load_npz("work/verify/body.npz")
    q = {"body": hm.SurfaceQuery(sk.skin_indexed(body["V"], body["W"], body["I"], bs, posed=posed),
                                 body["T"])}
    for nm in ("mod_R", "mod_L"):
        h = np.load("work/socks/%s.npz" % nm)
        q[nm] = hm.SurfaceQuery(sk.skin_indexed(h["positions"], h["weights"], h["bone_indices"],
                                                bs, posed=posed), h["triangles"].reshape(-1, 3))

    merged = np.array(json.load(open(MESH, encoding="utf-8"))["positions"], float).reshape(-1, 3)
    nb = len(bs)
    for name, (a, b) in SPLIT.items():
        p = "work/socks/%s.npz" % name
        d0 = np.load(p)
        P = merged[a:b].copy()
        T = d0["triangles"].reshape(-1, 3)
        W, I = d0["weights"], d0["bone_indices"]
        lab = comps(P, T)
        sq = q[HOST[name]]
        Vp = sk.skin_indexed(P, W, I, bs, posed=posed)
        dist, cpt, ti, _b = sq.closest(Vp)
        for c in RINGS[name]:
            idx = np.nonzero(lab == c)[0]
            tri = sq.T[ti[idx]]
            nrm = np.cross(sq.V[tri[:, 1]] - sq.V[tri[:, 0]], sq.V[tri[:, 2]] - sq.V[tri[:, 0]])
            nrm = nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
            out = np.einsum("ij,ij->i", Vp[idx] - cpt[idx], nrm) >= 0
            nrm[~out] *= -1.0
            tgt = cpt[idx] + nrm * OFF / 1000.0
            for n_local, i in enumerate(idx):
                Mi = np.zeros((4, 4))
                for k in range(W.shape[1]):
                    w = W[i, k]
                    j = int(I[i, k])
                    if w > 1e-6 and 0 <= j < nb and Ms[j] is not None:
                        Mi += w * Ms[j]
                Mi[3] = [0, 0, 0, 1]
                try:
                    inv = np.linalg.inv(Mi)
                except np.linalg.LinAlgError:
                    continue
                vh = np.append(tgt[n_local], 1.0)
                P[i] = (inv @ vh)[:3]
            Vp = sk.skin_indexed(P, W, I, bs, posed=posed)
            dd, *_ = sq.closest(Vp[idx])
            print("  %s #%d：%d 顶点 → min %.2f med %.2f max %.2f mm"
                  % (name, c, len(idx), dd.min() * 1000, np.median(dd) * 1000, dd.max() * 1000))
        np.savez_compressed(p, positions=P.astype(np.float32), triangles=d0["triangles"],
                            uv0=d0["uv0"], normals=d0["normals"], weights=W,
                            bone_indices=I, name=d0["name"])


if __name__ == "__main__":
    main()
