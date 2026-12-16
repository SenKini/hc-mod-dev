# -*- coding: utf-8 -*-
"""fidelity_ops.py -- 四域验收仪器的读数算子与包解码层。

被 `orig_fidelity.py`（M10 穿模域）与 `heel_pose.py`（鞋类两态）import；不单独作为入口验收。

内容
----
1) 阈值表：M10 各读数用的判据（sink / float / poke / strain / split）。
2) 网格算子：面级弦切采样、浮空掩码、分块面积、缝合点配对、四视角像素 poke、
   逐姿势读数、短边应变与权重 L1。
3) 包解码：`dump_bundle`（每个够大的 SkinnedMeshRenderer → npz + fit json）、
   `merged_skel`（素体骨架并入件自带骨链）、`prepare`（缓存素体 + 骨架）。

口径
----
* 距离一律是「到三角面」的有符号距离 + 射线奇偶定号，不用 k=1 最近顶点冒充。
* 陷入与浮空都按「深度决定缺陷、面积只决定规模」；陷入永远不自动判交付不过。
* poke 是投影差：身体在前、深度差 ≥0.5 mm 且 <12 mm 的朝向相机面片才算。

用法（仅缓存素体/骨架）
----------------------
    python tools/fidelity_ops.py prepare --game D:\\game_copy\\HC --cache work/verify
"""
import json
import os
import struct
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from mw.core import geom as gd
from mw.core import mesh as hm

PY = sys.executable
BODY_BUNDLE = "abdata/chara/oo_base.unity3d"
BODY_MESH = "o_body"
BODY_PREFAB = "p_cf_jm_body_00"

# M10 穿模域的判据（依据见 docs/common/14-四域验收仪器.md §4 与 §7）
TH = {"sink_patch_cm2": 4.0, "sink_p95_mm": 1.0, "visible_mm": 1.0,
      "float_gap_mm": 5.0, "float_patch_cm2": 4.0,
      "poke_fraction": 0.002, "poke_hard_fraction": 0.01, "strain_p99": 0.18, "split_pairs": 0}

TH_PEN_RATIO = 0.02      # >2% of vertices inside the body
TH_PEN_P95 = 0.001       # p95 penetration depth 1 mm
TH_PEN_AREA = 4e-4       # single patch 4 cm^2
TH_FLOAT = 0.005         # 5 mm beyond the expected clearance
TH_STRAIN_P99 = 0.18     # 18% on the 99th percentile of |ln edge ratio|
TH_SPLIT_GAP = 0.001     # paired vertices 1 mm apart
TH_SPLIT_W = 0.3         # L1 weight difference across a seam
VIEWS = [("front", 0, 6), ("back", 180, 6), ("left", 90, 6), ("right", 270, 6), ("three", 35, 12)]


# ------------------------------------------------------------------ 网格算子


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
    """四视角像素级 poke：只取前向面，body 赢在 cloth 前 0.5–12 mm 的像素计为露皮。"""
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
    """float 掩码与读数；A4 豁免判定（浮空块是否连到自由边界环）也用它。

    float: only where the garment is meant to hug the body.  A vertex that sits
    further than --loose from the body belongs to a loose or hanging part, where the
    gap is the design, not a defect.  With auto_float the "meant to hug" judgement
    comes from the part itself: its own median gap is the baseline, and a vertex that
    rides --excess-tol above that while still inside --loose is a float.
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

    返回 (entry, aux)，aux 仅带渲染用的 pen（不进 report）。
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

    只看顶点会漏掉「三个顶点都在体外、面心已穿体」的弦切。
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
    """短边单列：rest < thresh 的边两端权重 L1 差 + 逐姿势应变。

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


# ------------------------------------------------------------------ 包解码


def ensure_dir(p):
    if p:
        os.makedirs(p, exist_ok=True)


def mat_names(env, smr_tree):
    out = []
    for pptr in (smr_tree.get("m_Materials") or []):
        pid = (pptr or {}).get("m_PathID")
        nm = None
        for o in env.objects:
            if o.path_id == pid and o.type.name == "Material":
                nm = o.read_typetree().get("m_Name")
                break
        out.append(nm or "mat%d" % len(out))
    return out


def mat_info(env, name):
    """材质名 -> {"name", "cull"}。`_Cull` 实机决定单面/双面，预览的 `game` 口径照它走。"""
    for o in env.objects:
        if o.type.name != "Material":
            continue
        t = o.read_typetree()
        if t.get("m_Name") != name:
            continue
        fl = {k: v for k, v in (t.get("m_SavedProperties", {}).get("m_Floats") or [])}
        return {"name": name, "cull": float(fl.get("_Cull", 2.0))}
    return {"name": name, "cull": None}


def transform_names(env):
    names = {}
    for o in env.objects:
        if o.type.name == "Transform":
            t = o.read_typetree()
            go = (t.get("m_GameObject") or {}).get("m_PathID")
            nm = "?"
            for o2 in env.objects:
                if o2.path_id == go and o2.type.name == "GameObject":
                    nm = o2.read_typetree().get("m_Name")
                    break
            names[o.path_id] = nm
    return names


def tri_mat_from_submeshes(t, ntris):
    subs = t.get("m_SubMeshes") or []
    if len(subs) <= 1:
        return np.zeros(ntris, np.int64), 1
    tm = np.zeros(ntris, np.int64)
    for mi, s in enumerate(subs):
        first = int(s.get("firstByte", 0)) // 2 // 3
        count = int(s.get("indexCount", 0)) // 3
        tm[first:first + count] = mi
    return tm, len(subs)


def dump_bundle(bundle, cache, min_verts=200, prefab=None, tag=None):
    """Every sizable SkinnedMeshRenderer -> npz + fit json (positions/triangles/mats/weights4)."""
    ensure_dir(cache)
    env = gd.load(bundle)
    objs, meshes = gd.mesh_index(env)
    tnames = transform_names(env)
    by_pid = {m[1]: m for m in meshes}
    slots = []
    for o in env.objects:
        if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
            continue
        st = o.read_typetree()
        skinned = o.type.name == "SkinnedMeshRenderer"
        go_pid = (st.get("m_GameObject") or {}).get("m_PathID")
        go = next((x for x in env.objects if x.path_id == go_pid and x.type.name == "GameObject"), None)
        go_name = go.read_typetree().get("m_Name") if go else "?"
        if prefab and prefab not in go_name:
            continue
        mid = (st.get("m_Mesh") or {}).get("m_PathID")
        rec = by_pid.get(mid)
        if rec is None:
            continue
        name, pid, n, bb, t, ch, offs, strides, data = rec
        if n < min_verts:
            slots.append({"go": go_name, "mesh": name, "verts": n, "skip": "too small"})
            continue
        pos = gd.chan_val(ch, 0, offs, strides, data, n)
        uv = gd.chan_val(ch, 4, offs, strides, data, n)
        w = gd.chan_val(ch, 12, offs, strides, data, n)
        bi = gd.chan_val(ch, 13, offs, strides, data, n)
        ib = t["m_IndexBuffer"]
        if not isinstance(ib, (bytes, bytearray)):
            ib = bytes(int(v) for v in ib)
        tri = np.array(struct.unpack_from("<%dH" % (len(ib) // 2), ib, 0), dtype=np.int32).reshape(-1, 3)
        bone_pids = [(b or {}).get("m_PathID") for b in (st.get("m_Bones") or [])]
        bone_names = [tnames.get(p, "?") for p in bone_pids]
        mats = mat_names(env, st)
        tri_mat, nsub = tri_mat_from_submeshes(t, len(tri))
        if nsub == 1:
            mats = [mats[0] if mats else "all"]
        base = "%s__%s" % (tag or "", go_name) if tag else go_name
        base = base.strip("_").replace(os.sep, "_")
        npz = os.path.join(cache, base + ".npz")
        np.savez_compressed(npz, name=name, positions=pos.astype(float), triangles=tri,
                            tri_mat=tri_mat, mats=np.array(mats, dtype=object).astype(str),
                            uv0=(uv.astype(float) if uv is not None else None))
        weights4 = []
        if not skinned or w is None or bi is None:
            weights4 = []
        else:
            for i in range(n):
                ws = []
                for k in range(4):
                    ww = float(w[i, k])
                    ix = int(bi[i, k])
                    if ww > 1e-6 and 0 <= ix < len(bone_names):
                        ws.append([ww, bone_names[ix]])
                s = sum(x[0] for x in ws)
                if s > 1e-6:
                    ws = [[x[0] / s, x[1]] for x in ws]
                weights4.append(ws)
        fit = os.path.join(cache, base + ".fit.json")
        mi = mat_info(env, mats[0] if mats else "")
        json.dump({"positions": pos.tolist(), "triangles": tri.tolist(),
                   "tri_mat": tri_mat.tolist(), "mats": list(mats),
                   "material": mi,
                   "uv0": (uv.tolist() if uv is not None else None),
                   "weights4": weights4, "bundle": os.path.abspath(bundle), "mesh": name},
                  open(fit, "w", encoding="utf-8"), ensure_ascii=False)
        slots.append({"go": go_name, "mesh": name, "verts": int(n), "tris": int(len(tri)),
                      "mats": list(mats), "bones": len(bone_names), "fit": fit, "npz": npz,
                      "skinned": bool(weights4)})
    return slots


def merged_skel(body_skel, bundle, cache):
    """Body skeleton + the article's own bones (skirt/ribbon bones live in the article, not in
    the body bundle).  Without this, every vertex weighted to a bone the body never heard of
    stays frozen in posed checks and shows up as fake deformation."""
    out = os.path.join(cache, "skel.json")
    if os.path.exists(out):
        return out
    d = json.load(open(body_skel, encoding="utf-8"))
    tf = dict(d["transforms"])
    try:
        env = gd.load(bundle)
        _, meshes = gd.mesh_index(env)
        cand = [m for m in meshes if m[2] >= 200]
        if not cand:
            return body_skel
        tmp = os.path.join(cache, "_article_skel.json")
        r = subprocess.run([PY, os.path.join(HERE, "skel_dump.py"), bundle, cand[0][0], tmp],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not os.path.exists(tmp):
            return body_skel
        other = {int(k): v for k, v in json.load(open(tmp, encoding="utf-8"))["transforms"].items()}
        remap = {}
        for pid in other:
            new = pid
            while str(new) in tf:
                new -= 2 ** 62
            remap[pid] = new
        for pid, t in other.items():
            t = dict(t)
            if t.get("father") is not None:
                t["father"] = remap.get(t["father"], t["father"])
            tf[str(remap[pid])] = t
        os.remove(tmp)
    except Exception as exc:  # a skeleton that fails to merge is not a reason to refuse to check
        print("     (skeleton merge skipped: %s)" % exc)
        return body_skel
    d["transforms"] = tf
    json.dump(d, open(out, "w", encoding="utf-8"), ensure_ascii=False)
    print("     merged skeleton: %d transforms (%s)" % (len(tf), os.path.basename(body_skel)))
    return out


def prepare(game, cache, force=False):
    """Cache the body mesh + its skeleton (the measuring stick for every reading)."""
    ensure_dir(cache)
    body_npz = os.path.join(cache, "body.npz")
    body_skel = os.path.join(cache, "body_skel.json")
    bundle = os.path.join(game, BODY_BUNDLE)
    if not os.path.exists(bundle):
        raise SystemExit("body bundle not found: " + bundle)
    if os.path.exists(body_npz) and os.path.exists(body_skel) and not force:
        print("PREP> cache hit  %s" % body_npz)
        return body_npz, body_skel
    r = subprocess.run([PY, os.path.join(HERE, "skel_dump.py"), bundle, BODY_MESH, body_skel],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit("skel_dump failed: " + (r.stderr or r.stdout))
    env = gd.load(bundle)
    _, meshes = gd.mesh_index(env)
    rec = next((m for m in meshes if m[0] == BODY_MESH), None)
    if rec is None:
        raise SystemExit("mesh %s not in %s" % (BODY_MESH, bundle))
    name, pid, n, bb, t, ch, offs, strides, data = rec
    pos = gd.chan_val(ch, 0, offs, strides, data, n)
    nrm = gd.chan_val(ch, 1, offs, strides, data, n)
    uv = gd.chan_val(ch, 4, offs, strides, data, n)
    w = gd.chan_val(ch, 12, offs, strides, data, n)
    bi = gd.chan_val(ch, 13, offs, strides, data, n)
    ib = t["m_IndexBuffer"]
    if not isinstance(ib, (bytes, bytearray)):
        ib = bytes(int(v) for v in ib)
    tri = np.array(struct.unpack_from("<%dH" % (len(ib) // 2), ib, 0), dtype=np.int32).reshape(-1, 3)
    hm.save_npz(body_npz, pos.astype(float), tri.astype(np.int64),
                UV=(uv if uv is not None else np.zeros((n, 2))).astype(float),
                N=(nrm if nrm is not None else np.zeros((n, 3))).astype(float),
                W=(w if w is not None else np.zeros((n, 4))).astype(float),
                I=(bi if bi is not None else np.zeros((n, 4))).astype(np.int64),
                name=BODY_MESH)
    print("PREP> body %d verts / %d tris -> %s" % (len(pos), len(tri), body_npz))
    print("PREP> skeleton -> %s" % body_skel)
    return body_npz, body_skel


def main():
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("prepare", help="cache the body mesh + skeleton from the game install")
    p1.add_argument("--game", default=r"D:\game_copy\HC")
    p1.add_argument("--cache", default="work/verify")
    p1.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.cmd == "prepare":
        prepare(a.game, a.cache, force=a.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
