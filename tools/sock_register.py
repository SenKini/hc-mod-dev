# -*- coding: utf-8 -*-
"""Register a source (Blender, Z-up) body/sleeve mesh to the HC body mesh with a
similarity transform s*A+t, A chosen from the 24 signed axis permutations.

Why: a sock/glove/sleeve wraps a limb, so dense surface matching (ICP) is far more
reliable than eyeballing scale.  The source model carries its own skin mesh; aligning the
skin gives the garment the same transform (one s/A per source model, t per piece).

usage:
  python tools/sock_register.py --src work/socks/body_src.json --body work/verify/body.npz \
      --out work/socks/reg.json [--legs-only 0.95] [--iters 60] [--all-axes]

  --legs-only Y   keep only source verts with source z < Y (legs), for limb-focused fits
  --axes A,B      restrict the axis candidates, e.g. "x,z,-y" / "-x,z,-y"
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hcmesh as hm  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402


def signed_permutations():
    """The 24 matrices that map (x,y,z) -> signed permutation of the axes."""
    out = []
    from itertools import permutations, product
    for perm in permutations(range(3)):
        for signs in product((1, -1), repeat=3):
            A = np.zeros((3, 3))
            for i, p in enumerate(perm):
                A[i, p] = signs[i]
            name = ",".join(("%s%s" % ("-" if signs[i] < 0 else "", "xyz"[perm[i]])) for i in range(3))
            out.append((name, A))
    return out


def parse_axis(spec):
    """'mx,z,my' -> the matrix that maps source xyz to game xyz (each row signed)."""
    rows = [r.strip() for r in spec.split(",")]
    if len(rows) != 3:
        raise SystemExit("axis spec needs 3 comma-separated rows")
    A = np.zeros((3, 3))
    for i, r in enumerate(rows):
        neg = r.startswith("m") or r.startswith("-")
        key = r[1:] if neg else r
        if key not in "xyz":
            raise SystemExit("bad axis row: " + r)
        A[i, "xyz".index(key)] = -1.0 if neg else 1.0
    return A


def candidate_axes(mirror_x):
    combos = []
    if mirror_x in ("yes", "auto"):
        combos.append(("mx,z,my", parse_axis("mx,z,my")))
    if mirror_x in ("no", "auto"):
        combos.append(("x,z,my", parse_axis("x,z,my")))
    return combos


def similarity(A, S, D):
    """Closed-form s,t for D ~ s*(S@A.T) + t (A fixed, no free rotation)."""
    X = S @ A.T
    sx = X - X.mean(0)
    dx = D - D.mean(0)
    num = (sx * dx).sum()
    den = (sx * sx).sum()
    s = num / den if den > 1e-12 else 0.0
    t = D.mean(0) - s * X.mean(0)
    return s, t


def icp(A, S, target_tree, D, iters=60, fix_s=None):
    """Iterate: nearest target point -> closed-form s,t (A fixed)."""
    X = S @ A.T
    # init: centroids to centroids, scale from the bounding-sphere radius ratio
    rs = np.sqrt(((X - X.mean(0)) ** 2).sum(1)).mean()
    rd = np.sqrt(((D - D.mean(0)) ** 2).sum(1)).mean()
    s = fix_s if fix_s else (rd / rs if rs > 1e-12 else 1.0)
    t = D.mean(0) - s * X.mean(0)
    prev = None
    for _ in range(iters):
        d, idx = target_tree.query(s * X + t)
        if fix_s:
            s2, t = similarity_fixed_s(A, S, D[idx], fix_s)
            s = fix_s
        else:
            s, t = similarity(A, S, D[idx])
        rms = float(np.sqrt((d ** 2).mean()))
        if prev is not None and abs(prev - rms) < 1e-7:
            break
        prev = rms
    d, idx = target_tree.query(s * X + t)
    return s, t, float(np.sqrt((d ** 2).mean())), float(np.median(d)), d, idx


def similarity_fixed_s(A, S, D, s):
    X = S @ A.T
    t = D.mean(0) - s * X.mean(0)
    return s, t


def sample_even(V, T, n):
    """Area-weighted surface sample (random barycentric, area proportional)."""
    if n >= len(V):
        return V.copy()
    rng = np.random.default_rng(12345)
    area = hm.triangle_areas(V, T)
    p = area / area.sum()
    tri = T[np.minimum(rng.choice(len(T), size=n * 2, p=p), len(T) - 1)]
    a, b = rng.random((len(tri), 2)).T
    over = (a + b) > 1
    a[over], b[over] = 1 - a[over], 1 - b[over]
    P = V[tri[:, 0]] * (1 - a - b)[:, None] + V[tri[:, 1]] * a[:, None] + V[tri[:, 2]] * b[:, None]
    return P


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="source mesh json (cloth_src_export) or npz")
    ap.add_argument("--body", required=True, help="game body npz")
    ap.add_argument("--out", required=True)
    ap.add_argument("--legs-only", type=float, default=None,
                    help="keep only source verts below this source z (Blender Z, up)")
    ap.add_argument("--src-min-z", type=float, default=None,
                    help="keep only source verts above this source z (drop the shoe-foot part)")
    ap.add_argument("--body-max-y", type=float, default=None,
                    help="use only game-body verts below this Y as the matching target (limb fits)")
    ap.add_argument("--body-side", default=None, choices=("L", "R"),
                    help="restrict the target to one leg: HC left = -x, HC right = +x")
    ap.add_argument("--iters", type=int, default=60)
    ap.add_argument("--all-axes", action="store_true")
    ap.add_argument("--mirror-x", choices=("auto", "yes", "no"), default="yes",
                    help="game_x = -src_x (yes, anatomically faithful: source left=+x, HC left=-x) "
                         "or +src_x (no, what the clothing line's stored transform does). "
                         "auto tries both and prints the RMS of each.")
    ap.add_argument("--axes", default=None,
                    help="explicit candidates, 3 comma-separated axes, semicolon-separated; "
                         "the minus sign must be spelled 'm', e.g. \"mx,z,my;x,z,my\"")
    ap.add_argument("--samples", type=int, default=2500)
    ap.add_argument("--fix-s", type=float, default=None,
                    help="freeze s (the source model's global scale, e.g. 1.309893) and solve t only")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()

    if a.src.endswith(".npz"):
        d = np.load(a.src, allow_pickle=True)
        S = d["positions"].astype(float)
        ST = d["triangles"].astype(int).reshape(-1, 3)
    else:
        d = json.load(open(a.src, encoding="utf-8"))
        S = np.array(d["verts"], dtype=float)
        ST = np.array(d["tris"], dtype=int)
    b = hm.load_npz(a.body)
    D = b["V"]
    if a.body_max_y is not None:
        D = D[D[:, 1] < a.body_max_y]
    if a.body_side == "L":
        D = D[D[:, 0] < -0.02]
    elif a.body_side == "R":
        D = D[D[:, 0] > 0.02]
    print("BODY %s verts=%d%s" % (a.body, len(D), "" if a.body_max_y is None else " (y<%.2f)" % a.body_max_y))

    keep = np.ones(len(S), bool)
    if a.legs_only is not None:
        keep &= S[:, 2] < a.legs_only
    if a.src_min_z is not None:
        keep &= S[:, 2] > a.src_min_z
    S2 = S[keep]
    tris_ok = keep[ST].all(1)
    ST2 = ST[tris_ok]
    # remap
    remap = -np.ones(len(S), int)
    remap[np.nonzero(keep)[0]] = np.arange(keep.sum())
    ST2 = remap[ST2]
    print("SRC %s verts=%d tris=%d  (kept %d/%d)" % (a.src, len(S), len(ST), len(S2), len(ST2)))

    Psamp = sample_even(S2, ST2, a.samples)
    tree = cKDTree(D)

    cands = candidate_axes(a.mirror_x)
    if a.axes:
        cands = [(spec, parse_axis(spec)) for spec in a.axes.split(";")]
    if a.all_axes:
        cands = signed_permutations()
    best = None
    rows = []
    for name, A in cands:
        s, t, rms, med, _, _ = icp(A, Psamp, tree, D, iters=a.iters, fix_s=a.fix_s)
        rows.append((rms, name, s, t, med))
        if best is None or rms < best[0]:
            best = (rms, name, s, t, med, A)
    rows.sort()
    for rms, name, s, t, med in rows:
        print("AXIS %-12s rms=%7.2f mm  median=%7.2f mm  s=%.5f  t=(%.4f, %.4f, %.4f)"
              % (name, rms * 1000, med * 1000, s, t[0], t[1], t[2]))
    rms, name, s, t, med, A = best
    out = {"src": a.src, "body": a.body, "axis": name, "A": A.tolist(), "s": s,
           "t": t.tolist(), "rms_mm": rms * 1000, "median_mm": med * 1000, "fix_s": a.fix_s,
           "legs_only": a.legs_only, "tag": a.tag}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    print("REG> %s  axis=%s s=%.6f t=(%.5f,%.5f,%.5f) rms=%.2f mm -> %s"
          % (a.tag or os.path.basename(a.src), name, s, t[0], t[1], t[2], rms * 1000, a.out))


if __name__ == "__main__":
    main()
