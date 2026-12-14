# -*- coding: utf-8 -*-
"""Shrink-wrap floating parts of a garment onto the body (straps, ribbons, bands).

A strap modelled for another body sits a centimetre off the back while the rest of the
garment hugs.  The cage solve cannot fix it: the strap is far from the body, so the
clearance penalty never fires, and the smooth cage field only carries it along.

This tool picks whole connected components by their mean signed distance and pulls them
onto the body with a *smoothed* displacement along the body normal.  Smoothing the
magnitude before moving is what keeps a round strap round: both walls of the tube are
pushed by nearly the same amount, so the tube translates instead of collapsing onto the
skin.  Vertices that already sit at the clearance do not move, so the strap ends stay
pinned where they are sewn on and the pull fades out along its length.

    python tools/cloth_snap.py --fit work/fit/top_final.npz --body work/geom/body.npz \
        --out work/fit/top_snap.npz --zmax 0.0 --ymin 1.05 --nmax 400 --clearance 0.002

Second pass, `--attach-only`: pulling a strap onto the skin can bury the millimetres of it
that were flush with another piece of the same garment (collar rim, bodice edge), and the
strap then looks cut off where it meets that piece.  For every moved vertex that was
touching the rest of the garment before the snap (|signed distance| <= --attach-window),
this pass restores its signed distance to the rest of the garment to at least its original
value + --attach-eps, pushing along the garment's own normal.  --ref names the file the
original distance is read from (the pre-snap mesh):

    python tools/cloth_snap.py --fit work/fit/top_final.npz --ref work/fit/top_chord.npz \
        --body work/geom/body.npz --attach-only --comps 51 --out work/fit/top_attach.npz

    --list 只打印各连通块的统计，不写文件
"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm  # noqa: E402


def neighbours(nvert, T):
    nb = [[] for _ in range(nvert)]
    for t in T:
        for k in range(3):
            nb[t[k]].extend([t[(k + 1) % 3], t[(k + 2) % 3]])
    return [np.array(sorted(set(x)), dtype=np.int64) if x else np.array([], np.int64) for x in nb]


class TriQuery:
    """Exact closest-triangle query against a coarse garment surface.

    SurfaceQuery's candidate search keys on the nearest few *vertices*; garment triangles
    are centimetre-sized, so it can miss the triangle that is actually closest.  Brute
    force over a few thousand triangles is cheap enough to be exact here.
    """

    def __init__(self, V, T):
        self.V = V
        self.T = np.asarray(T, dtype=np.int64).reshape(-1, 3)
        self.A = V[self.T[:, 0]]
        self.B = V[self.T[:, 1]]
        self.C = V[self.T[:, 2]]
        n = np.cross(self.B - self.A, self.C - self.A)
        self.N = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)

    def signed(self, P, chunk=64):
        """(distance, signed distance with the garment's outward normal positive, normal, closest point)."""
        P = np.asarray(P, dtype=np.float64)
        m = len(self.T)
        dist = np.empty(len(P))
        sign = np.empty(len(P))
        nrm = np.empty((len(P), 3))
        ncp = np.empty((len(P), 3))
        for s in range(0, len(P), chunk):
            p = P[s:s + chunk]
            k = len(p)
            cp, _ = hm.closest_on_triangles(np.repeat(p, m, 0), np.tile(self.A, (k, 1)),
                                            np.tile(self.B, (k, 1)), np.tile(self.C, (k, 1)))
            cp = cp.reshape(k, m, 3)
            d = np.linalg.norm(p[:, None, :] - cp, axis=2)
            j = d.argmin(1)
            r = np.arange(k)
            dist[s:s + chunk] = d[r, j]
            nrm[s:s + chunk] = self.N[j]
            sign[s:s + chunk] = np.einsum("ij,ij->i", p - cp[r, j], self.N[j])
            ncp[s:s + chunk] = cp[r, j]
        return dist, sign, nrm, ncp


def geodesic(sel, nbl, V, seeds):
    """Shortest distance along the surface from the seed vertices (Dijkstra over edges)."""
    import heapq

    dist = np.full(len(sel), np.inf)
    dist[seeds] = 0.0
    heap = [(0.0, int(i)) for i in np.flatnonzero(seeds)]
    heapq.heapify(heap)
    while heap:
        du, u = heapq.heappop(heap)
        if du > dist[u] + 1e-12:
            continue
        for v in nbl[u]:
            nd = du + np.linalg.norm(V[sel[u]] - V[sel[v]])
            if nd < dist[v] - 1e-12:
                dist[v] = nd
                heapq.heappush(heap, (float(nd), int(v)))
    return dist


def restore_ends(V, Vr, sel, nbl, length, smooth, span):
    """Put the free lower ends back where they were authored once the strap sits on the skin.

    The strap ends were authored 1-2 cm proud of the bodice edge, so they cover it and read as
    sewn on; pulled onto the skin they slide off the edge and the strap looks cut short.  The
    lowest `span` of the part returns to its authored position and the correction fades out
    along the strap over --restore-len, so only the last couple of centimetres move.
    """
    y = V[sel][:, 1]
    seeds = y <= y.min() + span
    geo = geodesic(sel, nbl, V, seeds)
    w = np.clip(1.0 - geo / max(length, 1e-6), 0.0, 1.0)
    w = w * w * (3.0 - 2.0 * w)
    for _ in range(smooth):
        nsum = np.zeros_like(w)
        ncnt = np.zeros_like(w)
        for gi in range(len(sel)):
            k = nbl[gi]
            if len(k):
                nsum[gi] = w[k].sum()
                ncnt[gi] = len(k)
        w = np.where(ncnt > 0, 0.5 * w + 0.5 * nsum / np.maximum(ncnt, 1), w)
    w = np.where(np.isfinite(geo), w, 0.0)
    D = (Vr[sel] - V[sel]) * w[:, None]
    V = V.copy()
    V[sel] += D
    print("RESTORE: %d end verts, fade over %.0f mm, restored up to %.2f mm"
          % (int((w > 0.02).sum()), length * 1000, np.linalg.norm(D, axis=1).max() * 1000))
    return V


def rejoin_ends(V, Vr, sel, nbl, insel, T, lab, to, length, gate, smooth):
    """Re-join the ends of the moved part that belong on another piece.

    The strap tips were authored lying on the bodice rim (0.1-4 mm away).  Pulled onto the skin
    they lift 4-15 mm off that rim and the strap reads as cut short of the blue.  The tips that
    were authored on the rim return to their authored position, fading out along the strap over
    --rejoin-len, so only the last couple of centimetres move.
    """
    keep = np.isin(lab, to)
    tm = ~(insel[T[:, 0]] | insel[T[:, 1]] | insel[T[:, 2]]) & keep[T[:, 0]] & keep[T[:, 1]] & keep[T[:, 2]]
    d0, _, _, _ = TriQuery(Vr, T[tm]).signed(Vr[sel])
    seeds = d0 < gate
    if not seeds.any():
        print("REJOIN: no end was authored within %.0f mm of the target pieces" % (gate * 1000))
        return V
    geo = geodesic(sel, nbl, V, seeds)
    w = np.clip(1.0 - geo / max(length, 1e-6), 0.0, 1.0)
    w = w * w * (3.0 - 2.0 * w)
    for _ in range(smooth):
        nsum = np.zeros_like(w)
        ncnt = np.zeros_like(w)
        for gi in range(len(sel)):
            k = nbl[gi]
            if len(k):
                nsum[gi] = w[k].sum()
                ncnt[gi] = len(k)
        w = np.where(ncnt > 0, 0.5 * w + 0.5 * nsum / np.maximum(ncnt, 1), w)
    w = np.where(np.isfinite(geo), w, 0.0)
    D = (Vr[sel] - V[sel]) * w[:, None]
    V = V.copy()
    V[sel] += D
    print("REJOIN: %d ends within %.0f mm, fade over %.0f mm, moved up to %.2f mm"
          % (int(seeds.sum()), gate * 1000, length * 1000, np.linalg.norm(D, axis=1).max() * 1000))
    return V


def fit_over(V, sel, nbl, sq, inner, gap, relax, smooth, rounds):
    """Lift the piece clear of a garment worn underneath it.

    Both standoffs are measured in the body's distance field: a point of the outer piece must
    stay at least `gap` further from the skin than the inner surface it covers, otherwise the
    inner piece pokes through it.  Points already clear are left alone.
    """
    triq = TriQuery(inner["V"], inner["T"])
    for rd in range(rounds):
        _, _, _, cp = triq.signed(V[sel])
        g = np.abs(sq.signed(cp)[0])
        sd, _, bn, _ = sq.signed(V[sel])
        need = np.maximum(0.0, (g + gap) - sd)
        need = np.minimum(need * relax, 0.004)
        if need.max() <= 2e-5:
            print("OVER round %d: nothing pokes through" % rd)
            break
        for _ in range(smooth):
            nsum = np.zeros_like(need)
            ncnt = np.zeros_like(need)
            for gi in range(len(sel)):
                k = nbl[gi]
                if len(k):
                    nsum[gi] = need[k].sum()
                    ncnt[gi] = len(k)
            need = np.where(ncnt > 0, 0.5 * need + 0.5 * nsum / np.maximum(ncnt, 1), need)
        V = V.copy()
        V[sel] += bn * need[:, None]
        print("OVER round %d: %d verts lifted, max %.2f mm"
              % (rd, int((need > 2e-5).sum()), need.max() * 1000))
    _, _, _, cp = triq.signed(V[sel])
    g = np.abs(sq.signed(cp)[0])
    sd, _, _, _ = sq.signed(V[sel])
    bad = sd < g + gap - 1e-5
    print("OVER final: %d/%d verts still inside the covered piece" % (int(bad.sum()), len(sel)))
    return V


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", required=True, help="input npz (positions/triangles)")
    ap.add_argument("--body", required=True, help="body npz")
    ap.add_argument("--out", default=None, help="output npz")
    ap.add_argument("--list", action="store_true", help="print component stats only")
    ap.add_argument("--all", action="store_true", help="select every vertex")
    ap.add_argument("--comps", default="", help="explicit component ids (overrides the filters)")
    ap.add_argument("--sd-min", type=float, default=0.006,
                    help="select components whose mean signed distance exceeds this (m)")
    ap.add_argument("--ymin", type=float, default=-9.0)
    ap.add_argument("--ymax", type=float, default=9.0)
    ap.add_argument("--zmax", type=float, default=9.0, help="component centroid z below this")
    ap.add_argument("--nmin", type=int, default=1)
    ap.add_argument("--nmax", type=int, default=400, help="skip big pieces (the garment body)")
    ap.add_argument("--clearance", type=float, default=0.002, help="target distance to the skin")
    ap.add_argument("--smooth", type=int, default=6, help="Laplacian passes on the displacement")
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--relax", type=float, default=0.8, help="fraction of the deficit applied per round")
    ap.add_argument("--max-move", type=float, default=0.006, help="per-round cap (m)")
    ap.add_argument("--skip-snap", action="store_true",
                    help="skip the body snap; only run --restore on the current geometry")
    ap.add_argument("--rejoin", action="store_true",
                    help="re-join the ends that belong on the pieces in --to")
    ap.add_argument("--to", default="48", help="component ids the ends belong on (comma separated)")
    ap.add_argument("--ref", default=None,
                    help="mesh the end positions are taken from (default: --fit)")
    ap.add_argument("--rejoin-gate", type=float, default=0.005,
                    help="ends authored this close to the target piece are re-joined (m)")
    ap.add_argument("--rejoin-len", type=float, default=0.02,
                    help="fade length along the part (m)")
    ap.add_argument("--rejoin-smooth", type=int, default=2)
    ap.add_argument("--over", default=None,
                    help="garment worn underneath the selection (npz); lifts the selection clear of it")
    ap.add_argument("--over-gap", type=float, default=0.001,
                    help="kept this much further off the skin than the garment below (m)")
    ap.add_argument("--over-smooth", type=int, default=4)
    ap.add_argument("--over-rounds", type=int, default=8)
    a = ap.parse_args()

    body = hm.load_npz(a.body)
    sq = hm.SurfaceQuery(body["V"], body["T"])
    d = np.load(a.fit, allow_pickle=True)
    V = np.array(d["positions"], dtype=np.float64)
    T = d["triangles"].reshape(-1, 3)
    lab, sizes = hm.components(len(V), T)
    nb = neighbours(len(V), T)

    stats = []
    for c in np.unique(lab):
        idx = np.flatnonzero(lab == c)
        sd, _, _, _ = sq.signed(V[idx])
        stats.append(dict(c=int(c), n=len(idx), sd=float(sd.mean()), sdmax=float(sd.max()),
                          ct=V[idx].mean(0)))
    if a.list:
        print("%-5s %5s %8s %8s  center" % ("comp", "n", "sd_mean", "sd_max"))
        for s in sorted(stats, key=lambda s: -s["sd"]):
            print("%-5d %5d %7.1f %7.1f  %.3f %.3f %.3f"
                  % (s["c"], s["n"], s["sd"] * 1000, s["sdmax"] * 1000, *s["ct"]))
        return

    if a.all:
        want = [s["c"] for s in stats]
    elif a.comps:
        want = [int(x) for x in a.comps.split(",") if x]
    else:
        want = [s["c"] for s in stats
                if s["sd"] > a.sd_min and s["ct"][1] > a.ymin and s["ct"][1] < a.ymax
                and s["ct"][2] < a.zmax and a.nmin <= s["n"] <= a.nmax]
    if not want:
        raise SystemExit("no component selected")
    sel = np.flatnonzero(np.isin(lab, want))
    print("SNAP components %s (%d verts, %d comps)"
          % (want, len(sel), len(want)))
    for s in stats:
        if s["c"] in want:
            print("  comp %-4d n=%-4d sd mean %5.1f max %5.1f mm  center %.3f %.3f %.3f"
                  % (s["c"], s["n"], s["sd"] * 1000, s["sdmax"] * 1000, *s["ct"]))

    insel = np.zeros(len(V), bool)
    insel[sel] = True
    if not a.skip_snap:
        for rd in range(a.rounds):
            sd, cp, nrm, _ = sq.signed(V)
            need = np.where(insel, np.maximum(0.0, sd - a.clearance), 0.0)
            if need.max() <= 1e-5:
                print("SNAP round %d: nothing left to pull in" % rd)
                break
            need = np.minimum(need, a.max_move) * a.relax
            for _ in range(a.smooth):
                nsum = np.zeros_like(need)
                ncnt = np.zeros_like(need)
                for vid in sel:
                    if len(nb[vid]):
                        nsum[vid] = need[nb[vid]].sum()
                        ncnt[vid] = len(nb[vid])
                need = np.where(ncnt > 0, 0.5 * need + 0.5 * nsum / np.maximum(ncnt, 1), need)
            D = -nrm * need[:, None]
            D[~insel] = 0.0
            V = V + D
            sd2, _, _, _ = sq.signed(V[sel])
            print("SNAP round %d: max move %.2f mm -> sd mean %5.1f max %5.1f mm"
                  % (rd, np.linalg.norm(D, axis=1).max() * 1000, sd2.mean() * 1000, sd2.max() * 1000))

        sd, _, _, _ = sq.signed(V[sel])
        print("SNAP final: %d verts, sd mean %.2f mm, max %.2f mm, min %.2f mm"
              % (len(sel), sd.mean() * 1000, sd.max() * 1000, sd.min() * 1000))

    if a.rejoin:
        Vr = np.array(np.load(a.ref or a.fit, allow_pickle=True)["positions"], dtype=np.float64)
        loc = np.full(len(V), -1, dtype=np.int64)
        loc[sel] = np.arange(len(sel))
        nbl = [np.array([loc[x] for x in nb[vid] if loc[x] >= 0], dtype=np.int64) for vid in sel]
        to = tuple(int(x) for x in a.to.split(",") if x)
        V = rejoin_ends(V, Vr, sel, nbl, insel, T, lab, to, a.rejoin_len, a.rejoin_gate,
                        a.rejoin_smooth)
        sd3, _, _, _ = sq.signed(V[sel])
        print("REJOIN body check: sd mean %.2f mm, max %.2f mm, min %.2f mm"
              % (sd3.mean() * 1000, sd3.max() * 1000, sd3.min() * 1000))

    if a.over:
        loc = np.full(len(V), -1, dtype=np.int64)
        loc[sel] = np.arange(len(sel))
        nbl = [np.array([loc[x] for x in nb[vid] if loc[x] >= 0], dtype=np.int64) for vid in sel]
        oz = np.load(a.over, allow_pickle=True)
        inner = dict(V=np.array(oz["positions"], dtype=np.float64),
                     T=oz["triangles"].reshape(-1, 3).astype(np.int64))
        V = fit_over(V, sel, nbl, sq, inner, a.over_gap, 1.0, a.over_smooth, a.over_rounds)
        sd3, _, _, _ = sq.signed(V[sel])
        print("OVER body check: sd mean %.2f mm, max %.2f mm, min %.2f mm"
              % (sd3.mean() * 1000, sd3.max() * 1000, sd3.min() * 1000))

    if not a.out:
        raise SystemExit("--out required")
    out = {}
    for k in d.files:
        out[k] = d[k]
    out["positions"] = V
    np.savez(a.out, **out)
    print("SNAP> wrote %s" % a.out)


if __name__ == "__main__":
    main()
