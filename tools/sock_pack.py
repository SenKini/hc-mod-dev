# -*- coding: utf-8 -*-
"""Merge the built sock shells into one mesh and weight it for the sock template.

The shells already inherit the body's own four weights (sock_build.py copies them from the
nearest body triangle), so this step only has to merge the left and right sock, translate
body bone slots into the template's bone names, and emit the fit json hc_write_mesh.py
expects.  A bone the template lacks is remapped up its parent chain, because a weight that
points at a missing bone collapses the vertex to the origin in game.

    python tools/sock_pack.py --sock work/socks/mod_R.npz --sock work/socks/mod_L.npz \
        --body work/verify/body.npz --skel work/verify/body_skel.json \
        --template work/socks/pkg/hanabi_socks.unity3d --mesh o_cf_socks_tundere00 \
        --name hanabi_socks --out work/socks/pkg/sock_mesh.json
"""
import argparse
import json
import os
import sys
from collections import Counter

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glove_pack  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sock", action="append", required=True)
    ap.add_argument("--body", required=True)
    ap.add_argument("--skel", required=True)
    ap.add_argument("--template", required=True)
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--name", default="hanabi_socks")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    sk = json.load(open(a.skel, encoding="utf-8"))
    body_bones = list(sk["bones"])
    tgt = [x for x in glove_pack.template_bones(a.template, a.mesh) if x]
    tgt_set = set(tgt)
    par = glove_pack.parent_map(a.skel)
    fix = {}
    for nm in body_bones:
        cur, seen = nm, set()
        while cur and cur not in tgt_set and cur not in seen:
            seen.add(cur)
            cur = par.get(cur)
        fix[nm] = cur
    changed = {k: v for k, v in fix.items() if v != k}
    missing = [nm for nm, v in fix.items() if v is None]
    print("PACK> template bones %d, body bones %d, remapped %d, unusable %d"
          % (len(tgt), len(body_bones), len(changed), len(missing)))

    P, T, UV, NN, W4, used = [], [], [], [], [], Counter()
    off = 0
    for path in a.sock:
        d = np.load(path, allow_pickle=True)
        p = d["positions"].astype(np.float64)
        t = d["triangles"].astype(np.int64).reshape(-1, 3) + off
        uv = d["uv0"].astype(np.float64)
        w = d["weights"].astype(np.float64)
        bi = d["bone_indices"].astype(np.int64)
        for i in range(len(p)):
            acc = {}
            for s in range(4):
                if w[i, s] < 1e-6:
                    continue
                nm = fix.get(body_bones[bi[i, s]])
                if nm is None:
                    continue
                acc[nm] = acc.get(nm, 0.0) + w[i, s]
            items = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
            tot = sum(v for _, v in items)
            if tot <= 1e-9:
                sys.exit("vertex %d of %s has no usable weight" % (i, path))
            for nm, v in items:
                used[nm] += 1
            W4.append([[v / tot, nm] for nm, v in items])
        P.append(p)
        T.append(t)
        UV.append(uv)
        if "normals" in d.files:
            NN.append(d["normals"].astype(np.float64))
        off += len(p)
        print("PACK> %s: %d v / %d t" % (os.path.basename(path), len(p), len(t)))
    P = np.concatenate(P)
    T = np.concatenate(T)
    UV = np.concatenate(UV)
    if len(NN) == len(P):
        NN = np.concatenate(NN)
    else:
        NN = None
    tri_mat = np.zeros(len(T), dtype=np.int64)  # one material

    uv1 = glove_pack.template_uv1(a.template, a.mesh)
    out = {
        "name": a.name,
        "source": os.path.abspath(a.out),
        "bones": tgt,
        "positions": P.tolist(),
        "uv0": UV.tolist(),
        "uv1": ([uv1.tolist()] * len(P)) if uv1 is not None else None,
        "normals": (NN.tolist() if NN is not None else None),
        "triangles": T.reshape(-1).tolist(),
        "tri_mat": tri_mat.tolist(),
        "mats": ["m_cf_socks_tundere00"],
        "weights4": W4,
    }
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False)
    print("PACK> merged %d v / %d t, %d bones used -> %s (%.2f MB)"
          % (len(P), len(T), len(used), a.out, os.path.getsize(a.out) / 1e6))
    print("PACK> top bones: %s" % used.most_common(6))


if __name__ == "__main__":
    main()
