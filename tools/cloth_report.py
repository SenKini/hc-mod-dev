# -*- coding: utf-8 -*-
"""Per-material acceptance report for a fitted garment.

The global numbers hide everything that matters: a back ornament with 40 edges
squashed to 0.2x contributes 40 out of 22k edges to the global count, and a strap
floating 2 cm is one line inside a total that is dominated by the 6000-vertex dress.
This prints one row per material so each part is judged on its own.

usage:
  python tools/cloth_report.py --src work/art/top_src.json --fit work/fit/top_r1.npz \
      --body work/geom/body.npz [--align work/fit/top_align3.json] [--hug 衣服 --hug 背带]
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm


def edge_stats(V, T, Vref, Tref):
    E = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    E.sort(axis=1)
    E = np.unique(E, axis=0)
    Eref = np.concatenate([Tref[:, [0, 1]], Tref[:, [1, 2]], Tref[:, [2, 0]]])
    Eref.sort(axis=1)
    Eref_u, inv = np.unique(Eref, axis=0, return_inverse=True)
    # map source edge index -> fit edge index by the (sorted) source vertex pair
    ref_len = np.linalg.norm(Vref[Eref_u[:, 0]] - Vref[Eref_u[:, 1]], axis=1)
    fit_len = np.linalg.norm(V[Eref_u[:, 0]] - V[Eref_u[:, 1]], axis=1)
    ok = ref_len > 1e-9
    r = np.full(len(Eref_u), np.nan)
    r[ok] = fit_len[ok] / ref_len[ok]
    return r[np.isfinite(r)]


def area_ratio(V, T, Vref, Tref):
    def a(VV, TT):
        return 0.5 * np.linalg.norm(np.cross(VV[TT[:, 1]] - VV[TT[:, 0]], VV[TT[:, 2]] - VV[TT[:, 0]]), axis=1)
    a0, a1 = a(Vref, Tref), a(V, T)
    ok = a0 > 1e-12
    return a1[ok] / a0[ok]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--fit", required=True, help="npz (positions/triangles/…) ")
    ap.add_argument("--body", required=True)
    ap.add_argument("--align", default=None, help="optional: also report the pre-repair alignment state")
    ap.add_argument("--hug", action="append", default=[], help="material that must stay within --float-tol of the body")
    ap.add_argument("--float-tol", type=float, default=0.005)
    ap.add_argument("--min-edge", type=float, default=0.0005,
                    help="ignore source edges shorter than this when judging shape: UV/material seams carry "
                         "duplicate vertices a fraction of a millimetre apart, and their ratio is noise")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()

    g = hm.load_src(a.src)
    V0, T0, tri_mat0, mats = g["V"], g["T"], np.asarray(g["tri_mat"]), g["mats"]
    if a.align:
        al = json.load(open(a.align, encoding="utf-8"))
        s_ = float(al["s"])
        t = np.array([al["tx"], al["ty"], al["tz"]], dtype=float)
        V0 = s_ * np.stack([V0[:, 0], V0[:, 2], -V0[:, 1]], axis=1) + t
    d = np.load(a.fit, allow_pickle=True)
    V = np.array(d["positions"], dtype=float)
    T = np.array(d["triangles"], dtype=np.int64).reshape(-1, 3)
    tri_mat = np.array(d["tri_mat"], dtype=np.int64) if "tri_mat" in d else tri_mat0
    if len(V) != len(V0):
        sys.exit("REPORT> vertex count differs from source (%d vs %d): pass the fit that "
                 "keeps the source topology, or compare per material another way" % (len(V), len(V0)))

    b = hm.load_npz(a.body)
    sq = hm.SurfaceQuery(b["V"], b["T"])
    sd, cp, nrm, ti = sq.signed(V)
    dist = np.linalg.norm(V - cp, axis=1)

    rows = []
    tot = {"sink": 0, "float_cm2": 0.0}
    print("%-8s %6s %6s %7s %7s %7s %6s %6s %7s %8s" %
          ("material", "verts", "sink", "sink_mm", "pen_cm2", "edge>1.5", "maxE", "minE", "areaBad", "float_cm2"))
    for mi, name in enumerate(mats):
        vm = np.unique(T0[tri_mat0 == mi])
        if len(vm) == 0:
            continue
        tm = tri_mat0 == mi
        Tsrc = T0[tm]
        # fit triangles for this material: same order as source
        fit_tri = T[tri_mat == mi] if len(T) == len(T0) else T[tri_mat0 == mi]
        er = edge_stats(V, T, V0, T0) if len(T) == len(T0) else np.array([])
        # per-material edges only
        E = np.concatenate([Tsrc[:, [0, 1]], Tsrc[:, [1, 2]], Tsrc[:, [2, 0]]])
        E.sort(axis=1)
        E = np.unique(E, axis=0)
        r0 = np.linalg.norm(V0[E[:, 0]] - V0[E[:, 1]], axis=1)
        r1 = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
        ok = r0 > a.min_edge
        ratio = r1[ok] / r0[ok]
        ar = area_ratio(V, fit_tri, V0, Tsrc)
        sdm = sd[vm]
        sink = int((sdm < 0).sum())
        pen_area = 0.0
        for t in Tsrc:
            pass
        # penetration area: sum of triangle areas whose centroid is inside
        cen = V[fit_tri].mean(axis=1)
        cdist = np.asarray(sq.closest(cen)[0], dtype=float).reshape(-1)
        areas = 0.5 * np.linalg.norm(np.cross(V[fit_tri[:, 1]] - V[fit_tri[:, 0]],
                                             V[fit_tri[:, 2]] - V[fit_tri[:, 0]]), axis=1)
        pen_area = float(areas[cdist < 0].sum()) * 1e4
        hug = (name in a.hug)
        float_area = float(areas[(cdist > a.float_tol) & (cdist <= 0.03)].sum()) * 1e4 if hug else 0.0
        rows.append(dict(material=name, verts=int(len(vm)), sink=sink,
                         sink_mm=float(-sdm.min() * 1000) if sink else 0.0,
                         pen_cm2=pen_area,
                         edge_gt=float(np.sum(ratio > 1.5)), edge_max=float(ratio.max()) if len(ratio) else 0.0,
                         edge_min=float(ratio.min()) if len(ratio) else 0.0,
                         area_bad=float(np.sum((ar < 0.6) | (ar > 1.7))), n_area=float(len(ar)),
                         float_cm2=float_area, hug=bool(hug)))
        print("%-8s %6d %6d %7.1f %7.2f %7d %6.2f %6.2f %4.0f/%-4.0f %8.2f" %
              (name, len(vm), sink, rows[-1]["sink_mm"], pen_area, rows[-1]["edge_gt"],
               rows[-1]["edge_max"], rows[-1]["edge_min"], rows[-1]["area_bad"], len(ar), float_area))
        tot["sink"] += sink
        tot["float_cm2"] += float_area

    E = np.concatenate([T0[:, [0, 1]], T0[:, [1, 2]], T0[:, [2, 0]]])
    E.sort(axis=1)
    E = np.unique(E, axis=0)
    r0 = np.linalg.norm(V0[E[:, 0]] - V0[E[:, 1]], axis=1)
    r1 = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
    ok = r0 > a.min_edge
    ratio = r1[ok] / r0[ok]
    print("TOTAL    %6d %6d %7.1f %7.2f %7d %6.2f %6.2f %8.2f" %
          (len(V), tot["sink"], -sd.min() * 1000, sum(r["pen_cm2"] for r in rows),
           int((ratio > 1.5).sum()), ratio.max(), ratio.min(), tot["float_cm2"]))
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)), exist_ok=True)
        json.dump({"materials": rows,
                   "total": {"verts": len(V), "sink": tot["sink"], "pen_cm2": sum(r["pen_cm2"] for r in rows),
                             "edge_gt_1_5": int((ratio > 1.5).sum()), "edge_max": float(ratio.max()),
                             "edge_min": float(ratio.min()), "float_cm2": tot["float_cm2"]}},
                  open(a.json, "w", encoding="utf-8"), indent=1)
        print("REPORT>", a.json)


if __name__ == "__main__":
    main()
