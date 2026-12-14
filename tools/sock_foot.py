# -*- coding: utf-8 -*-
"""The toe envelope: the shape a sock's foot front takes, measured off the bare foot.

The game body's foot has five separate toes, so a shell that follows its surface per
vertex comes out as five tubes.  That is not what a sock looks like: the fabric spans the
grooves between the toes and the front of the foot reads as one rounded cap (confirmed
against the vanilla socks -- `o_cm_socks_00` / `o_cm_socks_02` are one cap with only faint
ridges at the toe edge).

How the shape is measured
-------------------------
Cut the foot with planes across it (constant z, the foot points +z).  Far back a section
is one closed outline; where the toes begin it splits into several small loops, and those
loops are *not* star-shaped about any point, so a plain radial read has deep dips in the
alleys -- that is what throws a vertex-moving attempt into spikes.  The convex hull of the
section is the envelope the fabric actually takes: star-shaped by construction, it spans
the alleys, and its bumps are the soft ridges a sock shows over the toes.  The section
centre comes from the bounding box (a hull centroid jumps the moment the toe loops appear,
and that jump alone warps the surface) and is smoothed along z.

The mapping itself keeps each vertex's z and angle and only changes its radius, so it
cannot fold: the groove vertices simply land on the cap.

    python tools/sock_foot.py --body work/verify/body.npz --side plus --report
"""
import argparse
import os
import sys

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import ConvexHull

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mw.core import mesh as hm  # noqa: E402

EDGES = ((0, 1), (1, 2), (2, 0))
EA = np.array([e[0] for e in EDGES])
EB = np.array([e[1] for e in EDGES])


def cross2(a, b):
    """2D cross product (np.cross dropped 2-vector support)."""
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def section_segments(V, T, zc):
    """Intersect the mesh with the plane z = zc.  Returns (segments, loop count).

    Each crossing triangle gives one segment whose ends sit on two body edges; two
    triangles that share such an edge continue the same outline loop, so a union over the
    shared edges counts the loops exactly.  That count is how the split into toes is
    detected, without guessing a height.
    """
    z = V[:, 2]
    tri = T
    d = z[tri] - zc
    cross = np.zeros((len(tri), 3), bool)
    for e, (a, b) in enumerate(EDGES):
        cross[:, e] = (d[:, a] * d[:, b]) < 0.0
    keep = cross.sum(1) == 2
    if not keep.any():
        return np.zeros((0, 2, 2)), 0
    tri_k = tri[keep]
    dk = d[keep]
    ck = cross[keep]
    order = np.argsort(~ck, axis=1, kind="stable")[:, :2]
    pts = np.zeros((len(tri_k), 2, 2))
    eid = np.zeros((len(tri_k), 2), np.int64)
    rng = np.arange(len(tri_k))
    for j in range(2):
        e = order[:, j]
        a, b = EA[e], EB[e]
        da = dk[rng, a]
        db = dk[rng, b]
        w = da / (da - db)
        va = V[tri_k[rng, a]]
        vb = V[tri_k[rng, b]]
        pts[:, j, :] = va[:, :2] + w[:, None] * (vb[:, :2] - va[:, :2])
        ea = tri_k[rng, a]
        eb = tri_k[rng, b]
        eid[:, j] = np.minimum(ea, eb) * 100000 + np.maximum(ea, eb)
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e1, e2 in eid:
        r1, r2 = find(int(e1)), find(int(e2))
        if r1 != r2:
            parent[r2] = r1
    loops = len({find(int(e)) for e in eid.ravel()})
    return pts, loops


def hull_poly(pts):
    """Ordered convex hull of a section, or None."""
    q = np.unique(np.round(pts.reshape(-1, 2), 7), axis=0)
    if len(q) < 3:
        return None
    try:
        hull = ConvexHull(q)
    except Exception:
        return None
    return q[hull.vertices]


def outline_radius(poly, cen, nang):
    """r(phi) of a convex outline about an interior point: one hit per ray."""
    a = np.linspace(-np.pi, np.pi, nang, endpoint=False)
    u = np.stack([np.cos(a), np.sin(a)], 1)
    e0 = poly - cen
    seg = np.roll(poly, -1, axis=0) - poly
    den = cross2(u[:, None, :], seg[None, :, :])
    with np.errstate(divide="ignore", invalid="ignore"):
        t = cross2(e0[None, :, :], seg[None, :, :]) / den
        s = cross2(e0[None, :, :], u[:, None, :]) / den
    hit = np.isfinite(t) & (t > 0.0) & (s >= -1e-9) & (s <= 1.0 + 1e-9)
    r = np.where(hit, t, -np.inf).max(axis=1)
    return np.where(np.isfinite(r) & (r > 0.0), r, np.nan)


class ToeEnvelope:
    """r(phi) per section plus the section centres."""

    def __init__(self, z, cen, rad, loops, bbox):
        self.z = z              # (nz,) section heights
        self.cen = cen          # (nz, 2) section centres in (x, y)
        self.rad = rad          # (nz, na) outline radius, same angular grid everywhere
        self.loops = loops      # (nz,) loop count per section (1 = one piece, >1 = toes split)
        self.bbox = bbox        # (nz, 4) x_min, x_max, y_min, y_max per section

    def radius(self, z, phi):
        """Envelope radius, bilinear in z and phi (phi in radians, any range).

        The angular grid starts at -pi (`outline_radius`), so the lookup is (phi+pi)/2pi --
        getting this wrong rotates the outline by half a turn, which looks plausible on a
        round leg and wrecks the foot (measured: 13 mm seam error at the cut ring).
        """
        na = self.rad.shape[1]
        zc = np.clip(np.asarray(z, float), self.z[0], self.z[-1])
        k = np.clip(np.searchsorted(self.z, zc) - 1, 0, len(self.z) - 2)
        tz = (zc - self.z[k]) / np.maximum(self.z[k + 1] - self.z[k], 1e-12)
        a = ((np.asarray(phi, float) + np.pi) % (2.0 * np.pi)) / (2.0 * np.pi) * na
        i0 = np.floor(a).astype(np.int64) % na
        i1 = (i0 + 1) % na
        fa = a - np.floor(a)
        r0 = self.rad[k, i0] * (1.0 - fa) + self.rad[k, i1] * fa
        r1 = self.rad[k + 1, i0] * (1.0 - fa) + self.rad[k + 1, i1] * fa
        return r0 * (1.0 - tz) + r1 * tz

    def sample(self, P, off):
        """Place a point on the envelope at its own (z, phi), at radius + standoff.

        The standoff is a *normal* distance, so on a non-circular outline it has to be
        lengthened by sqrt(1+(r'/r)^2) to stay a real distance: otherwise the flat of the
        sole would stand off further than the round of the toes.  The factor is capped
        because a hull corner must not launch a vertex.
        """
        na = self.rad.shape[1]
        zc = np.clip(P[:, 2], self.z[0], self.z[-1])
        k = np.clip(np.searchsorted(self.z, zc) - 1, 0, len(self.z) - 2)
        tz = (zc - self.z[k]) / np.maximum(self.z[k + 1] - self.z[k], 1e-12)
        cen = self.cen[k] * (1.0 - tz)[:, None] + self.cen[k + 1] * tz[:, None]
        phi = np.arctan2(P[:, 1] - cen[:, 1], P[:, 0] - cen[:, 0])
        r = self.radius(zc, phi)
        # the angular slope of r at the sample, from the same bilinear cell
        a = ((phi + np.pi) % (2.0 * np.pi)) / (2.0 * np.pi) * na
        i0 = np.floor(a).astype(np.int64) % na
        fa = a - np.floor(a)
        d0 = (np.roll(self.rad[k], -1, 1) - np.roll(self.rad[k], 1, 1))[np.arange(len(P)), i0]
        d1 = (np.roll(self.rad[k + 1], -1, 1) - np.roll(self.rad[k + 1], 1, 1))[np.arange(len(P)), i0]
        dr = (d0 * (1.0 - fa) + d1 * fa) * (na / 4.0)
        fac = np.clip(np.sqrt(1.0 + (dr / np.maximum(r, 1e-9)) ** 2), 1.0, 1.6)
        rr = r + off * fac
        out = np.stack([cen[:, 0] + rr * np.cos(phi), cen[:, 1] + rr * np.sin(phi), P[:, 2]], 1)
        return out, r


def build(V, T, side, z_back, z_front, y_max=0.10, nz=64, nang=96, smooth=1.2, zsmooth=2.0):
    """Build the envelope from the body mesh, one side only, below y_max."""
    keep = ((side * V[:, 0]) > 0.012) & (V[:, 1] < y_max)
    tri = T[keep[T].all(axis=1)]
    zs = V[tri][:, :, 2]
    z_front = min(z_front, float(zs.max()))
    z_back = max(z_back, float(zs.min()))
    z = np.linspace(z_back, z_front, nz)
    polys, loops = [], np.zeros(nz, np.int64)
    bbox = np.full((nz, 4), np.nan)
    for i, zc in enumerate(z):
        pts, nlp = section_segments(V, tri, zc)
        loops[i] = nlp
        polys.append(hull_poly(pts) if len(pts) else None)
        if len(pts):
            q = pts.reshape(-1, 2)
            bbox[i] = [q[:, 0].min(), q[:, 0].max(), q[:, 1].min(), q[:, 1].max()]
    cen = np.stack([0.5 * (bbox[:, 0] + bbox[:, 1]), 0.5 * (bbox[:, 2] + bbox[:, 3])], 1)
    ok = np.nonzero(np.isfinite(cen[:, 0]))[0]
    for k in range(2):
        cen[:, k] = np.interp(np.arange(nz), ok, cen[ok, k])
        cen[:, k] = gaussian_filter1d(cen[:, k], zsmooth, mode="nearest")
    rad = np.full((nz, nang), np.nan)
    for i in range(nz):
        if polys[i] is None:
            continue
        rad[i] = outline_radius(polys[i], cen[i], nang)
    for i in range(nz):                      # fill sections that could not be measured
        if not np.isfinite(rad[i]).all():
            j = int(np.clip(i - 1, 0, nz - 1))
            if np.isfinite(rad[j]).all():
                rad[i] = rad[j]
    raw = rad.copy()
    for i in range(nz):
        if np.isfinite(rad[i]).all():
            rad[i] = gaussian_filter1d(rad[i], smooth, mode="wrap")
    filled = np.nonzero(np.isfinite(rad[:, 0]))[0]
    for j in range(nang):                    # smooth along z, per angle
        rad[:, j] = np.interp(np.arange(nz), filled, rad[filled, j])
        rad[:, j] = gaussian_filter1d(rad[:, j], zsmooth, mode="nearest")
    # Smoothing may only ever make the envelope bigger.  At the toe tips the outline shrinks
    # fast in z, so a plain gaussian pulls the envelope *inside* the skin there and the cap
    # built on it leaves the tips proud (measured: 50 of 388 toe vertices, up to 1.35 mm).
    rad = np.maximum(rad, raw)
    return ToeEnvelope(z, cen, rad, loops, bbox)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--body", required=True)
    ap.add_argument("--side", required=True, choices=("plus", "minus"))
    ap.add_argument("--z-back", type=float, default=-0.010)
    ap.add_argument("--z-front", type=float, default=0.130)
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    side = 1.0 if a.side == "plus" else -1.0
    b = hm.load_npz(a.body)
    env = build(b["V"], b["T"], side, a.z_back, a.z_front)
    if a.report:
        print("TOE> %d sections, angular bins %d" % (len(env.z), env.rad.shape[1]))
        for i in range(len(env.z)):
            q = env.bbox[i]
            print("TOE>   z %+.4f  loops %d  r %6.1f..%6.1f mm  x %+.3f..%+.3f  y %+.3f..%+.3f"
                  % (env.z[i], env.loops[i], env.rad[i].min() * 1000, env.rad[i].max() * 1000,
                     q[0], q[1], q[2], q[3]))


if __name__ == "__main__":
    main()
