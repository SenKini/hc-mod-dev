"""Garment-vs-garment penetration check.

Reports triangle pairs that actually intersect between two fitted meshes (or between two
component groups of one mesh), so "the two pieces can be worn together" is a measured fact
rather than a look at a render.

    python tools/cloth_pair.py --a work/fit/top_attach.npz --b work/fit/bottom_fixed.npz \
        --json work/fit/pair_top_bot.json

Machine space: the meshes are already in game space (see cloth_verify).
"""
import argparse
import json
import sys

import numpy as np

sys.path.insert(0, 'tools')
from mw.core import mesh as hm
from cloth_snap import TriQuery


def load(path, comps=None):
    z = np.load(path, allow_pickle=True)
    V = np.array(z["positions"], dtype=np.float64)
    T = z["triangles"].reshape(-1, 3).astype(np.int64)
    if comps:
        lab, _ = hm.components(len(V), T)
        keep = np.isin(lab, [int(c) for c in comps])
        m = keep[T[:, 0]] & keep[T[:, 1]] & keep[T[:, 2]]
        T = T[m]
    return V, T


def seg_tri(p0, p1, A, B, C):
    """Moller-Trumbore: does segment p0-p1 cross triangle ABC? (vectorised over pairs)"""
    e1 = B - A
    e2 = C - A
    d = p1 - p0
    h = np.cross(d, e2)
    a = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(a) > 1e-14
    f = np.where(ok, 1.0 / np.where(ok, a, 1.0), 0.0)
    s = p0 - A
    u = f * np.einsum("ij,ij->i", s, h)
    q = np.cross(s, e1)
    v = f * np.einsum("ij,ij->i", d, q)
    t = f * np.einsum("ij,ij->i", e2, q)
    return ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (t >= 0) & (t <= 1)


def pairs(Va, Ta, Vb, Tb, cell=0.02):
    """Candidate (a_tri, b_tri) pairs whose AABBs overlap, from a uniform grid over B."""
    lo = Vb.min(0)
    key = np.floor((Vb[Tb].mean(1) - lo) / cell).astype(np.int64)
    g = {}
    for i, k in enumerate(map(tuple, key)):
        g.setdefault(k, []).append(i)
    A = Va[Ta]
    amin = A.min(1)
    amax = A.max(1)
    k0 = np.floor((amin - lo) / cell).astype(np.int64)
    k1 = np.floor((amax - lo) / cell).astype(np.int64)
    out = []
    for i in range(len(Ta)):
        acc = []
        for x in range(k0[i, 0], k1[i, 0] + 1):
            for y in range(k0[i, 1], k1[i, 1] + 1):
                for z in range(k0[i, 2], k1[i, 2] + 1):
                    acc.extend(g.get((x, y, z), ()))
        for j in acc:
            if (amin[i] <= Vb[Tb[j]].max(0)).all() and (amax[i] >= Vb[Tb[j]].min(0)).all():
                out.append((i, j))
    return np.array(out, dtype=np.int64).reshape(-1, 2)


def tri_area(V, T):
    return np.linalg.norm(np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]), axis=1) * 0.5


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--a-comps", default="")
    ap.add_argument("--b-comps", default="")
    ap.add_argument("--cell", type=float, default=0.02)
    ap.add_argument("--json", default=None)
    ap.add_argument("--inner", default="",
                    help="which side is worn underneath (a|b); enables the visible poke check")
    ap.add_argument("--poke-tol", type=float, default=0.001,
                    help="a vertex of the inner piece this far outside the outer one is visible (m)")
    ap.add_argument("--poke-gate", type=float, default=0.02,
                    help="only vertices this close to the outer piece are judged (m)")
    ap.add_argument("--name-a", default="A")
    ap.add_argument("--name-b", default="B")
    a = ap.parse_args()

    Va, Ta = load(a.a, a.a_comps)
    Vb, Tb = load(a.b, a.b_comps)
    print("%s: %d tri   %s: %d tri" % (a.name_a, len(Ta), a.name_b, len(Tb)))
    c = pairs(Va, Ta, Vb, Tb, a.cell)
    print("candidate pairs %d" % len(c))
    hits = []
    if len(c):
        i, j = c[:, 0], c[:, 1]
        A = Va[Ta[i]]
        B = Vb[Tb[j]]
        for k in range(3):
            for m in range(3):
                hit = seg_tri(A[:, k], A[:, (k + 1) % 3], B[:, m], B[:, (m + 1) % 3], B[:, (m + 2) % 3])
                for t in np.flatnonzero(hit):
                    hits.append((i[t], j[t]))
        # the other way round covers the cases where only B's edge crosses A
        for k in range(3):
            for m in range(3):
                hit = seg_tri(B[:, k], B[:, (k + 1) % 3], A[:, m], A[:, (m + 1) % 3], A[:, (m + 2) % 3])
                for t in np.flatnonzero(hit):
                    hits.append((i[t], j[t]))
    hits = sorted(set(hits))
    aa = tri_area(Va, Ta)
    ab = tri_area(Vb, Tb)
    ta = sorted(set(h[0] for h in hits))
    tb = sorted(set(h[1] for h in hits))
    area_a = float(aa[ta].sum()) if ta else 0.0
    area_b = float(ab[tb].sum()) if tb else 0.0
    print("INTERSECT: %d triangle pairs | %s %d/%d tris (%.2f cm2) | %s %d/%d tris (%.2f cm2)"
          % (len(hits), a.name_a, len(ta), len(Ta), area_a * 1e4, a.name_b, len(tb), len(Tb), area_b * 1e4))

    poke = None
    if a.inner in ("a", "b"):
        Vin, Tin = (Va, Ta) if a.inner == "a" else (Vb, Tb)
        Vout, Tout = (Vb, Tb) if a.inner == "a" else (Va, Ta)
        name_in = a.name_a if a.inner == "a" else a.name_b
        name_out = a.name_b if a.inner == "a" else a.name_a
        triq = TriQuery(Vout, Tout)
        d, s, _, _ = triq.signed(Vin)
        s = np.where(d < a.poke_gate, s, -1.0)
        out_verts = np.flatnonzero(s > a.poke_tol)
        print("POKE: %s outside %s by more than %.1f mm: %d/%d verts (max %+.2f mm)"
              % (name_in, name_out, a.poke_tol * 1000, len(out_verts), len(Vin),
                 (s.max() * 1000) if len(s) else 0.0))
        for v in out_verts[:8]:
            print("   v%-5d %s  %+.2f mm outside" % (v, np.round(Vin[v], 4), s[v] * 1000))
        poke = dict(inner=name_in, outer=name_out, verts=int(len(out_verts)), total=int(len(Vin)),
                    max_mm=round(float(s.max() * 1000), 2))

    ok = (poke is None or poke["verts"] == 0)
    print("VERDICT: %s" % ("PASS" if ok else "FAIL"))
    out = dict(name_a=a.name_a, name_b=a.name_b, tri_a=len(Ta), tri_b=len(Tb),
               pairs=len(hits), tris_a=len(ta), tris_b=len(tb),
               area_a_cm2=round(area_a * 1e4, 2), area_b_cm2=round(area_b * 1e4, 2),
               poke=poke, verdict="PASS" if ok else "FAIL",
               where=[dict(side="a", tri=int(t), center=[round(float(x), 4) for x in Va[Ta[t]].mean(0)],
                           area_cm2=round(float(aa[t] * 1e4), 3)) for t in ta[:40]]
                     + [dict(side="b", tri=int(t), center=[round(float(x), 4) for x in Vb[Tb[t]].mean(0)],
                             area_cm2=round(float(ab[t] * 1e4), 3)) for t in tb[:40]])
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("PAIR> wrote %s" % a.json)


if __name__ == "__main__":
    main()
