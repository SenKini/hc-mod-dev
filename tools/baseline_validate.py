#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Validate a rigid baseline: one similarity (s + axis prior + t) applied to a source garment,
measured against the target body. No deformation, no optimisation.

Metrics
  * signed distance of every garment vertex to the body surface
      < 0  inside (penetration)           > 0 outside (clearance)
  * cross-section half-widths at chosen body heights: the garment ring must sit outside
    the body ring by a constant margin; a proportional shift means the scale is wrong.

Usage
  python tools/baseline_validate.py --src work/probe/geom_top.npz \
      --s 1.309893 --t "0.000284,-0.083341,-0.028069" \
      --heights 1.016,1.209,1.30,1.391
  # alternative scale, keeping the torso centre fixed at the same place:
  python tools/baseline_validate.py --src ... --s 1.02 --ref-s 1.309893 \
      --t "0.000284,-0.083341,-0.028069"
"""
import argparse
import sys

import numpy as np
from scipy.spatial import cKDTree

# Blender (x, y, z) -> game (x, z, -y): the axis prior, frozen, never fitted
A_PRIOR = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)


def load_npz(path):
    z = np.load(path, allow_pickle=True)
    return z["positions"].astype(np.float64), z["triangles"].reshape(-1, 3).astype(np.int64)


def tri_frames(P, T):
    v0, v1, v2 = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    n = np.cross(v1 - v0, v2 - v0)
    ln = np.linalg.norm(n, axis=1)
    keep = ln > 1e-12
    n = n[keep] / ln[keep, None]
    c = (v0[keep] + v1[keep] + v2[keep]) / 3.0
    return T[keep], v0[keep], v1[keep], v2[keep], n, c


def closest_on_tri(p, a, b, c):
    """vectorised closest point on triangles (Ericson, Real-Time Collision Detection)."""
    ab, ac, ap = b - a, c - a, p - a
    d1 = (ab * ap).sum(1)
    d2 = (ac * ap).sum(1)
    bp = p - b
    d3 = (ab * bp).sum(1)
    d4 = (ac * bp).sum(1)
    cp = p - c
    d5 = (ab * cp).sum(1)
    d6 = (ac * cp).sum(1)
    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4
    denom = va + vb + vc

    out = np.zeros_like(a)
    done = np.zeros(len(a), bool)

    m = (d1 <= 0) & (d2 <= 0)
    out[m] = a[m]
    done |= m

    m = (~done) & (d3 >= 0) & (d4 <= d3)
    out[m] = b[m]
    done |= m

    m = (~done) & (d6 >= 0) & (d5 <= d6)
    out[m] = c[m]
    done |= m

    with np.errstate(divide="ignore", invalid="ignore"):
        m = (~done) & (vc <= 0) & (d1 >= 0) & (d3 <= 0)
        t = np.where(m, d1 / np.where(d1 - d3 == 0, 1e-12, d1 - d3), 0.0)
        out[m] = (a + ab * t[:, None])[m]
        done |= m

        m = (~done) & (vb <= 0) & (d2 >= 0) & (d6 <= 0)
        t = np.where(m, d2 / np.where(d2 - d6 == 0, 1e-12, d2 - d6), 0.0)
        out[m] = (a + ac * t[:, None])[m]
        done |= m

        m = (~done) & (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0)
        den = np.where((d4 - d3) + (d5 - d6) == 0, 1e-12, (d4 - d3) + (d5 - d6))
        t = np.where(m, (d4 - d3) / den, 0.0)
        out[m] = (b + (c - b) * t[:, None])[m]
        done |= m

        m = ~done
        inv = np.where(denom == 0, 1e-12, denom)
        v = vb[m] / inv[m]
        w = vc[m] / inv[m]
        out[m] = a[m] + ab[m] * v[:, None] + ac[m] * w[:, None]
    return out


def signed_distance(P, T, Q, k=12):
    T, v0, v1, v2, nrm, cen = tri_frames(P, T)
    tree = cKDTree(cen)
    k = min(k, len(cen))
    _, idx = tree.query(Q, k=k)
    sd = np.empty(len(Q))
    for i, q in enumerate(Q):
        cand = idx[i]
        cps = closest_on_tri(q, v0[cand], v1[cand], v2[cand])
        d = np.linalg.norm(cps - q, axis=1)
        j = int(np.argmin(d))
        s = 1.0 if np.dot(q - cps[j], nrm[cand[j]]) >= 0 else -1.0
        sd[i] = s * d[j]
    return sd


def sections(P, heights, band=0.01, torso=None, pct=(2, 98)):
    """Cross-section extents at a height. torso=<half width in x> keeps arms out of the
    slice (a T-pose body otherwise dominates the section at shoulder height)."""
    rows = []
    for h in heights:
        m = np.abs(P[:, 1] - h) < band
        if torso is not None:
            m &= np.abs(P[:, 0]) < torso
        if m.sum() < 8:
            rows.append((h, int(m.sum()), None))
            continue
        Q = P[m]
        x0, x1 = np.percentile(Q[:, 0], pct)
        z0, z1 = np.percentile(Q[:, 2], pct)
        rows.append((h, int(m.sum()), (x0, x1, z0, z1)))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--body", default=r"work/verify/body.npz")
    ap.add_argument("--s", type=float, required=True)
    ap.add_argument("--t", required=True)
    ap.add_argument("--ref-s", type=float, default=None,
                    help="if set, keep the torso centre fixed instead of moving t: "
                         "t' = t + (ref_s - s) * A * torso_centre")
    ap.add_argument("--heights", default="1.016,1.209,1.30,1.391")
    a = ap.parse_args()

    G, TG = load_npz(a.src)
    B, TB = load_npz(a.body)
    t = np.array([float(x) for x in a.t.replace(" ", "").split(",")], float)

    centre = (G.min(0) + G.max(0)) / 2.0
    if a.ref_s is not None:
        t = t + (a.ref_s - a.s) * (A_PRIOR @ centre)

    Q = a.s * (G @ A_PRIOR.T) + t
    sd = signed_distance(B, TB, Q)

    inside = sd < -0.002
    print("s=%.6f  t=(%.6f,%.6f,%.6f)  verts=%d" % (a.s, *t, len(Q)))
    print("  penetration: %.2f%% of verts  max %.1f mm  median %.1f mm" % (
        100.0 * inside.mean(), 1000 * -sd.min(), 1000 * np.median(sd)))
    print("  clearance:   median %.1f mm  p95 %.1f mm  max %.1f mm" % (
        1000 * np.median(sd), 1000 * np.percentile(sd, 95), 1000 * sd.max()))
    print("  garment bbox (game space)  y %.3f..%.3f  x %.3f..%.3f  z %.3f..%.3f" % (
        Q[:, 1].min(), Q[:, 1].max(), Q[:, 0].min(), Q[:, 0].max(), Q[:, 2].min(), Q[:, 2].max()))

    hs = [float(x) for x in a.heights.split(",")]
    print("  cross-section extents 2..98 pct (x / z, mm); body slice limited to the torso:")
    print("    %-8s %-30s %-30s %s" % ("y", "body", "garment", "encloses"))
    for (hb, nb, bb), (hg, ng, bg) in zip(sections(B, hs, torso=0.15), sections(Q, hs)):
        if bb is None or bg is None:
            print("    %.3f  (missing: body %d / garment %d verts)" % (hb, nb, ng))
            continue
        bx0, bx1, bz0, bz1 = bb
        gx0, gx1, gz0, gz1 = bg
        ok = (gx0 <= bx0 and gx1 >= bx1 and gz0 <= bz0 and gz1 >= bz1)
        print("    %.3f  x[%6.1f,%6.1f] z[%6.1f,%6.1f]  x[%6.1f,%6.1f] z[%6.1f,%6.1f]  %s" % (
            hb, 1000 * bx0, 1000 * bx1, 1000 * bz0, 1000 * bz1,
            1000 * gx0, 1000 * gx1, 1000 * gz0, 1000 * gz1, "yes" if ok else "NO"))


if __name__ == "__main__":
    main()
