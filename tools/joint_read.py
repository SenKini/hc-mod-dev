#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Where are the joints?  Three independent readouts, cross-checked.

  1. rest head     -- composed from the skeleton graph (world space)
  2. weight region -- per-bone weighted centroid of the mesh skin weights
                      (always in the mesh's own space: use it to validate 1)
  3. blend zone    -- centroid of vertices weighted to BOTH a parent and its child,
                      i.e. the actual joint surface

Usage
  python tools/joint_read.py --skel work/verify/body_skel.json --npz work/verify/body.npz
  python tools/joint_read.py --skel ... --npz ... --pair cf_s_leg01_L:cf_s_leg02_L
  python tools/joint_read.py --skel ... --npz ... --only "thigh,leg,waist,spine,arm,hand,neck,foot"

Notes
  * `--skel` needs {"bones": [names...], "transforms": {pid: {name,father,pos,rot,scl}}};
    the SMR bone order in `bones` must be the order used by `bone_indices` in the npz.
  * A bone's weight centroid sits ~half a bone length along the bone, and the torso's
    sits above the head, so a large |head - centroid| is normal; what matters is the
    SIGN of the offset and that it matches the chain direction.
"""
import argparse
import json
import sys

import numpy as np


def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return np.array([aw * bx + ax * bw + ay * bz - az * by,
                     aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw,
                     aw * bw - ax * bx - ay * by - az * bz])


def qrot(q, v):
    u = np.array(q[:3])
    return v + 2.0 * np.cross(u, np.cross(u, v) + q[3] * v)


def read_json(path):
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with open(path, encoding=enc) as f:
                return json.load(f)
        except UnicodeDecodeError:
            continue
    raise SystemExit("cannot decode %s" % path)


def rest_heads(skel, root_hint=None):
    tr = {int(k): v for k, v in skel["transforms"].items()}
    cache, rootname = {}, {}

    def solve(pid, depth=0):
        if pid in cache:
            return cache[pid]
        t = tr[pid]
        pos = np.array(t["pos"], float)
        rot = np.array(t.get("rot", [0, 0, 0, 1]), float)
        n = np.linalg.norm(rot)
        rot = rot / n if n > 1e-9 else np.array([0.0, 0, 0, 1])
        if t["father"] is None or t["father"] not in tr or depth > 128:
            res, rootname[pid] = (pos, rot), t["name"]
        else:
            pp, pr = solve(t["father"], depth + 1)
            res, rootname[pid] = (pp + qrot(pr, pos), qmul(pr, rot)), rootname[t["father"]]
        cache[pid] = res
        return res

    out = {}
    for pid, t in tr.items():
        p, _ = solve(pid)
        if root_hint is None or root_hint in rootname[pid]:
            out.setdefault(t["name"], p)
    return out


def weight_regions(npz_path, n_bones):
    b = np.load(npz_path)
    V, W, I = b["positions"], b["weights"], b["bone_indices"]
    tot = np.zeros(n_bones)
    cen = np.zeros((n_bones, 3))
    for k in range(W.shape[1]):
        idx, w = I[:, k], W[:, k]
        for bi in range(n_bones):
            m = idx == bi
            if not m.any():
                continue
            ww = w[m]
            tot[bi] += ww.sum()
            cen[bi] += (V[m] * ww[:, None]).sum(0)
    cen /= np.maximum(tot, 1e-12)[:, None]
    return V, W, I, tot, cen


def blend_zone(V, W, I, ia, ib, thr):
    pts, wts = [], []
    for v in range(V.shape[0]):
        wa = wb = 0.0
        for k in range(W.shape[1]):
            if I[v, k] == ia:
                wa += W[v, k]
            elif I[v, k] == ib:
                wb += W[v, k]
        if wa >= thr and wb >= thr:
            pts.append(V[v])
            wts.append(min(wa, wb))
    if not pts:
        return None, 0
    P, Q = np.array(pts), np.array(wts)
    return (P * Q[:, None]).sum(0) / Q.sum(), len(pts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skel", required=True)
    ap.add_argument("--npz", required=True)
    ap.add_argument("--root-hint", default=None)
    ap.add_argument("--pair", action="append", default=[], help="parent:child blend-zone probe")
    ap.add_argument("--only", default="", help="comma separated name substrings to print")
    ap.add_argument("--thr", type=float, default=0.15)
    a = ap.parse_args()

    skel = read_json(a.skel)
    names = skel["bones"]
    heads = rest_heads(skel, a.root_hint)
    V, W, I, tot, cen = weight_regions(a.npz, len(names))

    if not heads:
        sys.exit("no rest head found (try --root-hint)")
    missing = [n for n in names if n not in heads]
    if missing:
        print("WARN: %d of %d SMR bones have no rest head (hierarchy mismatch): %s"
              % (len(missing), len(names), ", ".join(missing[:6])), file=sys.stderr)

    sel = [s for s in a.only.split(",") if s]
    print("%-22s %-24s %-24s %8s %8s" % ("bone", "rest head", "weight centroid", "d(mm)", "w"))
    for i, nm in enumerate(names):
        if sel and not any(s in nm for s in sel):
            continue
        if tot[i] <= 0 and nm not in heads:
            continue
        h = heads.get(nm)
        c = cen[i] if tot[i] > 0 else None
        d = np.linalg.norm(h - c) * 1000 if (h is not None and c is not None) else float("nan")
        print("%-22s %-24s %-24s %8.1f %8.0f" % (
            nm, np.round(h, 3) if h is not None else "-",
            np.round(c, 3) if c is not None else "-", d, tot[i]))

    for spec in a.pair:
        if ":" not in spec:
            sys.exit("--pair needs parent:child, got %s" % spec)
        pa, ch = spec.split(":")
        if pa not in names or ch not in names:
            print("PAIR %s: not in SMR bone list" % spec)
            continue
        p, n = blend_zone(V, W, I, names.index(pa), names.index(ch), a.thr)
        h = heads.get(ch)
        print("PAIR %-34s n=%4d blend=%s  child head=%s" % (
            spec, n, np.round(p, 3) if p is not None else "none",
            np.round(h, 3) if h is not None else "-"))


if __name__ == "__main__":
    main()
