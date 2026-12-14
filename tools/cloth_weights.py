# -*- coding: utf-8 -*-
"""Compute skin weights for a fitted garment, per slot (each slot has its own bone list).

Body weights
------------
Nearest body triangle + barycentric interpolation of the body's own 4-slot weights.
That is what makes a tight top behave exactly like the skin under it (no sliding, no
pinching) without any hand painting.

Hanging parts
-------------
Below the waist nothing may follow the legs: a dress hem weighted to the nearest thigh
tears apart the moment the legs move.  So below `--hang-start` the weights blend into
the skirt rig (cf_j_sk_<column>_<level>, 8 columns x levels), which is what the vanilla
skirts use.  The blend is a monotone function of height, which keeps it crack free.

A slot may not contain every bone (the pants-mode slot of a top has fewer skirt levels
than the skirt-mode slot).  Missing bones are remapped to their nearest existing ancestor
so a weight can never point at a bone the slot does not have (in Unity that is a silent
"vertex collapses to origin", i.e. a spike).

usage:
  python tools/cloth_weights.py --fixed work/fit/top_fixed.npz --body work/geom/body.npz \
      --skel work/geom/body_skel.json --skirt-ref work/geom/tpl_o_cf_top_parker01a.skel.json \
      --slot a:work/geom/tpl_o_cf_top_parker01a.skel.json \
      --slot a_sk:work/geom/tpl_o_cf_top_parker01a_sk.skel.json \
      --hang 衣服:auto --hang 裙后:auto --hang 腰带:auto ... --outdir work/fit/top
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
import cloth_pose as cp
from mw.core import mesh as hm

FALLBACK = ["cf_j_waist02", "cf_j_waist01", "cf_j_hips", "cf_s_waist02", "cf_s_waist01"]


def load_skel(path):
    d = json.load(open(path, encoding="utf-8"))
    return d


def name_parent(skel_json):
    """bone name -> parent bone name, from a dumped skeleton."""
    d = json.load(open(skel_json, encoding="utf-8"))
    t = d["transforms"]
    out = {}
    for k, v in t.items():
        if not v["name"] or v["name"] == "?":
            continue
        fa = t.get(str(v["father"]))
        out.setdefault(v["name"], fa["name"] if fa and fa["name"] != "?" else None)
    return out


def skirt_rig(skel_json, anchor_pids):
    """column -> list of (level, y, bone) sorted by level, using the prefab's own bones."""
    sk = cp.Skeleton(skel_json, prefer_pids=anchor_pids)
    sk.set_anchors(anchor_pids)
    cols = {}
    for nm in sk.name_pid:
        if not nm.startswith("cf_j_sk_"):
            continue
        _, col, lvl = nm.rsplit("_", 2)
        try:
            ci, li = int(col), int(lvl)
        except ValueError:
            continue
        pid = sk.pid_for(nm)
        y = float(sk.rest_world[pid][1, 3])
        cols.setdefault(ci, []).append((li, y, nm))
    for ci in cols:
        cols[ci].sort()
    return cols


def smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixed", required=True)
    ap.add_argument("--body", required=True)
    ap.add_argument("--skel", required=True)
    ap.add_argument("--skirt-ref", required=True)
    ap.add_argument("--slot", action="append", required=True, help="name:skel_json")
    ap.add_argument("--hang", action="append", default=[], help="material:auto|factor")
    ap.add_argument("--hang-start", type=float, default=1.02)
    ap.add_argument("--hang-end", type=float, default=0.93)
    ap.add_argument("--max-infl", type=int, default=4)
    ap.add_argument("--outdir", required=True)
    a = ap.parse_args()

    f = np.load(a.fixed, allow_pickle=True)
    V = f["positions"].astype(float)
    T = f["triangles"].astype(int).reshape(-1, 3)
    tri_mat = f["tri_mat"].astype(int)
    mats = [str(m) for m in f["mats"]]
    b = hm.load_npz(a.body)
    sk = load_skel(a.skel)
    body_bones = list(sk["bones"])
    cols = skirt_rig(a.skirt_ref, sk["bone_pid"])
    skirt_names = sorted({c[2] for col in cols.values() for c in col})
    bones = body_bones + [n for n in skirt_names if n not in body_bones]
    nv = len(V)

    # ---- 1. body weights by nearest triangle + barycentric
    sq = hm.SurfaceQuery(b["V"], b["T"])
    d, cp_, ti, bary = sq.closest(V)
    BW = b["W"].astype(float)
    BI = b["I"].astype(int)
    body_w = np.zeros((nv, len(bones)))
    for k in range(3):
        vv = b["T"][ti, k]
        for slot in range(BW.shape[1]):
            np.add.at(body_w, (np.arange(nv), BI[vv, slot]), bary[:, k] * BW[vv, slot])
    body_w[body_w < 1e-5] = 0.0
    s = body_w.sum(axis=1)
    bad = s < 1e-6
    if np.any(bad):
        print("WEIGHT> %d vertices got no body weight (isolated); using cf_j_hips" % bad.sum())
        body_w[bad, bones.index("cf_j_hips")] = 1.0
        s = body_w.sum(axis=1)
    body_w /= s[:, None]

    # ---- 2. skirt rig weights
    col_ids = sorted(cols)
    col_ang = np.array([ci * 45.0 for ci in col_ids])
    theta = (np.degrees(np.arctan2(V[:, 0], V[:, 2])) + 360.0) % 360.0
    # bracketing columns with wrap-around
    idx = np.searchsorted(col_ang, theta, side="right")
    i0 = (idx - 1) % len(col_ang)
    i1 = idx % len(col_ang)
    a0 = col_ang[i0]
    a1 = col_ang[i1]
    span = (a1 - a0) % 360.0
    span[span == 0] = 360.0
    tfrac = ((theta - a0) % 360.0) / span

    skirt_w = {}
    for k, wvec, colidx in ((0, 1.0 - tfrac, i0), (1, tfrac, i1)):
        for ci in np.unique(colidx):
            vids = np.flatnonzero(colidx == ci)
            wv = wvec[vids]
            sel = wv > 1e-4
            vids, wv = vids[sel], wv[sel]
            if len(vids) == 0:
                continue
            col = cols[col_ids[ci]]
            ys = np.array([c[1] for c in col])
            names = [c[2] for c in col]
            y = V[vids, 1]
            # brackets by height: ys is descending down the chain
            hi = np.searchsorted(-ys, -y)
            hi = np.clip(hi, 0, len(col) - 1)
            lo = np.maximum(hi - 1, 0)
            for i, v in enumerate(vids):
                y_top, y_bot = ys[hi[i]], ys[lo[i]]
                blend = 0.0 if hi[i] == lo[i] or y_top == y_bot else np.clip(
                    (y_top - y[i]) / (y_top - y_bot), 0.0, 1.0)
                skirt_w.setdefault(names[hi[i]], np.zeros(nv))[v] += wv[i] * (1.0 - blend)
                skirt_w.setdefault(names[lo[i]], np.zeros(nv))[v] += wv[i] * blend
    SW = np.zeros((nv, len(bones)))
    for nm, arr in skirt_w.items():
        if nm in bones:
            SW[:, bones.index(nm)] = arr
    ssw = SW.sum(axis=1)
    has_skirt = ssw > 1e-6
    SW[has_skirt] /= ssw[has_skirt, None]

    # ---- 3. blend by height
    hang_spec = {}
    for spec in a.hang:
        mn, _, val = spec.partition(":")
        hang_spec[mn] = val
    hang = np.zeros(nv)
    for mi, name in enumerate(mats):
        vids = np.unique(T[tri_mat == mi])
        val = hang_spec.get(name, "0")
        if val == "auto":
            hang[vids] = smoothstep((a.hang_start - V[vids, 1]) / max(1e-6, a.hang_start - a.hang_end))
        else:
            hang[vids] = float(val)
    hang[~has_skirt] = 0.0

    W = (1.0 - hang)[:, None] * body_w + hang[:, None] * SW
    # keep 4 largest, normalise
    order = np.argsort(-W, axis=1)[:, : a.max_infl]
    W4 = np.zeros((nv, a.max_infl))
    I4 = np.zeros((nv, a.max_infl), dtype=int)
    rows = np.arange(nv)[:, None]
    W4[:] = W[rows, order]
    I4[:] = order
    s = W4.sum(axis=1)
    s[s < 1e-9] = 1.0
    W4 /= s[:, None]

    lab, size = hm.components(nv, T)
    print("WEIGHT> verts %d  components %d  hang: mean %.2f  (verts fully on the skirt rig: %d)"
          % (nv, len(size), hang.mean(), int((hang > 0.99).sum())))

    os.makedirs(a.outdir, exist_ok=True)
    for spec in a.slot:
        sname, _, spath = spec.partition(":")
        slot_bones = load_skel(spath)["bones"]
        par = name_parent(spath)
        fix_map = {}
        for bname in [bones[j] for j in np.unique(I4)]:
            cur, guard = bname, 0
            while cur not in slot_bones and cur is not None and guard < 40:
                cur = par.get(cur)
                guard += 1
            fix_map[bname] = cur
        missing = {k: v for k, v in fix_map.items() if v is None}
        if missing:
            print("WEIGHT> %s: no ancestor for %s, falling back to cf_j_waist02" % (sname, list(missing)))
            for k in missing:
                fix_map[k] = "cf_j_waist02"
        changed = {k: v for k, v in fix_map.items() if k != v}
        if changed:
            print("WEIGHT> %s: remapped %d bones, e.g. %s" % (sname, len(changed), list(changed.items())[:4]))
        weights4 = []
        for i in range(nv):
            ws = []
            for k in range(a.max_infl):
                if W4[i, k] < 1e-4:
                    ws.append([0.0, "cf_j_hips"])
                else:
                    ws.append([float(W4[i, k]), fix_map[bones[I4[i, k]]]])
            weights4.append(ws)
        out = {
            "name": os.path.basename(a.fixed).rsplit(".", 1)[0] + "_" + sname,
            "source": os.path.abspath(a.fixed),
            "bones": slot_bones,
            "positions": V.tolist(),
            "uv0": f["uv0"].tolist(),
            "triangles": T.tolist(),
            "tri_mat": tri_mat.tolist(),
            "mats": mats,
            "weights4": weights4,
            "vert_comp": f["vert_comp"].tolist() if "vert_comp" in f else [],
        }
        path = os.path.join(a.outdir, "fit_%s.json" % sname)
        json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        used = sorted({nm for ws in weights4 for _, nm in ws})
        print("WEIGHT> %-6s bones used %d  -> %s (%.1f MB)"
              % (sname, len(used), path, os.path.getsize(path) / 1e6))
        print("        vertical bone usage: %s" % used[:12])


if __name__ == "__main__":
    main()
