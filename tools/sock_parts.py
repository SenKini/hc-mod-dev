# -*- coding: utf-8 -*-
"""Source .blend parts -> game space npz, plus a per-component table against the game body.

The sock .blend carries the sock itself plus the trims the same artist put on the same
legs (materials 腿环 / 腿饰).  All of them share one atlas (衣服.png), which is what makes a
single-material delivery possible, but each part has to be placed on its own: the sock is
re-hatched from the game body, while a ring, a strip or a bow keeps its own geometry and
only needs to be fitted to the game limb.

    python tools/sock_parts.py --src work/socks/src_right.json --reg work/socks/reg_sock.json \
        --mats 袜子,腿环 --body work/verify/body.npz --out work/socks/part_R.npz
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import glove_sock as gs  # noqa: E402
from mw.core import mesh as hm  # noqa: E402


def load_parts(src_path, reg_path, mats):
    d = json.load(open(src_path, encoding="utf-8"))
    V = np.array(d["verts"], float)
    T = np.array(d["tris"], int)
    UV = np.array(d["uv"], float)
    MT = np.array(d["tri_mat"], int)
    names = d["materials"]
    keep = {names.index(m) for m in mats if m in names}
    missing = [m for m in mats if m not in names]
    if missing:
        raise SystemExit("no such material %s (have %s)" % (missing, names))
    sel = np.isin(MT, list(keep))
    T2 = T[sel]
    used = np.unique(T2)
    remap = -np.ones(len(V), np.int64)
    remap[used] = np.arange(len(used))
    V, T2, UV = V[used], remap[T2], UV[used]
    r = json.load(open(reg_path, encoding="utf-8"))
    s, t, A = r["s"], np.array(r["t"], float), np.array(r["A"], float)
    return s * (V @ A.T) + t, T2, UV, MT[sel], names


def components(T, n):
    parent = np.arange(n)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b, c in T:
        for x, y in ((a, b), (b, c), (a, c)):
            rx, ry = find(int(x)), find(int(y))
            if rx != ry:
                parent[ry] = rx
    return np.array([find(i) for i in range(n)])


def boundary_count(tri):
    E = np.sort(np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    _, c = np.unique(E, axis=0, return_counts=True)
    return int((c == 1).sum())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--reg", required=True)
    ap.add_argument("--mats", required=True, help="comma separated material names")
    ap.add_argument("--body", default=None, help="game body npz, for the fit table")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    mats = [m.strip() for m in a.mats.split(",") if m.strip()]
    P, T, UV, MT, names = load_parts(a.src, a.reg, mats)
    lab = components(T, len(P))
    roots, cnt = np.unique(lab, return_counts=True)
    tmat = {}
    for tri, mi in zip(T, MT):
        tmat.setdefault(int(lab[tri[0]]), names[mi])
    sq = hm.SurfaceQuery(*[hm.load_npz(a.body)[k] for k in ("V", "T")]) if a.body else None
    print("PARTS> %s  mats=%s  %d verts / %d tris / %d components"
          % (os.path.basename(a.src), ",".join(mats), len(P), len(T), len(roots)))
    for r in roots:
        m = lab == r
        q = P[m]
        tri = T[np.isin(lab[T[:, 0]], r)]
        line = ("PARTS>   %-4s v=%4d t=%3d open=%3d y %+.3f..%+.3f x %+.3f..%+.3f z %+.3f..%+.3f"
                % (tmat[r], int(m.sum()), len(tri), boundary_count(tri),
                   q[:, 1].min(), q[:, 1].max(), q[:, 0].min(), q[:, 0].max(),
                   q[:, 2].min(), q[:, 2].max()))
        if sq is not None:
            d = sq.closest(q)[0]
            line += "  bodygap mm %.1f/%.1f/%.1f" % (d.min() * 1000, np.median(d) * 1000,
                                                     d.max() * 1000)
        print(line)
    wg = gs.weld_groups(P)
    N = gs.area_weighted_normals(P, T, wg, int(wg.max()) + 1)[wg]
    hm.save_npz(a.out, P, T, UV=UV, N=N, name="parts")
    print("PARTS> wrote %s" % a.out)


if __name__ == "__main__":
    main()
