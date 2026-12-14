# -*- coding: utf-8 -*-
"""Refine a hard item (cuff, band, buckle) by one linear 1->4 subdivision.

Why
---
`glove_band` only moves *vertices* off the skin.  On a stiff piece the triangles are big:
a flat quad whose four corners all sit 1.5 mm above the skin still cuts through whenever
the skin bulges under the middle of the face (the thenar, the back of the hand).  The
result reads as the cuff "sinking into" the palm even though every vertex has clearance.

Subdividing first gives the band pass vertices to push in exactly those places, which is
the difference between a chord that shears into the hand and a surface that follows it.

UVs are linearly interpolated at the edge midpoints and the material id is copied to all
four children, so the refinement is invisible in the texture.
"""

import argparse
import sys

import numpy as np

try:
    from mw.core import mesh as hm
except ImportError:
    from mw.core import mesh as hm


def subdivide(V, T, UV):
    """One 1->4 linear split.  Returns (V2, T2, UV2)."""
    eidx = {}
    mids = []
    UV2 = [UV]

    def mid(a, b):
        k = (a, b) if a < b else (b, a)
        if k in eidx:
            return eidx[k]
        idx = len(V) + len(mids)
        eidx[k] = idx
        mids.append((V[a] + V[b]) * 0.5)
        UV2.append(((UV[a] + UV[b]) * 0.5)[None, :])
        return idx

    out = np.empty((len(T) * 4, 3), np.int64)
    for i, (a, b, c) in enumerate(T):
        ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
        o = i * 4
        out[o] = (a, ab, ca)
        out[o + 1] = (b, bc, ab)
        out[o + 2] = (c, ca, bc)
        out[o + 3] = (ab, bc, ca)
    if mids:
        V2 = np.vstack([V, np.asarray(mids, dtype=np.float64)])
        UV2 = np.vstack(UV2)
    else:
        V2, UV2 = V, UV
    return V2, out.reshape(-1, 3), UV2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--levels", type=int, default=1)
    a = ap.parse_args()

    d = np.load(a.part, allow_pickle=True)
    V = d["positions"].astype(np.float64)
    T = d["triangles"].reshape(-1, 3).astype(np.int64)
    UV = d["uv0"].astype(np.float64)
    TM = d["tri_mat"].astype(np.int64) if "tri_mat" in d.files else np.zeros(len(T), np.int64)
    mats = d["mats"] if "mats" in d.files else np.array(["glove"], dtype=object)

    v0, t0 = len(V), len(T)
    for lv in range(a.levels):
        V, T, UV = subdivide(V, T, UV)
        TM = np.repeat(TM, 4)
        print("REFINE> level %d  %d v / %d t" % (lv + 1, len(V), len(T)))

    kw = dict(name=str(d["name"]) if "name" in d.files else "glove_refine",
              tri_mat=TM, mats=mats)
    if "weights" in d.files and len(d["weights"]) == v0:
        # new vertices inherit from the nearest original vertex
        from scipy.spatial import cKDTree
        _, nn = cKDTree(V[:v0]).query(V[v0:]) if len(V) > v0 else (None, None)
        W = np.vstack([d["weights"], d["weights"][nn]]) if len(V) > v0 else d["weights"]
        I = np.vstack([d["bone_indices"], d["bone_indices"][nn]]) if len(V) > v0 else d["bone_indices"]
        kw["W"], kw["I"] = W, I

    hm.save_npz(a.out, V, T, UV=UV, **kw)
    print("REFINE> wrote %s  %d v / %d t  (was %d / %d)" % (a.out, len(V), len(T), v0, t0))


if __name__ == "__main__":
    main()
