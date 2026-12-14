#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Seat the left-leg decoration pieces onto the delivered sock / body.

One piece = one pure translation, along the line from the host surface to the
piece centre, until the piece's closest vertex stands `--target-mm` off the
host.  Moving only along that line means the piece can never slide round the
leg or drift sideways: it just comes in or goes out.  Nothing is scaled.

Host per vertex: below the sock cuff the delivered sock shell, at or above it
the body.  Distances are unsigned nearest-surface distances (reliable at the
open end of a shell, where a ray-parity sign is not); penetration is judged
separately against the body.
"""
import argparse
import json
import sys

import numpy as np
from scipy.spatial import cKDTree

from mw.core import mesh as hm


class Host:
    def __init__(self, sock_path, body_path, cuff):
        self.sock = hm.load_npz(sock_path)
        self.body = hm.load_npz(body_path)
        self.qs = hm.SurfaceQuery(self.sock["V"], self.sock["T"])
        self.qb = hm.SurfaceQuery(self.body["V"], self.body["T"])
        self.cuff = cuff

    def closest(self, P):
        P = np.asarray(P, float)
        on_sock = P[:, 1] < self.cuff
        d = np.zeros(len(P))
        cp = np.zeros_like(P)
        if on_sock.any():
            ds, cps = self.qs.closest(P[on_sock])[:2]
            d[on_sock], cp[on_sock] = ds, cps
        if (~on_sock).any():
            db, cpb = self.qb.closest(P[~on_sock])[:2]
            d[~on_sock], cp[~on_sock] = db, cpb
        return d, cp


def seat(host, Q, target, iters=6, cap=0.030):
    delta = np.zeros(3)
    for _ in range(iters):
        Qd = Q + delta
        d, cp = host.closest(Qd)
        mn = float(d.min())
        if abs(mn - target) < 2e-5:
            break
        c = Qd.mean(0)
        cc = host.closest(c[None])[1][0]
        u = c - cc
        nu = np.linalg.norm(u)
        if nu < 1e-9:                       # centroid sits on the surface
            j = int(np.argmin(d))
            u = Qd[j] - cp[j]
            nu = np.linalg.norm(u)
            if nu < 1e-9:
                break
        u = u / nu
        delta = delta - u * (mn - target)
        nd = np.linalg.norm(delta)
        if nd > cap:
            delta = delta / nd * cap
    return delta


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts", default="work/socks/part_L.npz")
    ap.add_argument("--sock", default="work/socks/mod_L.npz")
    ap.add_argument("--body", default="work/verify/body.npz")
    ap.add_argument("--cuff", type=float, default=0.2372)
    ap.add_argument("--out", default="work/socks/trim_L_low.npz")
    ap.add_argument("--y-max", type=float, default=0.2372)
    ap.add_argument("--y-min", type=float, default=0.0)
    ap.add_argument("--target-mm", type=float, default=0.40)
    a = ap.parse_args(argv)

    d = np.load(a.parts)
    V = d["positions"].astype(np.float64)
    T = d["triangles"].astype(np.int64).reshape(-1, 3)
    UV = d["uv0"].astype(np.float64) if "uv0" in d.files else None
    N = d["normals"].astype(np.float64) if "normals" in d.files else None

    host = Host(a.sock, a.body, a.cuff)
    lab, _ = hm.components(len(V), T)

    pieces = []
    for r in np.unique(lab):
        vid = np.nonzero(lab == r)[0]
        y = float(V[vid][:, 1].mean())
        if a.y_min <= y < a.y_max:
            pieces.append(vid)
    print("SEAT> %d pieces (y in [%.3f, %.3f))" % (len(pieces), a.y_min, a.y_max))

    P = V.copy()
    rows = []
    for vid in pieces:
        Q = V[vid]
        delta = seat(host, Q, a.target_mm / 1000.0)
        Qn = Q + delta
        dn, _cp = host.closest(Qn)
        bd = host.qb.signed_parity(Qn)[0]
        rows.append(dict(v=int(len(vid)), y=round(float(Q[:, 1].mean()), 4),
                         shift_mm=[round(float(x) * 1000, 2) for x in delta],
                         min_mm=round(float(dn.min()) * 1000, 2),
                         med_mm=round(float(np.median(dn)) * 1000, 2),
                         n15=int((dn <= 0.0015).sum()),
                         inside_body=int((bd < -1e-4).sum())))
        print("  v=%3d y=%.3f shift=%s min=%6.2f med=%6.2f n15=%2d inbody=%d"
              % (len(vid), Q[:, 1].mean(), np.round(delta * 1000, 2),
                 dn.min() * 1000, np.median(dn) * 1000,
                 int((dn <= 0.0015).sum()), int((bd < -1e-4).sum())))
        P[vid] = Qn

    vids = np.concatenate(pieces)
    tmask = np.isin(T[:, 0], vids)
    remap = -np.ones(len(V), int)
    remap[vids] = np.arange(len(vids))
    T2 = remap[T[tmask]]
    V2 = P[vids]

    _dd, idx = cKDTree(host.body["V"]).query(V2, k=1)
    W = np.asarray(host.body["W"]).reshape(len(host.body["V"]), -1)[idx]
    I = np.asarray(host.body["I"]).reshape(len(host.body["V"]), -1)[idx]
    hm.save_npz(a.out, V2, T2, None if UV is None else UV[vids],
                None if N is None else N[vids], W, I, name="trim_low")
    print("SEAT> wrote %s comps=%d v=%d t=%d" % (a.out, len(pieces), len(V2), len(T2)))
    with open(a.out.replace(".npz", "_table.json"), "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
