# -*- coding: utf-8 -*-
"""Re-derive a garment's 4 skin weights from the body surface, instead of borrowing the
nearest body *vertex*.

A nearest-vertex copy is only correct when the garment vertex coincides with that body
vertex.  A shell that stands 1.6 mm off the skin does not: on a crease the nearest vertex
can belong to a different bone chain, and then the shell and the skin are driven by
different bones and slide through each other as soon as the rig moves.  Interpolating the
three corner weights of the nearest body *triangle* keeps the garment on the same bones as
the skin it sits on.

usage:
    python tools/sock_weights.py work/socks/mod_R.npz work/socks/mod_L.npz \
        --body work/verify/body.npz --out-suffix ""
"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm


def reweigh(path, sq, BV, BT, BW, BI, out_path, report=True):
    d = hm.load_npz(path)
    P = d["V"]
    nb = int(BI.max()) + 1
    dist, cp, ti, bary = sq.closest(P)
    acc = np.zeros((len(P), nb))
    rows = np.arange(len(P))
    for c in range(3):
        vi = BT[ti, c]
        for s in range(4):
            w = BW[vi, s]
            if not np.any(w):
                continue
            np.add.at(acc, (rows, BI[vi, s]), bary[:, c] * w)

    order = np.argsort(-acc, axis=1)[:, :4]
    W = np.take_along_axis(acc, order, axis=1)
    tot = W.sum(1, keepdims=True)
    bad = tot[:, 0] <= 1e-9
    tot[bad] = 1.0
    W = W / tot
    I = order.astype(np.int64)
    if report:
        print("WEIGHT> %-34s n %5d  bones filled %3d  mean top1 %.3f  rows without weight %d"
              % (os.path.basename(path), len(P), int((W[:, 0] > 0).sum() and len(np.unique(I[W > 0]))),
                 W[:, 0].mean(), int(bad.sum())))
    np.savez_compressed(
        out_path,
        positions=P.astype(np.float32),
        triangles=d["T"].ravel().astype(np.int32),
        uv0=d["UV"].astype(np.float32),
        normals=(d["N"] if d["N"] is not None else np.zeros_like(P)).astype(np.float32),
        weights=W.astype(np.float32),
        bone_indices=I.astype(np.int32),
        name=str(d["name"]),
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("npz", nargs="+")
    ap.add_argument("--body", default="work/verify/body.npz")
    ap.add_argument("--suffix", default="")
    a = ap.parse_args()
    b = hm.load_npz(a.body)
    BV, BT, BW, BI = b["V"], b["T"], b["W"], b["I"]
    sq = hm.SurfaceQuery(BV, BT)
    for p in a.npz:
        root, ext = os.path.splitext(p)
        out = root + a.suffix + ext
        reweigh(p, sq, BV, BT, BW, BI, out)


if __name__ == "__main__":
    main()
