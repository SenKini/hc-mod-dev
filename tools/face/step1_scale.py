# -*- coding: utf-8 -*-
"""Face step 1: scale the whole head to the default head's size.

One similarity transform (uniform k about the head's bounding-box centre) with
a weld-preserving band at the neck hole: the 24 rim vertices that the body
collar welds to stay fixed (w = 0), and w rises with the Euclidean distance to
that rim, reaching 1 after --band metres, so the crown, ears, jaw and back of
the head scale rigidly and only the throat / under-chin band deforms.

The head mesh is a patchwork of ~60 islands (the neck rim is not even connected
to the face shell), so the field must be a pure function of position: that way
coincident-but-unwelded vertices (UV seams, hat rim on the source face rim) get
bit-identical w and no crack can open.

Blendshape frame deltas are scaled by the same per-vertex factor so every
expression keeps its shape.

Writes a new bundle; positions and shape deltas are the only things that
change (normals / UV / weights / indices / AABBs are copied through).
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshio import FaceMesh                                   # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEF_IN = os.path.join(ROOT, "dist/Sparkle_Head/abdata/chara/MOD/hanabi"
                            "/hanabi_head01.unity3d")
STOCK = r"D:/game_copy/HC/abdata/chara/oo_base.unity3d"
NECK_BONE = 13          # cf_s_Faceneck

# landmarks reported by the dry run (mm, head-local) -> label
PROBES = [("chin", (0, -36, 40)), ("mouth", (0, 24, 96)),
          ("nose_tip", (0, 34, 129)), ("eye", (52, 65, 85)),
          ("brow", (0, 100, 95)), ("crown", (0, 214, 20)),
          ("ear", (100, 75, 5))]


def smoothstep(t):
    return t * t * (3.0 - 2.0 * t)


def ring_order(p):
    """Order the rim vertices around their centroid so it forms a loop."""
    c = p.mean(0)
    u = p[:, 0] - c[0]
    v = p[:, 2] - c[2]
    return np.argsort(np.arctan2(v, u))


def dist_to_loop(p, loop):
    """Exact point -> closed-polyline distance."""
    a = loop
    b = np.roll(loop, -1, axis=0)
    out = np.full(len(p), np.inf)
    for k in range(len(p)):
        ab = b - a
        ap = p[k] - a
        t = np.clip((ap * ab).sum(1) / np.maximum((ab * ab).sum(1), 1e-12),
                    0, 1)
        q = a + ab * t[:, None]
        out[k] = np.sqrt(((p[k] - q) ** 2).sum(1)).min()
    return out


def stock_bbox():
    try:
        m = FaceMesh(STOCK)
    except SystemExit:
        return None
    k = int(np.argmax([n for _, n in m.sub_ranges]))
    a, n = m.sub_ranges[k]
    v = m.pos[np.unique(m.index[a:a + n])]
    return v.min(0) * 1000, v.max(0) * 1000


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", default=DEF_IN)
    ap.add_argument("--out", default=os.path.join(
        ROOT, "out/scratch/face/step1_scale.unity3d"))
    ap.add_argument("--k", type=float, default=0.97)
    ap.add_argument("--band", type=float, default=0.025)
    ap.add_argument("--pivot", default="auto")
    ap.add_argument("--report", default=os.path.join(
        ROOT, "out/scratch/face/step1_scale.json"))
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    m = FaceMesh(a.src)
    p0 = m.pos.copy()
    dom = m.dominant_bone()
    ring = np.nonzero((dom == NECK_BONE) & (m.w.max(1) > 0.999))[0]
    if len(ring) != 24:
        raise SystemExit("expected 24 neck rim verts, found %d" % len(ring))
    loop = p0[ring][ring_order(p0[ring])]
    print("MESH> %d v / %d tri / %d sub / %d shapes"
          % (m.nv, len(m.index), len(m.sub_ranges), len(m.deltas)))
    print("NECK> %d rim verts (bone %d, w=1.0) | rim bbox y %6.1f..%6.1f mm"
          % (len(ring), NECK_BONE, loop[:, 1].min() * 1000,
             loop[:, 1].max() * 1000))

    # ---- position-only field: pin the rim, blend outward
    d = dist_to_loop(p0, loop)
    w = smoothstep(np.clip(d / a.band, 0.0, 1.0))
    w[ring] = 0.0
    fac = 1.0 + w * (a.k - 1.0)

    # ---- coincident verts must get the same factor (no crack possible)
    key = np.round(p0 / 1e-6).astype(np.int64)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    spread = 0.0
    for c in np.nonzero(np.bincount(inv) > 1)[0]:
        v = np.nonzero(inv == c)[0]
        spread = max(spread, float(w[v].max() - w[v].min()))
    print("CLUSTER> %d coincident clusters | max w spread inside a cluster %.2e"
          % (int((np.bincount(inv) > 1).sum()), spread))
    assert spread == 0.0, "coincident vertices would split"

    pivot = (p0.min(0) + p0.max(0)) / 2.0 if a.pivot == "auto" \
        else np.array([float(x) for x in a.pivot.split(",")]) / 1000.0
    p1 = pivot + fac[:, None] * (p0 - pivot)
    disp = np.linalg.norm(p1 - p0, axis=1)

    # ---- strain per triangle edge (zero-length edges are degenerate)
    e = m.edges()
    ln = np.linalg.norm(p0[e[:, 0]] - p0[e[:, 1]], axis=1)
    ok = ln > 1e-9
    st = np.linalg.norm((p1[e[ok, 0]] - p1[e[ok, 1]])
                        - (p0[e[ok, 0]] - p0[e[ok, 1]]), axis=1) / ln[ok]
    vis = np.zeros(len(e), bool)
    vis[ok] = st > 0.10

    b0mn, b0mx = p0.min(0) * 1000, p0.max(0) * 1000
    b1mn, b1mx = p1.min(0) * 1000, p1.max(0) * 1000
    sz0, sz1 = b0mx - b0mn, b1mx - b1mn
    print("PIVOT> (%.2f, %.2f, %.2f) mm" % tuple(pivot * 1000))
    print("BAND>  pinned %d | blended %d | rigid %d | band %.1f mm"
          % (int((w == 0).sum()), int(((w > 0) & (w < 1)).sum()),
             int((w == 1).sum()), a.band * 1000))
    print("DISP>  max %.2f mm | mean %.3f mm | rim max %.6f mm"
          % (disp.max() * 1000, disp.mean() * 1000, disp[ring].max() * 1000))
    print("SIZE>  before %.2f x %.2f x %.2f  after %.2f x %.2f x %.2f mm"
          % (sz0[0], sz0[1], sz0[2], sz1[0], sz1[1], sz1[2]))
    print("STRAIN> max %.4f | p99 %.4f | edges >10%%: %d"
          % (st.max(), np.percentile(st, 99), int(vis.sum())))
    sb = stock_bbox()
    if sb:
        smn, smx = sb
        ssz = smx - smn
        print("STOCK> %.2f x %.2f x %.2f mm  (ours/stock W %.3f H %.3f D %.3f)"
              % (ssz[0], ssz[1], ssz[2], sz1[0] / ssz[0], sz1[1] / ssz[1],
                 sz1[2] / ssz[2]))
    print("PROBE> " + " | ".join(
        "%s d=%4.1f w=%.2f dy=%+.2f" % (
            n, d[i] * 1000, w[i], (p1[i, 1] - p0[i, 1]) * 1000)
        for n, i in ((n, int(np.argmin(((p0 - np.array(q) / 1000.0)
                                        ** 2).sum(1))))
                     for n, q in PROBES)))

    # ---- per-submesh displacement / centre
    for k, (aa, nn) in enumerate(m.sub_ranges):
        if nn == 0:
            continue
        v = np.unique(m.index[aa:aa + nn])
        print("SUB%02d> %5d v %5d tri  disp mean %.2f max %.2f mm  "
              "centre (%7.2f %7.2f %7.2f) -> (%7.2f %7.2f %7.2f) mm"
              % (k, len(v), nn, disp[v].mean() * 1000, disp[v].max() * 1000,
                 *(p0[v].mean(0) * 1000), *(p1[v].mean(0) * 1000)))

    rep = dict(k=a.k, band=a.band, pivot=(pivot * 1000).tolist(),
               ring=int(len(ring)), w_spread=spread,
               verts_pinned=int((w == 0).sum()),
               verts_band=int(((w > 0) & (w < 1)).sum()),
               disp_max_mm=disp.max() * 1000, disp_mean_mm=disp.mean() * 1000,
               strain_max=float(st.max()), strain_p99=float(np.percentile(st, 99)),
               size_before_mm=sz0.tolist(), size_after_mm=sz1.tolist(),
               stock_size_mm=(sb[1] - sb[0]).tolist() if sb else None,
               src=a.src, out=a.out)
    os.makedirs(os.path.dirname(a.report), exist_ok=True)
    with open(a.report, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)

    if a.dry:
        print("DRY> nothing written")
        return
    m.set_positions(p1)
    nsh = m.scale_shapes(fac)
    m.save(a.out)
    print("SAVED> %s (%d B) ; %d shape delta verts rescaled"
          % (a.out, os.path.getsize(a.out), nsh))


if __name__ == "__main__":
    main()