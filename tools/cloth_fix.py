# -*- coding: utf-8 -*-
"""Repair a garment's rest-pose fit against the HC body with one coherent normal
displacement field (shape-preserving by construction).

Why one field and not per-cycle re-projection: re-projecting every vertex onto "whatever
surface is nearest right now" makes thin decorations flip between the two sides of the
body between passes, which tears them apart (measured: a 1.5 mm edge became 104 mm).
So the direction field is the body's surface normal (smooth and single-valued), the
magnitude is a Laplacian-smoothed requirement, and the displacement is capped per pass.

Pipeline
  1. similarity placement (from --align) -- the only global change; source shape survives
  2. need_i = clamp(clearance - sd_i, 0, cap) with sd_i the signed distance to the body
  3. smooth `need` over the garment's own connectivity (low-frequency bulge, not spikes)
  4. P += need * n_body, repeat up to --passes times (cap per pass), re-measuring each pass
  5. report the shape cost (edge strain, tear signature) and the residual penetration

usage:
  python tools/cloth_fix.py --src work/art/top_src.json --body work/geom/body.npz \
      --align work/fit/top_align.json --out work/fit/top_fixed.npz \
      --tight 衣服:0.002 --tight 腰带:0.002 --tight 背带:0.002 --tight 背饰:0.002 \
      --tight 腰饰:0.002 --tight 脖饰:0.002 --free 裙后:0.0
"""
import argparse
import json
import os
import sys

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
from mw.core import mesh as hm


def to_game(V, s, t):
    return np.stack([V[:, 0], V[:, 2], -V[:, 1]], axis=1) * s + np.asarray(t)


def smooth_field(values, edges, nvert, iters):
    """Umbrella smoothing of a per-vertex vector field over `edges`."""
    v = np.asarray(values, dtype=np.float64).copy()
    if len(edges) == 0 or iters <= 0:
        return v
    deg = np.zeros(nvert)
    np.add.at(deg, edges[:, 0], 1)
    np.add.at(deg, edges[:, 1], 1)
    deg[deg == 0] = 1.0
    acc = np.empty_like(v)
    for _ in range(iters):
        acc[:] = 0.0
        np.add.at(acc, edges[:, 0], v[edges[:, 1]])
        np.add.at(acc, edges[:, 1], v[edges[:, 0]])
        v = 0.5 * v + 0.5 * (acc / deg.reshape((-1,) + (1,) * (v.ndim - 1)))
    return v


def unique_edges(T):
    return np.unique(np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1), axis=0)


def subdivide_long_edges(V, T, uv0, vert_comp, tri_mat, thresh):
    """Split every edge longer than `thresh` at its midpoint (1->2/3/4 triangle split).

    A triangle spanning a concave body region is a chord: its middle dips below the surface
    by roughly edge^2/(2*R). Halving the edge quarters that sag, which is what removes the
    residual poke-through in the gluteal fold without inflating the article. UVs are
    averaged, so the only cost is a slight smear on the split triangles - acceptable for a
    plain-textured article, and the reason this is opt-in.
    """
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    el = np.linalg.norm(V[e[:, 0]] - V[e[:, 1]], axis=1)
    long_e = np.unique(np.sort(e[el > thresh], axis=1), axis=0)
    if len(long_e) == 0:
        return V, T, uv0, vert_comp, tri_mat, 0, np.zeros((0, 2), int)
    mid = 0.5 * (V[long_e[:, 0]] + V[long_e[:, 1]])
    base = len(V)
    key = {(int(x), int(y)): base + i for i, (x, y) in enumerate(long_e)}
    V = np.vstack([V, mid])
    if uv0 is not None:
        uv0 = np.vstack([uv0, 0.5 * (uv0[long_e[:, 0]] + uv0[long_e[:, 1]])])
    vert_comp = np.concatenate([vert_comp, vert_comp[long_e[:, 0]]])

    def mid_of(x, y):
        return key.get((min(x, y), max(x, y)))

    out_t, out_m = [], []
    for t, m in zip(T, tri_mat):
        a, b, c = int(t[0]), int(t[1]), int(t[2])
        ab, bc, ca = mid_of(a, b), mid_of(b, c), mid_of(c, a)
        n = (ab is not None) + (bc is not None) + (ca is not None)
        start = len(out_t)
        if n == 0:
            out_t.append((a, b, c))
        elif n == 3:
            out_t += [(a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)]
        elif n == 1:
            if ab is not None:
                out_t += [(a, ab, c), (ab, b, c)]
            elif bc is not None:
                out_t += [(a, b, bc), (a, bc, c)]
            else:
                out_t += [(a, b, ca), (ca, b, c)]
        else:
            if ab is None:
                out_t += [(a, b, bc), (a, bc, ca), (bc, c, ca)]
            elif bc is None:
                out_t += [(a, ab, ca), (ab, b, ca), (b, c, ca)]
            else:
                out_t += [(a, ab, bc), (a, bc, c), (ab, b, bc)]
        out_m += [m] * (len(out_t) - start)
    return (V, np.array(out_t, dtype=T.dtype), uv0, vert_comp,
            np.array(out_m, dtype=tri_mat.dtype), len(long_e), long_e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=None)
    ap.add_argument("--body", required=True)
    ap.add_argument("--align", default=None)
    ap.add_argument("--from-npz", default=None,
                    help="refine an already placed mesh instead of placing a source export")
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", default=None)
    ap.add_argument("--tight", action="append", default=[], help="material:clearance_m")
    ap.add_argument("--free", action="append", default=[], help="material:clearance_m (no-penetration only)")
    ap.add_argument("--conform", action="append", default=[],
                    help="material:alpha (0..1): pull floating vertices onto the body+clearance "
                         "surface.  For tight articles (panties, stockings) only; it trades a "
                         "little shape fidelity for not looking loose.")
    ap.add_argument("--project", action="append", default=[],
                    help="material:clearance: shrink-wrap those materials onto the body surface "
                         "offset by clearance (the BodySlide 'conform' operation)")
    ap.add_argument("--depth", choices=["parity", "ray", "radial"], default="parity",
                    help="how the body's surface is measured.  parity = closest point + ray "
                         "parity sign (fast, dies inside the pelvic cavity where the mesh is an "
                         "open shell); ray = fire from outside along the garment normal; radial = "
                         "fire from outside along the horizontal direction away from the body "
                         "axis (correct for anything that wraps the torso: panties, belts)")
    ap.add_argument("--axis-z", type=float, default=-0.015, help="body axis z for --depth radial")
    ap.add_argument("--default-clearance", type=float, default=0.002)
    ap.add_argument("--cap", type=float, default=0.012, help="max displacement per pass")
    ap.add_argument("--subdivide", type=float, default=0.0,
                    help="split edges longer than this (m) before fixing - removes the chord "
                         "sag that a vertex-level offset cannot see")
    ap.add_argument("--passes", type=int, default=10)
    ap.add_argument("--bridge", type=int, default=0,
                    help="before each push, relax the vertices that are still under the skin "
                         "towards their neighbours' average position.  A tight article spanning "
                         "a concave body region (the sacral notch, the gluteal cleft, the "
                         "armpit) is a chord: projecting each vertex onto the nearest surface "
                         "keeps the chord and only the article's own tension can bridge it.")
    ap.add_argument("--smooth-iters", type=int, default=24)
    ap.add_argument("--poke-radius", type=float, default=0.025, help="search radius for skin poking through a triangle interior")
    ap.add_argument("--poke-max", type=float, default=0.03, help="cap on the poke-through push")
    ap.add_argument("--poke", type=int, default=0, help="run this many passes of the skin-through-fabric operator")
    ap.add_argument("--snap", type=int, default=0, help="hard-project violating vertices onto body+clearance for this many passes")
    ap.add_argument("--floor", type=float, default=0.7,
                    help="after smoothing, a violating vertex still moves at least this "
                         "fraction of its raw displacement (smoothing alone dilutes a small "
                         "isolated violation into nothing)")
    a = ap.parse_args()

    g = hm.load_src(a.src) if a.src else None
    b = hm.load_npz(a.body)
    if a.from_npz:
        d = np.load(a.from_npz, allow_pickle=True)
        V = d["positions"].astype(float)
        T = d["triangles"].astype(int).reshape(-1, 3)
        tri_mat = d["tri_mat"].astype(int)
        mats = [str(m) for m in d["mats"]]
        uv0 = d["uv0"] if "uv0" in d else None
        vert_comp = d["vert_comp"] if "vert_comp" in d else np.zeros(len(V), int)
        al = {"from_npz": os.path.abspath(a.from_npz)}
    else:
        if not (a.src and a.align):
            sys.exit("either --src + --align or --from-npz is required")
        al = json.load(open(a.align, encoding="utf-8"))
        V = to_game(g["V"], al["s"], [al["tx"], al["ty"], al["tz"]])
        T = g["T"]
        tri_mat = g["tri_mat"]
        mats = g["mats"]
        uv0 = g["UV"]
        vert_comp = g["vert_comp"]
    V_place = V.copy()


    if a.subdivide > 0:
        for rnd in range(2):
            V, T, uv0, vert_comp, tri_mat, nspl, long_e = subdivide_long_edges(
                V, T, uv0, vert_comp, tri_mat, a.subdivide)
            V_place = np.vstack([V_place, 0.5 * (V_place[long_e[:, 0]] + V_place[long_e[:, 1]])])
            if nspl == 0:
                break
            print("FIX> subdivision %d: split %d long edges -> %d verts / %d tris"
                  % (rnd + 1, nspl, len(V), len(T)))

    clearance = np.full(len(V), a.default_clearance)
    conform = np.zeros(len(V))
    for name in mats:
        for spec in a.tight + a.free:
            mn, _, cl = spec.partition(":")
            if mn == name:
                clearance[np.isin(np.arange(len(V)), np.unique(T[tri_mat == mats.index(name)]))] = float(cl)
        for spec in a.conform:
            mn, _, al_ = spec.partition(":")
            if mn == name:
                conform[np.isin(np.arange(len(V)), np.unique(T[tri_mat == mats.index(name)]))] = float(al_)

    sq = hm.SurfaceQuery(b["V"], b["T"])
    BV = np.asarray(b["V"], dtype=float)
    edges = unique_edges(T)

    # ---- shrink-wrap phase (tight articles): every vertex lands exactly on the body
    # surface + clearance.  One step, no iteration: this is a projection, not an offset.
    for spec in a.project:
        mn, _, val = spec.partition(":")
        if mn not in mats:
            continue
        vids = np.unique(T[tri_mat == mats.index(mn)])
        cl = float(val)
        sd, cp, nrm, ti = sq.signed_parity(V[vids])
        V[vids] = cp + nrm * cl
        print("FIX> project %s: %d verts onto body+%.1f mm (was: median %+.1f mm, min %+.1f mm)"
              % (mn, len(vids), cl * 1000, np.median(sd) * 1000, sd.min() * 1000))

    # Outward garment normals, component-wise winding check against the body: a flipped
    # piece would turn "inflate" into "collapse".
    n_g = hm.vertex_normals(V, T)
    nb_vert = hm.vertex_normals(b["V"], b["T"])
    lab, _ = hm.components(len(V), T)
    _, _, bti, bbary = sq.closest(V)
    nb_near = np.einsum("ij,ijk->ik", bbary, nb_vert[b["T"][bti]])
    for c in np.unique(lab):
        sel = lab == c
        if np.einsum("ij,ij->i", n_g[sel], nb_near[sel]).mean() < 0:
            n_g[sel] *= -1.0

    def ray_depth(P, N):
        """Signed distance to the body along N, measured from a point `off` metres outside.

        d>0  the point is outside the body by d
        d<0  the point is inside by -d

        A ray fired from outside always meets the body's outer surface first, so this
        stays correct inside the pelvic cavity, where the mesh is an open shell and the
        ray-parity vote cannot decide in/out at all (measured: panty vertices 100 mm
        inside the buttocks were reported "outside" by 4 mm).
        """
        start = P + N * off
        t, tri = sq.ray_hits(start, N, maxd=off + 0.35)
        d = np.full(len(P), np.nan)
        ok = np.isfinite(t)
        d[ok] = t[ok] - off
        return d, tri, ok

    def face_need(V, T):
        """Per-vertex push required because a *triangle interior* is inside the body.

        A triangle spanning a concave body region dips below the surface by edge^2/(2R)
        while its three corners are all legal; a decoration half sunk into the skin has
        the same signature. Neither shows up in any per-vertex test.
        """
        C = V[T].mean(axis=1)
        nf = n_g[T].mean(axis=1)
        nf /= np.maximum(np.linalg.norm(nf, axis=1), 1e-12)[:, None]
        if a.depth in ("ray", "radial"):
            dirf = radial_dir(C, nf) if a.depth == "radial" else nf
            d, _, ok = ray_depth(C, dirf)
        else:
            d, _, _, _ = sq.signed_parity(C)
            ok = np.ones(len(C), bool)
        extra_t = np.where(ok, np.clip(clearance[T[:, 0]] - d, 0.0, a.cap), 0.0)
        out = np.zeros(len(V))
        if np.any(extra_t > 1e-6):
            for k in range(3):
                np.maximum.at(out, T[:, k], extra_t)
        return out

    def radial_dir(P, fallback):
        """Horizontal direction away from the body axis; falls back to the given per-point
        normal near the axis (the crotch strip), where the radial direction is undefined."""
        u = P.copy()
        u[:, 1] = 0.0
        u[:, 2] -= a.axis_z
        r = np.linalg.norm(u[:, [0, 2]], axis=1)
        okr = r > 0.03
        u[okr] /= r[okr, None]
        u[~okr] = fallback[~okr]
        return u

    def poke_need(V, T):
        """Per-vertex push needed because *skin pokes through a triangle's interior*.

        The complement of face_need: there a triangle's interior was under the skin; here a
        body vertex sits in front of a triangle and projects inside it.  Edges and openings
        cannot trigger it (the vertex must fall inside the triangle), so a design's own cut
        out (a backless back, a slit) is left alone -- this only closes skin that is coming
        through the fabric itself.
        """
        C = V[T].mean(axis=1)
        nf = hm.vertex_normals(V, T)[T].mean(axis=1)
        nf /= np.maximum(np.linalg.norm(nf, axis=1), 1e-12)[:, None]
        tree = cKDTree(BV)
        need_t = np.zeros(len(T))
        near = tree.query_ball_point(C, a.poke_radius)
        for i, ids in enumerate(near):
            if not ids:
                continue
            P = BV[np.asarray(ids, dtype=np.int64)]
            rel = P - C[i]
            h = rel @ nf[i]
            okd = (h > 1e-5) & (h < a.poke_radius)
            if not np.any(okd):
                continue
            # project into the triangle's plane and test barycentric containment
            a3 = V[T[i, 0]]
            e1 = V[T[i, 1]] - a3
            e2 = V[T[i, 2]] - a3
            q = rel[okd] - h[okd, None] * nf[i]
            den = float(e1 @ e1) * float(e2 @ e2) - float(e1 @ e2) ** 2
            den = den if abs(den) > 1e-14 else 1e-14
            qe1 = q @ e1
            qe2 = q @ e2
            e12 = float(e1 @ e2)
            u = (qe1 * float(e2 @ e2) - qe2 * e12) / den
            vv = (qe2 * float(e1 @ e1) - qe1 * e12) / den
            inside = (u >= -0.02) & (vv >= -0.02) & (u + vv <= 1.02)
            if np.any(inside):
                need_t[i] = float(np.max(h[okd][inside]))
        if not np.any(need_t > 1e-6):
            return np.zeros(len(V)), 0
        extra = np.zeros(len(V))
        for k in range(3):
            np.maximum.at(extra, T[:, k], np.clip(need_t + 0.0, 0, a.poke_max))
        return extra, int((need_t > 1e-6).sum())

    off = 0.35
    log = []
    for p in range(a.passes):
        n_g = hm.vertex_normals(V, T)
        for c in np.unique(lab):
            sel = lab == c
            if np.einsum("ij,ij->i", n_g[sel], nb_near[sel]).mean() < 0:
                n_g[sel] *= -1.0

        if a.depth in ("ray", "radial"):
            dirv = radial_dir(V, n_g) if a.depth == "radial" else n_g
            d, hit_tri, ok = ray_depth(V, dirv)
            need_core = np.where(ok, np.clip(clearance - d, 0.0, a.cap), 0.0)
            float_excess = np.where(ok, np.clip(d - clearance, 0.0, 0.04), 0.0) * conform
            need_pen = np.zeros_like(need_core)
            need_cov = need_core
            nviol = int((need_core > 1e-5).sum())
        else:
            sd, cp, nrm, ti = sq.signed_parity(V)
            need_pen = np.clip(clearance - sd, 0.0, a.cap)
            hit, htri = sq.ray_hits(V, n_g, maxd=0.012)
            need_cov = np.clip(clearance - hit, 0.0, a.cap)
            float_excess = np.clip(sd - clearance, 0.0, 0.04) * conform
            nviol = int((np.maximum(need_pen, need_cov) > 1e-5).sum())
        np.clip(float_excess, 0.0, a.cap, out=float_excess)

        extra = face_need(V, T)
        nface = int((extra > 1e-6).sum())
        if a.poke and p < a.poke:
            epoke, npoke_t = poke_need(V, T)
            if npoke_t:
                print("FIX> pass %d: skin pokes through %d triangles, lifting by up to %.1f mm"
                      % (p, npoke_t, epoke.max() * 1000))
            extra = np.maximum(extra, epoke)
            nface = max(nface, int((epoke > 1e-6).sum()))
        if a.bridge > 0:
            under = np.zeros(len(V), bool)
            if a.depth in ("ray", "radial"):
                dirv = radial_dir(V, n_g) if a.depth == "radial" else n_g
                d, _, ok = ray_depth(V, dirv)
                under = ok & (d < clearance)
            else:
                under = sd < clearance
            for _ in range(a.bridge):
                acc = np.zeros((len(V), 3))
                cnt = np.zeros(len(V))
                for k in range(2):
                    np.add.at(acc, edges[:, k], V[edges[:, 1 - k]])
                    np.add.at(cnt, edges[:, k], 1.0)
                cnt[cnt == 0] = 1.0
                avg = acc / cnt[:, None]
                V[under] = 0.5 * V[under] + 0.5 * avg[under]
            if under.any():
                print("FIX> bridged %d vertices across concave regions (%d relaxation passes)"
                      % (under.sum(), a.bridge))
        nfloat = int((float_excess > 1e-5).sum())
        log.append({"pass": p, "need_verts": nviol, "face_pushed": nface,
                    "need_p95_mm": float(np.percentile(np.maximum(np.maximum(need_pen, need_cov), extra), 95) * 1000),
                    "conform_verts": nfloat})
        print("FIX> pass %d: vertices %d (p95 %.1f mm) | from triangle interiors %d | conforming %d"
              % (p, nviol, np.percentile(np.maximum(np.maximum(need_pen, need_cov), extra), 95) * 1000,
                 nface, nfloat))
        if nviol == 0 and nface == 0 and nfloat == 0:
            break
        if a.snap and p < a.snap:
            # hard projection: the only operator that provably leaves nothing inside, and
            # the one to use for small isolated violations (a strap dipping into the
            # waist's hollow) where a smoothed displacement field would be diluted away.
            under = np.maximum(np.maximum(need_pen, need_cov), extra) > 1e-6
            if a.depth in ("ray", "radial"):
                dirv = radial_dir(V, n_g) if a.depth == "radial" else n_g
                d, _, ok = ray_depth(V, dirv)
                lift = np.where(ok, np.clip(clearance - d, 0.0, 0.15), 0.0)
                V = V + lift[:, None] * dirv
            else:
                V[under] = cp[under] + nrm[under] * clearance[under, None]
            print("FIX> snap pass %d: projected %d vertices onto the body + clearance"
                  % (p, int(under.sum())))
            continue
        if a.depth in ("ray", "radial"):
            dirv = radial_dir(V, n_g) if a.depth == "radial" else n_g
            dvec_raw = (need_cov + extra - float_excess)[:, None] * dirv
        else:
            dvec_raw = need_pen[:, None] * nrm + (need_cov + extra)[:, None] * n_g \
                - float_excess[:, None] * nrm
        # smooth the displacement *vector*, not the scalar: the body normal is
        # discontinuous along medial axes (armpit, crotch, between the buttocks) and
        # two adjacent vertices there would otherwise be pushed apart.
        dvec = smooth_field(dvec_raw, edges, len(V), a.smooth_iters)
        # ...but smoothing also dilutes a small isolated violation into nothing (measured:
        # a 14-vertex strap cluster 16 mm under the skin moved 1 mm per pass and never
        # came out).  Keep a floor on the raw displacement of the violating vertices.
        raw_mag = np.linalg.norm(dvec_raw, axis=1)
        sm_mag = np.linalg.norm(dvec, axis=1)
        weak = (raw_mag > a.cap * 0.02) & (sm_mag < raw_mag * a.floor)
        if np.any(weak):
            dvec[weak] = dvec_raw[weak] * a.floor
        mag = np.linalg.norm(dvec, axis=1)
        over = mag > a.cap
        if np.any(over):
            dvec[over] *= (a.cap / mag[over])[:, None]
        V = V + dvec

    sd, cp, nrm, ti = sq.signed_parity(V)
    # ---- shape cost
    l0 = np.linalg.norm(V_place[edges[:, 0]] - V_place[edges[:, 1]], axis=1)
    l1 = np.linalg.norm(V[edges[:, 0]] - V[edges[:, 1]], axis=1)
    ok = l0 > 1e-3
    strain = np.abs(np.log(np.maximum(l1[ok], 1e-9) / l0[ok]))
    ratio = l1[ok] / l0[ok]
    disp = np.linalg.norm(V - V_place, axis=1)
    print("FIX> residual: penetrating %d (%.2f%%), max %.1f mm, p95 depth %.2f mm"
          % ((sd < -0.001).sum(), (sd < -0.001).mean() * 100, -sd.min() * 1000,
             np.percentile(np.clip(-sd, 0, None), 95) * 1000))
    print("FIX> displacement: mean %.1f p95 %.1f max %.1f mm"
          % (disp.mean() * 1000, np.percentile(disp, 95) * 1000, disp.max() * 1000))
    print("FIX> strain (edges > 1 mm): p50 %.3f p90 %.3f p99 %.3f max %.3f | edge ratio max %.2f"
          % (np.percentile(strain, 50), np.percentile(strain, 90), np.percentile(strain, 99),
             strain.max(), ratio.max()))

    per_mat = {}
    for mi, name in enumerate(mats):
        vids = np.unique(T[tri_mat == mi])
        per_mat[name] = {
            "verts": int(len(vids)),
            "pen_verts": int((sd[vids] < -0.001).sum()),
            "pen_max_mm": float(-sd[vids].min() * 1000),
            "sd_median_mm": float(np.median(sd[vids]) * 1000),
            "disp_mean_mm": float(disp[vids].mean() * 1000),
            "disp_max_mm": float(disp[vids].max() * 1000),
        }
        print("     %-6s verts=%5d pen=%4d pen_max=%6.1fmm sd_med=%7.1fmm disp_mean=%5.1fmm"
              % (name, len(vids), per_mat[name]["pen_verts"], per_mat[name]["pen_max_mm"],
                 per_mat[name]["sd_median_mm"], per_mat[name]["disp_mean_mm"]))

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    np.savez_compressed(a.out, positions=V, uv0=uv0, triangles=T, tri_mat=tri_mat,
                        vert_comp=vert_comp, mats=np.array(mats, dtype=object))
    if a.report:
        json.dump({"align": al, "passes": log, "per_material": per_mat,
                   "residual": {"pen_verts": int((sd < -0.001).sum()),
                                "pen_max_mm": float(-sd.min() * 1000),
                                "pen_p95_mm": float(np.percentile(np.clip(-sd, 0, None), 95) * 1000)},
                   "shape_cost": {"strain_p99": float(np.percentile(strain, 99)),
                                  "strain_max": float(strain.max()),
                                  "edge_ratio_max": float(ratio.max()),
                                  "disp_p95_mm": float(np.percentile(disp, 95) * 1000)}},
                  open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("FIX> wrote", a.out)


if __name__ == "__main__":
    main()
