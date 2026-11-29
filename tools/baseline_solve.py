# -*- coding: utf-8 -*-
"""Closed-form baseline solve: similarity (uniform s + R + t) from paired landmarks.

Why: the baseline must be *deterministic* and *explainable*. Searching s/t on a
fit objective is ill-posed (the objective rewards shrinking the garment), while a
paired-landmark solve has one global optimum and reports its own residual.

Model:  dst ~= s * A @ src + t
  A      orthogonal 3x3 (det +1 = rotation, det -1 = axis/side convention mirror)
  s      uniform scale, > 0
  t      translation

Inputs are two JSON files of named points in *their own* coordinate spaces:
  {"上半身": [x,y,z], ...}  and  {"cf_j_spine01": [x,y,z], ...}
Pairs are given as [[src_name, dst_name], ...] or use --preset mmd2hc with --map.
The axis convention (which source axis is up / forward, and whether the source
uses the opposite left/right handedness) is a *prior* to be decided, not searched
against shape: --axis-search enumerates all 24 signed axis permutations and picks
the one with the smallest residual, then prints the winner so it can be frozen.

Usage:
  python tools/baseline_solve.py --src src_joints.json --dst hc_joints.json \
      --pairs pairs.json --axis-search --out baseline.json [--top 5]
  python tools/baseline_solve.py --measure m.json     # scale from distance ratios
"""
import argparse
import itertools
import json
import sys

import numpy as np


def read_json(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "gbk"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    raise SystemExit("cannot decode %s as utf-8/gbk json" % path)


def load(path):
    d = read_json(path)
    return {k: np.asarray(v, float) for k, v in d.items()}


def pairs_from(pairs, src, dst):
    out = []
    for a, b in pairs:
        if a in src and b in dst:
            out.append((a, b, src[a], dst[b]))
    missing = [(a, b) for a, b in pairs if a not in src or b not in dst]
    return out, missing


def solve(X, Y, allow_reflect=True):
    """min sum ||s A x + t - y||^2. Returns s, A, t, detA."""
    mx, my = X.mean(0), Y.mean(0)
    Xc, Yc = X - mx, Y - my
    H = Xc.T @ Yc / len(X)
    U, D, Vt = np.linalg.svd(H)
    S = np.eye(3)
    if not allow_reflect and np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[2, 2] = -1
    A = Vt.T @ S @ U.T
    var_x = (Xc ** 2).sum() / len(X)
    s = float(np.trace(np.diag(D) @ S) / var_x)
    t = my - s * A @ mx
    return s, A, t, float(np.linalg.det(A))


def residuals(pairs_x, pairs_y, s, A, t):
    pred = (s * pairs_x @ A.T) + t
    return np.linalg.norm(pred - pairs_y, axis=1)


def axis_perms():
    """The 24 signed axis permutations (orthogonal, det +-1) of R^3."""
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            M = np.zeros((3, 3))
            for i, (p, sg) in enumerate(zip(perm, signs)):
                M[i, p] = sg
            yield M


def report(rows, s, A, t, detA):
    X, Y, names = rows
    res = residuals(X, Y, s, A, t)
    rms = float(np.sqrt((res ** 2).mean()))
    print("  s = %.6f   det(A) = %+.0f   t = (%.5f, %.5f, %.5f)" % (s, detA, *t))
    print("  A = " + np.array2string(np.round(A, 4), prefix="      "))
    print("  residual: rms %.1f mm, max %.1f mm (%s)" % (
        1000 * rms, 1000 * res.max(), ", ".join(
            "%s=%.1f" % (n[0], 1000 * r) for n, r in zip(names, res))))
    return res, rms


def solve_fixed(X, Y, A):
    """s, t closed form with the orthogonal part A fixed (the axis/side prior)."""
    mx, my = X.mean(0), Y.mean(0)
    Xc, Yc = X - mx, Y - my
    AX = Xc @ A.T
    s = float((AX * Yc).sum() / (Xc ** 2).sum())
    t = my - s * A @ mx
    return s, t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src")
    ap.add_argument("--dst")
    ap.add_argument("--pairs")
    ap.add_argument("--axis-search", action="store_true")
    ap.add_argument("--prior", help="fixed 3x3 orthogonal prior as JSON, e.g. \"[[1,0,0],[0,0,-1],[0,1,0]]\"")
    ap.add_argument("--no-reflect", action="store_true")
    ap.add_argument("--loo", action="store_true", help="leave-one-out scale stability")
    ap.add_argument("--measure", help='JSON {"pairs":[[src_dist,dst_dist],...]}')
    ap.add_argument("--out")
    a = ap.parse_args()

    if a.measure:
        d = read_json(a.measure)
        r = np.array(d["pairs"], float)
        ratios = r[:, 1] / r[:, 0]
        print("scale per measurement: " + " ".join("%.5f" % v for v in ratios))
        print("median %.5f  mean %.5f  spread %.2f%%  n=%d"
              % (np.median(ratios), ratios.mean(),
                 100 * (ratios.max() - ratios.min()) / np.median(ratios), len(ratios)))
        if a.out:
            json.dump({"s_median": float(np.median(ratios)),
                       "ratios": ratios.tolist()},
                      open(a.out, "w", encoding="utf-8"), indent=1)
        return

    src, dst = load(a.src), load(a.dst)
    plist = read_json(a.pairs)
    rows, missing = pairs_from(plist, src, dst)
    if missing:
        print("WARN missing names: %s" % missing, file=sys.stderr)
    if len(rows) < 3:
        sys.exit("need >= 3 usable pairs, got %d" % len(rows))
    X = np.array([r[2] for r in rows])
    Y = np.array([r[3] for r in rows])
    names = [r[:2] for r in rows]

    # --- the axis / side convention is a PRIOR: pick it by fitting s,t only ---
    M = np.eye(3)
    if a.prior:
        M = np.array(json.loads(a.prior), float)
        if not np.allclose(M @ M.T, np.eye(3), atol=1e-6):
            sys.exit("--prior must be orthogonal, got %s" % a.prior)
    if a.axis_search:
        cand = []
        for Mi in axis_perms():
            si, ti = solve_fixed(X, Y, Mi)
            if si <= 0:
                continue
            ri = residuals(X, Y, si, Mi, ti)
            cand.append((float(np.sqrt((ri ** 2).mean())), Mi, si, ti))
        cand.sort(key=lambda c: c[0])
        print("axis prior search (s,t solved, orientation NOT fitted):")
        for rms_i, Mi, si, ti in cand[:5]:
            print("  M=%-28s s=%.6f rms=%6.1f mm" % (Mi.astype(int).tolist(), si, 1000 * rms_i))
        M = cand[0][1]
        print("  -> chosen M = %s\n" % M.astype(int).tolist())

    s, t = solve_fixed(X, Y, M)
    res = residuals(X, Y, s, M, t)
    rms = float(np.sqrt((res ** 2).mean()))
    print("BASELINE (similarity, orientation taken from the prior)")
    print("  s = %.6f   t = (%.5f, %.5f, %.5f)" % (s, *t))
    print("  A = " + np.array2string(M.astype(int), prefix="      "))
    print("  residual: rms %.1f mm, max %.1f mm" % (1000 * rms, 1000 * res.max()))
    print("  per pair: " + "  ".join("%s=%.1f" % (n[0], 1000 * r) for n, r in zip(names, res)))

    # --- diagnostic: how far is the free (unconstrained) fit from the prior? ---
    sf, Af, tf, detA = solve(X, Y, not a.no_reflect)
    cosang = (np.trace(Af.T @ M) - 1) / 2
    ang = np.degrees(np.arccos(np.clip(cosang, -1, 1)))
    print("  free fit: s=%.6f det=%+.0f  residual rotation vs prior %.2f deg  rms %.1f mm"
          % (sf, detA, ang, 1000 * float(np.sqrt((residuals(X, Y, sf, Af, tf) ** 2).mean()))))
    if ang > 5:
        print("  WARN: free fit needs %.1f deg -> the prior (axes/side) is probably wrong" % ang)

    if a.loo:
        print("\nleave-one-out scale (a stable s means one global calibration is enough):")
        vals = []
        for i in range(len(rows)):
            m = np.ones(len(rows), bool)
            m[i] = False
            si, _ = solve_fixed(X[m], Y[m], M)
            vals.append(si)
            print("  drop %-10s s=%.6f" % (rows[i][0], si))
        v = np.array(vals)
        print("  spread %.2f%% (max %.6f / min %.6f)" % (
            100 * (v.max() - v.min()) / s, v.max(), v.min()))

    if a.out:
        M4 = np.eye(4)
        M4[:3, :3] = s * M
        M4[:3, 3] = t
        json.dump({"s": s, "A": M.astype(int).tolist(), "t": t.tolist(),
                   "matrix4": M4.tolist(),
                   "pairs": [list(n) for n in names],
                   "residual_mm": (1000 * res).tolist(),
                   "rms_mm": 1000 * rms,
                   "free_fit": {"s": sf, "det": detA, "rot_deg_vs_prior": float(ang)},
                   "note": "dst ~= s*A@src + t, A is the frozen axis/side prior"},
                  open(a.out, "w", encoding="utf-8"), indent=1)
        print("wrote", a.out)


if __name__ == "__main__":
    main()
