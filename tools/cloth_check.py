# -*- coding: utf-8 -*-
"""Detect the five clothing-on-body failures (sink / float / poke-through / distortion /
split) numerically and report them with the thresholds used by the research notes.

Everything is measured offline on the real HC body mesh and its real skeleton, so a pose
can be tested without launching the game.

Sign conventions
  * sink        : garment vertex inside the body (ray-parity sign, negative distance)
  * float       : distance to the body minus the material's expected clearance
  * poke-through: body surface crossing the garment - reverse sign test + per-view
                  z-buffer comparison (what the player actually sees)
  * distortion  : |ln(edge length ratio)| against the rest pose, per triangle area ratio
  * split       : components that touch in rest and separate when posed, plus the weight
                  difference across those seams (the animation-time tear predictor)

usage:
  python tools/cloth_check.py --fit work/fit/top/fit_a.json --body work/geom/body.npz \
      --skel work/geom/body_skel.json --renderdir work/render/check --out work/report/check_top.json \
      --clearance 衣服:0.002 --clearance 裙后:0.0 --poses tpose
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, __file__.rsplit("\\", 1)[0])
import cloth_pose as cp
from mw.core import mesh as hm

# thresholds from docs/common/03-拟合与整形算子.md (inference values, calibrated here against the pipeline)
TH_PEN_RATIO = 0.02      # >2% of vertices inside the body
TH_PEN_P95 = 0.001       # p95 penetration depth 1 mm
TH_PEN_AREA = 4e-4       # single patch 4 cm^2
TH_FLOAT = 0.005         # 5 mm beyond the expected clearance
TH_STRAIN_P99 = 0.18     # 18% on the 99th percentile of |ln edge ratio|
TH_SPLIT_GAP = 0.001     # paired vertices 1 mm apart
TH_SPLIT_W = 0.3         # L1 weight difference across a seam
VIEWS = [("front", 0, 6), ("back", 180, 6), ("left", 90, 6), ("right", 270, 6), ("three", 35, 12)]


def front_faces(V, T, view, eye):
    """Triangles whose normal points at the camera."""
    n = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    c = V[T].mean(axis=1)
    return (n * (eye - c)).sum(axis=1) > 0


def patch_areas(V, T, mask_vert):
    """Area of the triangles fully inside mask_vert, plus the largest connected patch."""
    tri_ok = mask_vert[T].all(axis=1)
    if not tri_ok.any():
        return 0.0, 0.0, 0
    areas = hm.triangle_areas(V, T)[tri_ok]
    sub = T[tri_ok]
    lab, _ = hm.components(len(V), sub)
    comp = lab[sub[:, 0]]
    total = float(areas.sum())
    largest = 0.0
    for c in np.unique(comp):
        largest = max(largest, float(areas[comp == c].sum()))
    return total, largest, int(tri_ok.sum())


def seam_pairs(V, T, maxd=0.0005):
    """Vertices that are duplicates (UV seams / material splits) and must not drift apart.

    Only *coincident* vertices are candidates: two pieces that merely overlap in rest (a
    skirt's petals) are allowed to separate when posed, a duplicated seam vertex is not.
    """
    from scipy.spatial import cKDTree
    tree = cKDTree(V)
    pairs = tree.query_pairs(maxd, output_type="ndarray")
    if len(pairs) == 0:
        return np.zeros((0, 2), dtype=np.int64)
    d = np.linalg.norm(V[pairs[:, 0]] - V[pairs[:, 1]], axis=1)
    return pairs[d <= maxd]


def poke_through(Vp, T, bVp, bT):
    """四视角像素级 poke：只取前向面，body 赢在 cloth 前 0.5–12 mm 的像素计为露皮。

    抽自 main()，逐行等价；orig_fidelity.py 的 M10 直接 import 本函数，不重写。
    """
    poke_px = 0
    shaded_px = 0
    poke_gaps = []
    for yaw, pitch in ((0, 6), (180, 6), (90, 6), (270, 6)):
        view, eye = hm.orbit_view(yaw, pitch, np.array([0, 1.0, 0]), 2.6)
        W, H = 260, 400
        # front faces only: a back-facing cloth pixel is the article's own far side or
        # inner shell seen past the body, which is normal occlusion, not a poke-through.
        bimg = hm.rasterize(bVp, bT[front_faces(bVp, bT, view, eye)], view, eye, 30.0, W, H, depth_only=True)
        cimg = hm.rasterize(Vp, T[front_faces(Vp, T, view, eye)], view, eye, 30.0, W, H, depth_only=True)
        both = cimg["mask"] & bimg["mask"]
        gap = cimg["depth"] - bimg["depth"]
        hit = both & (gap > 0.0005) & (gap < 0.012)
        poke_px += int(hit.sum())
        if hit.any():
            poke_gaps.append(gap[hit])
        shaded_px += int(cimg["mask"].sum())
    gaps = np.concatenate(poke_gaps) if poke_gaps else np.zeros(0)
    return {"pixels": poke_px, "shaded_px": shaded_px,
            "fraction": float(poke_px) / max(1, shaded_px),
            "depth_p95_mm": float(np.percentile(gaps, 95)) * 1000 if gaps.size else 0.0,
            "depth_max_mm": float(gaps.max()) * 1000 if gaps.size else 0.0}


def float_mask(sd, lab, hug_mat, auto_float=False, clr=None, excess_tol=0.008, loose=0.025):
    """float 掩码与读数（抽自 measure_pose，逐行等价；orig_fidelity 的 A4 豁免判定也用它）。

    float: only where the garment is meant to hug the body.  A vertex that sits
    further than --loose from the body belongs to a loose or hanging part, where the
    gap is the design, not a defect.  With --auto-float the "meant to hug" judgement
    comes from the part itself: its own median gap is the baseline, and a vertex that
    rides --excess-tol above that while still inside --loose is a float (no material
    names needed, which is what makes this runnable on somebody else's mod).
    """
    excess = np.zeros(len(sd))
    if auto_float:
        for c in np.unique(lab):
            m = lab == c
            if int(m.sum()) >= 3:
                excess[m] = sd[m] - np.median(sd[m])
        hug = sd < loose
        fl_mask = hug & (excess > excess_tol)
        fl = np.where(fl_mask, excess, 0.0)
    else:
        hug = (sd < loose) & hug_mat
        fl = np.where(hug, np.clip(sd - clr, 0, None), 0.0)
        fl_mask = fl > TH_FLOAT
    return dict(fl_mask=fl_mask, fl=fl, hug=hug, excess=excess)


def measure_pose(V0, T, Vp, bsqp, bVp, bT, edges, rest_len, rest_area, pairs, lab,
                 clr, hug_mat, auto_float=False, excess_tol=0.008, loose=0.025):
    """一个姿势下的全部读数（sink / float / poke / strain / split）+ flags。

    抽自 main()，逐行等价；返回 (entry, aux)，aux 仅带渲染用的 pen（不进 report）。
    """
    sd, cpg, ng, tig = bsqp.signed_parity(Vp)
    pen = np.clip(-sd, 0, None)
    area, patch, ntri = patch_areas(Vp, T, pen > 0)
    _fm = float_mask(sd, lab, hug_mat, auto_float=auto_float, clr=clr,
                     excess_tol=excess_tol, loose=loose)
    excess, hug, fl_mask, fl = _fm["excess"], _fm["hug"], _fm["fl_mask"], _fm["fl"]
    farea, fpatch, _ = patch_areas(Vp, T, fl_mask)
    loose_mask = (~hug)
    larea, lpatch, _ = patch_areas(Vp, T, loose_mask)

    poke = poke_through(Vp, T, bVp, bT)

    # distortion
    pl = np.linalg.norm(Vp[edges[:, 0]] - Vp[edges[:, 1]], axis=1)
    okz = rest_len > 1e-3
    strain = np.abs(np.log(np.maximum(pl[okz], 1e-9) / rest_len[okz]))
    ar = hm.triangle_areas(Vp, T) / np.maximum(rest_area, 1e-12)

    # split: seam pairs separating in this pose
    split_n = 0
    split_max = 0.0
    if len(pairs):
        d0 = np.linalg.norm(V0[pairs[:, 0]] - V0[pairs[:, 1]], axis=1)
        d1 = np.linalg.norm(Vp[pairs[:, 0]] - Vp[pairs[:, 1]], axis=1)
        grow = d1 - d0
        split_n = int((grow > TH_SPLIT_GAP).sum())
        split_max = float(grow.max())

    entry = {
        "sink": {"verts": int((pen > 0).sum()), "ratio": float((pen > 0).mean()),
                 "p95_mm": float(np.percentile(pen, 95) * 1000),
                 "max_mm": float(pen.max() * 1000), "area_cm2": area * 1e4,
                 "patch_cm2": patch * 1e4},
        "float": {"verts": int(fl_mask.sum()), "p95_mm": float(np.percentile(fl, 95) * 1000),
                  "max_mm": float(fl.max() * 1000), "area_cm2": farea * 1e4,
                  "patch_cm2": fpatch * 1e4,
                  "loose_cm2": larea * 1e4,
                  "excess_max_mm": float(excess.max() * 1000),
                  "auto": bool(auto_float)},
        "poke_through": poke,
        "distortion": {"strain_p99": float(np.percentile(strain, 99)), "strain_max": float(strain.max()),
                       "area_ratio_p99": float(np.percentile(ar, 99)),
                       "area_out_of_band": int(((ar < 0.6) | (ar > 1.7)).sum())},
        "split": {"seam_pairs": int(len(pairs)), "separated": split_n,
                  "max_gap_mm": split_max * 1000},
    }
    flags = []
    if entry["sink"]["ratio"] > TH_PEN_RATIO or entry["sink"]["p95_mm"] > TH_PEN_P95 * 1000:
        flags.append("SINK")
    if entry["sink"]["patch_cm2"] > TH_PEN_AREA * 1e4:
        flags.append("SINK_PATCH")
    if (bool(np.any(hug_mat)) or auto_float) and entry["float"]["patch_cm2"] > TH_PEN_AREA * 1e4:
        flags.append("FLOAT")
    if entry["poke_through"]["fraction"] > 0.002:
        flags.append("POKE")
    if entry["distortion"]["strain_p99"] > TH_STRAIN_P99:
        flags.append("DEFORM")
    if entry["split"]["separated"] > 0:
        flags.append("SPLIT")
    entry["flags"] = flags
    return entry, {"pen": pen}


def chord_metrics(V, T, bsq, n=10):
    """面级弦切：每三角取 N=10 个重心采样点，测它们相对素体的有符号距离。

    common/04 §3：只看顶点会漏掉“三个顶点都在体外、面心已穿体”的弦切。
    返回 min_sd_mm / p95 / 采样落入体内比例 / 重心在体内的三角数。
    """
    if len(T) == 0:
        return {"samples": 0, "min_sd_mm": 0.0, "p95_mm": 0.0, "inside_ratio": 0.0,
                "tris_centroid_inside": 0, "tri_inside_ratio": 0.0}
    # 重心坐标：1/3 中心 + 3 条中线中点 + 3 个顶点内缩 + 均匀网格
    bary = np.array([[1 / 3, 1 / 3, 1 / 3],
                     [0.5, 0.5, 0.0], [0.0, 0.5, 0.5], [0.5, 0.0, 0.5],
                     [0.6, 0.2, 0.2], [0.2, 0.6, 0.2], [0.2, 0.2, 0.6],
                     [0.45, 0.45, 0.10], [0.10, 0.45, 0.45], [0.45, 0.10, 0.45]], float)
    if n != len(bary):
        bary = bary[:n] if n < len(bary) else np.vstack([bary] * (1 + n // len(bary)))[:n]
    A, B, C = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    pts = (bary[None, :, 0:1] * A[:, None] + bary[None, :, 1:2] * B[:, None]
           + bary[None, :, 2:3] * C[:, None])            # (ntri, n, 3)
    flat = pts.reshape(-1, 3)
    sd, *_ = bsq.signed_parity(flat)
    sd = sd.reshape(len(T), -1)
    cen = sd[:, 0]
    return {"samples": int(flat.shape[0]),
            "min_sd_mm": float(sd.min() * 1000),
            "p95_mm": float(np.percentile(sd, 5) * 1000),
            "inside_ratio": float((sd < 0).mean()),
            "tris_centroid_inside": int((cen < 0).sum()),
            "tri_inside_ratio": float((cen < 0).mean())}


def short_edge_metrics(V0, Vp, T, edges, rest_len, weight_l1, thresh=0.002):
    """短边单列（common/06 §20.5）：rest < thresh 的边两端权重 L1 差 + 逐姿势应变。

    短边在回归时被平滑算子当成一级邻域，权重一跳就是大比例，所以单列看。
    """
    sel = rest_len < thresh
    if not sel.any():
        return {"n": 0, "thresh_mm": thresh * 1000, "strain_p95": 0.0, "strain_max": 0.0,
                "weight_l1_p50": 0.0, "weight_l1_max": 0.0, "high_weight": 0}
    e = edges[sel]
    pl = np.linalg.norm(Vp[e[:, 0]] - Vp[e[:, 1]], axis=1)
    strain = np.abs(np.log(np.maximum(pl, 1e-9) / np.maximum(rest_len[sel], 1e-9)))
    l1 = np.abs(weight_l1[e[:, 0]] - weight_l1[e[:, 1]]) if weight_l1 is not None else np.zeros(len(e))
    return {"n": int(len(e)), "thresh_mm": thresh * 1000,
            "rest_p50_mm": float(np.median(rest_len[sel]) * 1000),
            "strain_p95": float(np.percentile(strain, 95)), "strain_max": float(strain.max()),
            "weight_l1_p50": float(np.median(l1)), "weight_l1_max": float(l1.max()),
            "high_weight": int((l1 > TH_SPLIT_W).sum())}


def weight_l1_vector(weights4, bones):
    """逐顶点权重向量（按 bones 名排序展开），用来算短边两端的 L1 差。"""
    name_ix = {b: i for i, b in enumerate(bones)}
    W = np.zeros((len(weights4), len(bones)))
    for i, ws in enumerate(weights4):
        for w, nm in ws:
            j = name_ix.get(nm)
            if j is not None:
                W[i, j] = float(w)
    return W


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fit", required=True)
    ap.add_argument("--body", required=True)
    ap.add_argument("--skel", required=True)
    ap.add_argument("--skirt-ref", default=None)
    ap.add_argument("--clearance", action="append", default=[])
    ap.add_argument("--default-clearance", type=float, default=0.002)
    ap.add_argument("--hug", action="append", default=[],
                    help="materials that must hug the body; only these can raise FLOAT")
    ap.add_argument("--auto-float", action="store_true",
                    help="float = a part riding above its own fitted baseline: per connected "
                         "component take the median gap to the body, flag what exceeds it by "
                         "--excess-tol while still inside --loose.  Needs no part names, so it "
                         "works on a mod whose materials mean nothing to us")
    ap.add_argument("--excess-tol", type=float, default=0.008,
                    help="how far above its component's median gap a vertex must sit to be a "
                         "float candidate (auto-float mode)")
    ap.add_argument("--loose", type=float, default=0.025,
                    help="beyond this distance to the body a vertex is a loose/hanging part, not a defect")
    ap.add_argument("--poses", default="tpose")
    ap.add_argument("--out", default=None)
    ap.add_argument("--renderdir", default=None)
    ap.add_argument("--size", type=int, default=560)
    ap.add_argument("--views", default="front,back,three")
    a = ap.parse_args()

    fit = json.load(open(a.fit, encoding="utf-8"))
    V0 = np.array(fit["positions"], dtype=float)
    T = np.array(fit["triangles"], dtype=np.int64)
    tri_mat = np.array(fit["tri_mat"], dtype=np.int64)
    mats = fit["mats"]
    weights4 = fit["weights4"]
    b = hm.load_npz(a.body)
    skd = json.load(open(a.skel, encoding="utf-8"))
    sk = cp.Skeleton(a.skel, prefer_pids=skd["bone_pid"])
    sk.set_anchors(skd["bone_pid"])

    clr = np.full(len(V0), a.default_clearance)
    for spec in a.clearance:
        mn, _, val = spec.partition(":")
        if mn in mats:
            clr[np.isin(np.arange(len(V0)), np.unique(T[tri_mat == mats.index(mn)]))] = float(val)

    hug_mat = np.zeros(len(V0), bool)
    for mn in a.hug:
        if mn in mats:
            hug_mat[np.isin(np.arange(len(V0)), np.unique(T[tri_mat == mats.index(mn)]))] = True

    bsq = hm.SurfaceQuery(b["V"], b["T"])
    edges = np.unique(np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1), axis=0)
    rest_len = np.linalg.norm(V0[edges[:, 0]] - V0[edges[:, 1]], axis=1)
    rest_area = hm.triangle_areas(V0, T)
    pairs = seam_pairs(V0, T)
    lab, size = hm.components(len(V0), T)
    Wm = np.zeros((len(V0), 0))
    report = {"fit": os.path.abspath(a.fit), "verts": int(len(V0)), "tris": int(len(T)),
              "components": int(len(size)), "poses": {}, "thresholds": {
                  "pen_ratio": TH_PEN_RATIO, "pen_p95_mm": TH_PEN_P95 * 1000,
                  "float_mm": TH_FLOAT * 1000, "strain_p99": TH_STRAIN_P99,
                  "split_gap_mm": TH_SPLIT_GAP * 1000, "split_weight": TH_SPLIT_W}}

    images = []
    for pose in [p for p in a.poses.split(",") if p]:
        sk.clear_pose()
        if pose != "tpose":
            sk.set_pose(cp.POSE_PRESETS[pose])
        Vp = sk.skin_named(V0, weights4)
        bVp = sk.skin_indexed(b["V"], b["W"], b["I"], skd["bones"])
        bsqp = hm.SurfaceQuery(bVp, b["T"])

        entry, aux = measure_pose(V0, T, Vp, bsqp, bVp, b["T"], edges, rest_len, rest_area,
                                 pairs, lab, clr, hug_mat, auto_float=a.auto_float,
                                 excess_tol=a.excess_tol, loose=a.loose)
        pen = aux["pen"]
        flags = entry["flags"]
        report["poses"][pose] = entry
        print("CHECK %-10s sink %4d(%.1f%%) p95 %5.2fmm patch %5.2fcm2 | float %5.2fcm2 (loose %6.1fcm2) | poke %5.2f%% | strain p99 %.3f | split %d %s"
              % (pose, entry["sink"]["verts"], entry["sink"]["ratio"] * 100, entry["sink"]["p95_mm"],
                 entry["sink"]["patch_cm2"], entry["float"]["patch_cm2"], entry["float"]["loose_cm2"], entry["poke_through"]["fraction"] * 100,
                 entry["distortion"]["strain_p99"], entry["split"]["separated"], ",".join(flags) or "-"))

        if a.renderdir:
            os.makedirs(a.renderdir, exist_ok=True)
            for vname in a.views.split(","):
                yaw, pitch = {"front": (0, 6), "back": (180, 6), "three": (35, 12),
                              "left": (90, 6), "right": (270, 6)}[vname]
                view, eye = hm.orbit_view(yaw, pitch, np.array([0, 1.0, 0]), 2.6)
                W = int(a.size * 0.65)
                H = a.size
                body_col = np.tile([0.80, 0.68, 0.62], (len(b["T"]), 1))
                heat = np.zeros((len(Vp), 3))
                t = np.clip((pen[:, None] + 0.0005) / 0.0205, 0, 1)
                heat = np.array([0.95, 0.85, 0.15]) * (1 - t) + np.array([0.85, 0.08, 0.08]) * t
                cloth_col = heat[T].mean(axis=1)
                bimg = hm.rasterize(bVp, b["T"], view, eye, 30.0, W, H, face_color=body_col)
                cimg = hm.rasterize(Vp, T, view, eye, 30.0, W, H, face_color=cloth_col)
                rgb = bimg["rgb"].copy()
                show = cimg["mask"] & (cimg["depth"] <= bimg["depth"])
                rgb[show] = cimg["rgb"][show]
                path = os.path.join(a.renderdir, "%s_%s.png" % (pose, vname))
                hm.save_png(path, rgb)
                images.append(path)
            print("CHECK      render -> %s" % os.path.join(a.renderdir, "%s_*" % pose))

    allflags = sorted({f for p in report["poses"].values() for f in p["flags"]})
    report["flags"] = allflags
    print("CHECK> summary flags: %s" % (", ".join(allflags) if allflags else "none"))
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        json.dump(report, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("CHECK> wrote", a.out)
    if a.renderdir and images:
        for pose in report["poses"]:
            sub = [p for p in images if os.path.basename(p).startswith(pose + "_")]
            if sub:
                hm.montage(sub, os.path.join(a.renderdir, "montage_%s.png" % pose))


if __name__ == "__main__":
    main()
