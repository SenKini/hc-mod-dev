# -*- coding: utf-8 -*-
"""Export selected connected components of the source glove into game space, per side.

Why this exists
---------------
The source '手套' material is **not** a symmetric pair:

    comps 0,1     402 + 348 v   right hand, full glove (back shell + palm shell)
    comps 2,5,6,7  18+100+28+24 v  right wrist: band + bow
    comps 3,4      64 + 97 v    left wrist: a flared, scalloped cuff - no fingers

Mirroring the right half to build the left (`glove_fit --mirror auto`) therefore invents
a glove the character does not wear.  This tool places the components that *do* exist,
side by side, so each side can be fitted from its own geometry.

usage:
  python tools/glove_src_parts.py --comp 3,4 --out work/glove/leftcuff_src.npz
  python tools/glove_src_parts.py --comp 0,1,2,5,6,7 --out work/glove/rightglove_src.npz
"""

import argparse
import json
import sys

import numpy as np

try:
    from mw.core import mesh as hm
except ImportError:
    from mw.core import mesh as hm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="work/glove/src/glove_src.json")
    ap.add_argument("--align", default="work/glove/align.json")
    ap.add_argument("--comp", required=True, help="comma separated component ids to keep")
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", default="glove_src_parts")
    a = ap.parse_args()

    d = json.load(open(a.src, encoding="utf-8"))
    V = np.array(d["verts"], dtype=float)
    T = np.array(d["tris"], dtype=np.int64)
    UV = np.array(d["uv"], dtype=float)
    comp = np.array(d["vert_comp"])
    mats = d["materials"]

    keep_comp = [int(x) for x in a.comp.split(",")]
    vmask = np.isin(comp, keep_comp)
    tmask = vmask[T].all(axis=1)
    T2 = T[tmask]
    used = np.unique(T2)
    remap = -np.ones(len(V), dtype=np.int64)
    remap[used] = np.arange(len(used))
    T2 = remap[T2]                      # now indexed into Vc / UVc / comp[vmask]

    al = json.load(open(a.align, encoding="utf-8"))
    s = al["s"]
    tt = {int(sd["side"]): np.array(sd["t"], dtype=float) for sd in al["sides"]}

    Vc = V[used]
    UVc = UV[used]
    # which side(s) does this component set live on?
    xs = Vc[:, 0]
    sides = sorted({1 if x > 0 else -1 for x in xs})
    if len(sides) > 1:
        print("PARTS> components straddle x=0 (%d verts each side); placing both" % len(Vc))
    allV, allT, allUV, allS = [], [], [], []
    base = 0
    for sgn in sides:
        sel = (xs > 0) if sgn > 0 else (xs < 0)
        # triangles fully on this side
        tm = np.isin(T2, np.where(sel)[0]).all(axis=1)
        if not tm.any():
            continue
        t = tt[sgn]
        W = np.stack([Vc[:, 0], Vc[:, 2], -Vc[:, 1]], axis=1) * s + t
        allV.append(W[sel])
        allT.append(remap_side(T2[tm], sel) + base)
        allUV.append(UVc[sel])
        allS.append(sgn)
        print("PARTS> side %+d  %d verts / %d tris" % (sgn, int(sel.sum()), int(tm.sum())))
        base += int(sel.sum())

    Vout = np.vstack(allV)
    Tout = np.vstack(allT)
    UVout = np.vstack(allUV)
    TM = np.full(len(Tout), int(np.where([m == "手套" for m in mats])[0][0]), dtype=np.int64)
    hm.save_npz(a.out, Vout, Tout, UV=UVout, name=a.name, tri_mat=TM, mats=np.array(mats, dtype=object))
    print("PARTS> wrote %s  %d verts / %d tris  (comps %s, sides %s)"
          % (a.out, len(Vout), len(Tout), keep_comp, allS))


def remap_side(T, sel):
    idx = np.where(sel)[0]
    r = -np.ones(len(sel), dtype=np.int64)
    r[idx] = np.arange(len(idx))
    return r[T]


if __name__ == "__main__":
    main()
