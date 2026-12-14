# -*- coding: utf-8 -*-
"""Inspect the source hair's relation to the source skull: standoff distribution, cap extent.

usage: python tools/hair_src_probe.py --hair <hair_obj.npz> --head <head.npz>
"""
import argparse
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mw.core import mesh as hm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hair", required=True)
    ap.add_argument("--head", required=True)
    a = ap.parse_args()

    h = np.load(a.hair, allow_pickle=True)
    Vh = np.asarray(h["positions"], dtype=np.float64)
    Th = np.asarray(h["triangles"], dtype=np.int64)
    if Th.ndim == 1:
        Th = Th.reshape(-1, 3)
    g = np.load(a.head, allow_pickle=True)
    Vg = np.asarray(g["positions"], dtype=np.float64)
    Tg = np.asarray(g["triangles"], dtype=np.int64)
    if Tg.ndim == 1:
        Tg = Tg.reshape(-1, 3)

    q = hm.SurfaceQuery(Vg, Tg)
    d, cp, nrm, ti = q.signed(Vh)
    print("HAIR> %d verts, signed distance to source skull (mm):" % len(Vh))
    for p in (0, 1, 5, 25, 50, 75, 95, 99, 100):
        print("   p%-3d %8.2f" % (p, np.percentile(d, p) * 1000))
    print("   inside(<0): %d ; < -1mm: %d ; < 30mm: %d ; > 30mm: %d"
          % (int((d < 0).sum()), int((d < -0.001).sum()), int((d < 0.03).sum()), int((d > 0.03).sum())))

    # where is the cap (the shell that follows the skull)?
    cap = np.abs(d) < 0.03
    print("CAP> %d verts, standoff mean %.2f mm, p95 %.2f mm"
          % (cap.sum(), d[cap].mean() * 1000, np.percentile(d[cap], 95) * 1000))
    for lo, hi in [(0, 5), (5, 10), (10, 15), (15, 20), (20, 30)]:
        m = cap & (d >= lo / 1000) & (d < hi / 1000)
        print("   %.0f-%.0f mm: %4d verts" % (lo, hi, int(m.sum())))


if __name__ == "__main__":
    main()