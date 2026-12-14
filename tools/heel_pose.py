# -*- coding: utf-8 -*-
"""按 HC 高跟鞋插件（`src/HC_Heelz/HeelsController.cs`）的语义摆脚，一条命令出读数与图。

插件语义照抄，不自行解释：

    cf_n_height.localPosition.y   = height                    # 绝对值覆盖，x/z 保留
    cf_j_foot_L/R.localRotation   = base * Euler(angle, 0, 0)  # L/R 同式同号
    cf_j_toes_L/R.localRotation   = base * Euler(toe, 0, 0)    # L/R 同式同号

`base` 是静置态的局部旋转。落地由 `tools/cloth_pose.Skeleton.set_heel` /
`posed_world` 正向算世界矩阵，蒙皮用 `Skeleton.skin_*`（与 `cloth_check` 同一条 LBS）。

usage:
    python tools/heel_pose.py --bundle D:\\game_copy\\HC\\abdata\\chara\\co_shoes_00.unity3d \\
        --mesh o_shoes_pumps00 --height 0.05 --angle 25 --toe 15 \\
        --body work/verify/body.npz --skel work/verify/body_skel.json \\
        --out out/heel/pose/heel --views front,left,three,feet --size 900

    python tools/heel_pose.py --fit out/heel/fit/shoes_fit.npz --skel work/verify/body_skel.json \\
        --body work/verify/body.npz --height 0 --angle 0 --toe 0 --out out/heel/pose/flat

    python tools/heel_pose.py --body-only --height 0.05 --angle 25 --toe 15 --out out/heel/pose/foot

读数（`readings.json`，同一输入两次跑除 `generatedAt` 外逐字节相同）：
    sole_min_y        鞋在角色空间的最低点 y（m）；0 ± 2 mm = 鞋底在地面上
    shoe_inside_body  鞋外表面顶点落进素体（腿/脚）的顶点数、最深 mm、p95 mm
    foot_out          素体脚顶点穿出鞋外表面的顶点数、最深 mm
    edge_ratio        相对静置态的边长比：>1.25 / <0.8 的条数（鞋被拉坏 = 关节在动）
    lift              摆姿后鞋包围盒中心的位移（m 与三分量）

退出码：0 = 读数无异常；1 = 报了异常（读数与图照出）；3 = 输入错误。
"""
import argparse
import datetime
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cloth_pose as cp                                          # noqa: E402
from mw.core import mesh as hm                                              # noqa: E402

DEFAULT_BODY = (os.path.join(ROOT, "work", "verify", "body.npz"),
                os.path.join(ROOT, "work", "geom", "body.npz"))
DEFAULT_SKEL = (os.path.join(ROOT, "work", "verify", "body_skel.json"),
                os.path.join(ROOT, "work", "geom", "body_skel.json"))
DEFAULT_VIEWS = "front,left,three,feet"

# 判据（写进 note，与读数一起给，不藏）；阈值取「看得见才算缺陷」，见 docs/common/06-验证与门禁.md
TH = {"sole_mm": 2.0, "foot_sole_mm": 5.0, "foot_out_verts": 100, "foot_out_mm": 10.0,
      "shoe_inside_verts": 200, "shoe_inside_mm": 20.0,
      "edge_out_of_band": 100, "foot_cap_mm": 8.0, "foot_tol_mm": 1.0,
      "in_body_tol_mm": 1.0}


class InputError(Exception):
    pass


def first_existing(paths):
    return next((p for p in paths if os.path.isfile(p)), None)


# --------------------------------------------------------------------------- 输入


def load_skel(path):
    if not path or not os.path.isfile(path):
        raise InputError("骨架 json 不存在：%s" % path)
    doc = json.load(open(path, encoding="utf-8"))
    if not doc.get("transforms") or not doc.get("bones"):
        raise InputError("%s 不是 skel_dump 的骨架 json（缺 transforms / bones）" % path)
    sk = cp.Skeleton(path, prefer_pids=doc["bone_pid"])
    sk.set_anchors(doc["bone_pid"])
    return sk, doc


def load_body(path):
    if not path or not os.path.isfile(path):
        raise InputError("素体 npz 不存在：%s（先 `tools/cloth_verify.py prepare --game <dir>`）"
                         % path)
    b = hm.load_npz(path)
    if b["W"] is None or b["I"] is None:
        raise InputError("%s 没有 weights / bone_indices，不能摆姿；用 cloth_verify prepare 的产物"
                         % path)
    return b


def shoe_from_fit(path):
    """fit json（带 weights4，按骨名）/ geom_dump 的 npz（带 weights，按骨序 + `--fit-bones`）。"""
    if not os.path.isfile(path):
        raise InputError("--fit 文件不存在：%s" % path)
    if path.lower().endswith(".npz"):
        d = np.load(path, allow_pickle=True)
        V = np.asarray(d["positions"], dtype=np.float64)
        T = np.asarray(d["triangles"], dtype=np.int64).reshape(-1, 3)
        uv = np.asarray(d["uv0"], dtype=np.float64) if "uv0" in d else None
        W = np.asarray(d["weights"], dtype=np.float64) if "weights" in d else None
        I = np.asarray(d["bone_indices"], dtype=np.int64) if "bone_indices" in d else None
        if W is None or I is None:
            raise InputError("%s 没有 weights / bone_indices：用带 weights4 的 fit json，"
                             "或 `mw/core/geom.py dump` 的 npz" % path)
        tri_mat = np.asarray(d["tri_mat"], np.int64) if "tri_mat" in d else np.zeros(len(T), np.int64)
        mats = [str(m) for m in d["mats"]] if "mats" in d else ["mat0"]
        return {"V": V, "T": T, "tri_mat": tri_mat, "mats": mats, "uv": uv,
                "material": None,
                "W": W, "I": I, "weights4": None, "name": str(d["name"]) if "name" in d else "",
                "path": os.path.abspath(path)}
    d = json.load(open(path, encoding="utf-8"))
    if not d.get("positions"):
        raise InputError("%s 不是 fit json（没有 positions）" % path)
    V = np.asarray(d["positions"], dtype=np.float64)
    T = np.asarray(d["triangles"], dtype=np.int64).reshape(-1, 3)
    w4 = d.get("weights4") or None
    if not w4:
        raise InputError("%s 没有 weights4：鞋件必须带蒙皮权重（或换 --bundle 现场解码）" % path)
    uv = np.asarray(d["uv0"], dtype=np.float64) if d.get("uv0") else None
    return {"V": V, "T": T, "tri_mat": np.asarray(d.get("tri_mat") or np.zeros(len(T)), np.int64),
            "mats": [str(m) for m in (d.get("mats") or ["mat0"])], "uv": uv,
            "material": d.get("material"),
            "W": None, "I": None, "weights4": w4, "name": str(d.get("mesh") or ""),
            "path": os.path.abspath(path)}


def shoe_from_bundle(bundle, cache, mesh=None, prefab=None, min_verts=200):
    """现场解码（`cloth_verify.dump_bundle` 是既有的取包路径：通道表来自 geom_dump）。"""
    import cloth_verify as cv
    if not os.path.isfile(bundle):
        raise InputError("包不存在：%s" % bundle)
    slots = cv.dump_bundle(bundle, cache, min_verts, prefab=prefab)
    cand = [s for s in slots if "fit" in s]
    if mesh:
        cand = [s for s in cand if mesh in (s.get("mesh") or "") or mesh in (s.get("go") or "")]
    if not cand:
        raise InputError("包里没有 %s 的蒙皮网格（≥%d 顶点）；用 --mesh 点名，候选：%s"
                         % (mesh or "任何", min_verts,
                            ",".join(s.get("go") or "?" for s in slots) or "无"))
    slot = cand[0]
    shoe = shoe_from_fit(slot["fit"])
    shoe["slot"] = {"go": slot["go"], "mesh": slot["mesh"], "verts": slot["verts"],
                    "bones": slot.get("bones")}
    shoe["bundle"] = os.path.abspath(bundle)
    return shoe


# --------------------------------------------------------------------------- 骨架合并


def ensure_bones(sk, doc, shoe, bundle, cache, skel_path):
    """鞋件若用了素体骨架没有的骨（裙/飘带/配件自带的链），按 `cloth_verify.merged_skel`
    的同一口径把包里的 Transform 并进来；鞋件的骨本来就在素体骨架上时直接跳过。"""
    need = set()
    if shoe["weights4"]:
        need = {nm for ws in shoe["weights4"] for _, nm in ws if nm}
    else:
        need = {doc["bones"][i] for i in np.unique(shoe["I"]) if 0 <= i < len(doc["bones"])}
    missing = sorted(n for n in need if n not in sk.name_pid)
    out = {"needed": len(need), "missing": missing, "merged": 0, "path": None}
    if not missing:
        return sk, out
    if not bundle:
        out["unresolved"] = missing
        return sk, out
    import cloth_verify as cv
    try:
        merged = cv.merged_skel(skel_path, bundle, cache)
    except Exception as exc:                                    # noqa: BLE001
        out["unresolved"] = missing
        out["error"] = "%s: %s" % (type(exc).__name__, exc)
        return sk, out
    if os.path.abspath(merged) == os.path.abspath(skel_path):
        out["unresolved"] = missing
        return sk, out
    added = sk.merge(merged, only_names=need)
    sk.set_anchors(doc["bone_pid"])
    out.update({"merged": added, "path": os.path.abspath(merged),
                "unresolved": sorted(n for n in need if n not in sk.name_pid)})
    return sk, out


# --------------------------------------------------------------------------- 几何


def skin_shoe(sk, shoe):
    if shoe["weights4"]:
        return sk.skin_named(shoe["V"], shoe["weights4"])
    return sk.skin_indexed(shoe["V"], shoe["W"], shoe["I"], shoe["bone_names"])


def foot_region(body, doc):
    """素体脚部顶点：主导骨是 cf_j_foot_* / cf_j_toes_*（摆姿后仍贴着鞋的那片皮肤）。"""
    names = list(doc["bones"])
    W, I = body["W"], body["I"]
    idx = np.asarray(I)[np.arange(len(W)), np.argmax(np.asarray(W), axis=1)]
    hit = np.zeros(len(idx), bool)
    for k, i in enumerate(idx):
        nm = names[i] if 0 <= i < len(names) else ""
        hit[k] = ("foot" in nm) or ("toes" in nm)
    return hit


def outer_surface(Vr, T, body_V, body_T):
    """鞋的**外表面**三角形：法线背离最近素体点的那一半。

    泵把鞋是双层壳（外层 + 内衬，内衬法线朝脚），不分开就会把「皮肤贴着内衬」读成
    「穿出鞋面」。分类只用静置态的几何（鞋内衬的身份不随摆姿变），结果固定复用。
    """
    fn = hm.face_normals(Vr, T)
    c = Vr[T].mean(axis=1)
    sq = hm.SurfaceQuery(body_V, body_T)
    _d, cpb, _ti, _b = sq.closest(c)
    vec = cpb - c
    ln = np.linalg.norm(vec, axis=1)
    ln[ln < 1e-12] = 1.0
    vec = vec / ln[:, None]
    return np.einsum("ij,ij->i", fn, vec) < 0


def rim_triangles(T, rings=1):
    """贴着开口边（鞋口）的三角形：那里的最近点是鞋沿、不是鞋面，不能算穿出。"""
    rimv = np.unique(hm.boundary_edges(T))
    adj = {}
    for ti, tri in enumerate(T):
        for v in tri:
            adj.setdefault(int(v), []).append(ti)
    sel = set()
    for v in rimv:
        sel.update(adj.get(int(v), ()))
    for _ in range(int(rings)):
        grow = set(sel)
        for ti in sel:
            for v in T[ti]:
                grow.update(adj.get(int(v), ()))
        sel = grow
    return np.array([ti in sel for ti in range(len(T))])


def edges_of(T):
    return np.unique(np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]),
                             axis=1), axis=0)


def ankle_world_y(sk):
    """当前姿态下 `cf_j_foot_L` 的世界 y（踝关节高度）；骨架里没有就返回 None。"""
    pid = sk.name_pid.get("cf_j_foot_L")
    if pid is None:
        return None
    return float(sk.posed_world()[pid][1, 3])


def measure(Vs, T, Vb, Tb, foot_mask, keep, rest_len, edges, rest_center, ankle_y=None):
    """一个姿态的全部读数。`keep` = 外表面且非鞋沿的三角形掩码（静置态算一次）。

    `ankle_y` = 该姿态下 `cf_j_foot_L` 的世界 y；给了就一并读出鞋帮口沿高出踝关节多少
    （`collar.over_ankle_mm`）——实机里"脚陷进鞋里"就是这一个数：口沿高于踝关节越多，
    鞋腔越像把脚吞进去。
    """
    sqb = hm.SurfaceQuery(Vb, Tb)
    sd, _cp, _n, _ti = sqb.signed_parity(Vs)
    sd = np.asarray(sd, np.float64)
    inside = sd < -TH["in_body_tol_mm"] / 1000.0

    Tk = T[keep]
    out = {"verts": 0, "total": int(foot_mask.sum()), "max_mm": 0.0}
    if len(Tk) and foot_mask.any():
        sq = hm.SurfaceQuery(Vs, Tk)
        dd, cq, ti, bary = sq.closest(Vb[foot_mask])
        nrm = np.einsum("ij,ijk->ik", bary, sq.nv[Tk[ti]])
        ln = np.linalg.norm(nrm, axis=1)
        ln[ln < 1e-12] = 1.0
        nrm = nrm / ln[:, None]
        side = np.einsum("ij,ij->i", Vb[foot_mask] - cq, nrm)
        sel = (dd < TH["foot_cap_mm"] / 1000.0) & (side > TH["foot_tol_mm"] / 1000.0)
        out = {"verts": int(sel.sum()), "total": int(foot_mask.sum()),
               "max_mm": float(side[sel].max() * 1000.0) if sel.any() else 0.0}

    pl = np.linalg.norm(Vs[edges[:, 0]] - Vs[edges[:, 1]], axis=1)
    ok = rest_len > 1e-3
    ratio = pl[ok] / rest_len[ok]
    center = (Vs.min(axis=0) + Vs.max(axis=0)) / 2.0
    d = center - rest_center
    collar = None
    if ankle_y is not None:
        sole = float(Vs[:, 1].min())
        collar = {"rim_mm": float((Vs[:, 1].max() - sole) * 1000.0),
                  "ankle_mm": float((ankle_y - sole) * 1000.0)}
        collar["over_ankle_mm"] = collar["rim_mm"] - collar["ankle_mm"]
    return {
        "sole_min_y": float(Vs[:, 1].min()),
        "shoe_inside_body": {"verts": int(inside.sum()), "total": int(len(Vs)),
                             "max_mm": float(-sd.min() * 1000.0),
                             "p95_mm": float(-np.percentile(sd, 5) * 1000.0)},
        "foot_out": out,
        "edge_ratio": {"over_1_25": int((ratio > 1.25).sum()),
                       "under_0_8": int((ratio < 0.8).sum()),
                       "edges": int(ok.sum()),
                       "min": float(ratio.min()), "max": float(ratio.max())},
        "lift": {"dx": float(d[0]), "dy": float(d[1]), "dz": float(d[2]),
                 "m": float(np.linalg.norm(d))},
        "shoe_bbox": {"min": [float(v) for v in Vs.min(axis=0)],
                      "max": [float(v) for v in Vs.max(axis=0)]},
        "body_min_y": float(Vb[:, 1].min()),
        "collar": collar,
    }


def verdict(read):
    bad = []
    sole_mm = read["sole_min_y"] * 1000.0
    if abs(sole_mm) > TH["sole_mm"]:
        bad.append("sole_not_grounded: 鞋底最低点 %+.1f mm（目标 0 ± %.0f mm，%s）"
                   % (sole_mm, TH["sole_mm"], "陷进地面" if sole_mm < 0 else "离地"))
    fo = read["foot_out"]
    if fo["verts"] > TH["foot_out_verts"] or fo["max_mm"] > TH["foot_out_mm"]:
        bad.append("foot_through_shoe: %d 个脚顶点在鞋面外，最深 %.1f mm"
                   % (fo["verts"], fo["max_mm"]))
    si = read["shoe_inside_body"]
    if si["verts"] > TH["shoe_inside_verts"] or si["max_mm"] > TH["shoe_inside_mm"]:
        bad.append("shoe_into_body: %d 个鞋顶点在身体内，最深 %.1f mm"
                   % (si["verts"], si["max_mm"]))
    er = read["edge_ratio"]
    if er["over_1_25"] + er["under_0_8"] > TH["edge_out_of_band"]:
        bad.append("shoe_distorted: 边长比出 [0.8,1.25] 的边 %d 条"
                   % (er["over_1_25"] + er["under_0_8"]))
    return {"ok": not bad, "anomalies": bad, "thresholds": dict(TH)}


def round_floats(obj, nd=6):
    if isinstance(obj, float):
        return round(obj, nd)
    if isinstance(obj, dict):
        return {k: round_floats(v, nd) for k, v in obj.items()}
    if isinstance(obj, list):
        return [round_floats(v, nd) for v in obj]
    return obj


# --------------------------------------------------------------------------- 渲染


def render_views(shoe, shoe_V, body, body_V, a, out_dir, tag):
    from mw.preview import fit as pf
    bodyd = {"V": body_V, "T": body["T"], "posed": None}
    fitd = {"V": shoe_V, "T": shoe["T"], "tri_mat": shoe["tri_mat"], "mats": shoe["mats"],
            "uv": shoe["uv"], "weights4": None, "path": shoe["path"],
            "cull": (shoe.get("material") or {}).get("cull")}
    pngs = []
    for view in [v for v in a.views.split(",") if v]:
        png = os.path.join(out_dir, "%s_%s_%s.png" % (tag, a.mode, view))
        try:
            info = pf.render_fit(fitd, bodyd, view, a.mode, png, str(a.size), a.center, a.dist)
        except Exception as exc:                                # noqa: BLE001
            print("UNRULEABLE %s %s: %s: %s" % (a.mode, view, type(exc).__name__, exc))
            continue
        pngs.append({"view": view, "png": os.path.abspath(png), "bbox": info.get("bbox"),
                     "pixels": info.get("pixels")})
        print("OK %s %s -> %s bbox=%s px=%s" % (a.mode, view, os.path.relpath(png, ROOT),
                                                info.get("bbox"), info.get("pixels")))
    return pngs


def write_json(doc, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(round_floats(doc), fp, ensure_ascii=False, indent=1, sort_keys=False)
        fp.write("\n")
    print("WROTE> %s" % path)


# --------------------------------------------------------------------------- main


def run(a):
    out_dir = os.path.abspath(a.out)
    os.makedirs(out_dir, exist_ok=True)
    tag = a.tag or ("flat" if not (a.height or a.angle or a.toe) else "heel")

    body_path = a.body or first_existing(DEFAULT_BODY)
    skel_path = a.skel or first_existing(DEFAULT_SKEL)
    sk, doc = load_skel(skel_path)
    body = load_body(body_path)
    foot_mask = foot_region(body, doc)

    if a.body_only:
        return run_body_only(a, sk, doc, body, foot_mask, out_dir, tag)

    inputs = [k for k in ("bundle", "fit") if getattr(a, k)]
    if len(inputs) != 1:
        raise InputError("--bundle 与 --fit 二选一（现在给了 %s）" % (",".join(inputs) or "无"))
    if a.bundle:
        cache = a.cache or os.path.join(out_dir, "decode")
        os.makedirs(cache, exist_ok=True)
        shoe = shoe_from_bundle(a.bundle, cache, a.mesh, a.prefab, a.min_verts)
        src = {"source": "bundle", "bundle": shoe["bundle"],
               "mesh": shoe.get("mesh") or shoe["name"], "slot": shoe.get("slot")}
    else:
        shoe = shoe_from_fit(a.fit)
        src = {"source": "fit", "fit": shoe["path"], "mesh": shoe.get("name") or ""}
    if shoe["W"] is None and not shoe["weights4"]:
        raise InputError("鞋件没有蒙皮权重")
    if shoe["W"] is not None:
        if not a.fit_bones:
            raise InputError("geom_dump 的 npz 用骨序存权重，需要 --fit-bones <该网格的 "
                             "skel_dump.json>（或用带 weights4 的 fit json）")
        fb = json.load(open(a.fit_bones, encoding="utf-8"))
        if not fb.get("bones"):
            raise InputError("%s 不是 skel_dump 的骨架 json（缺 bones）" % a.fit_bones)
        shoe["bone_names"] = fb["bones"]
    else:
        shoe["bone_names"] = doc["bones"]
    sk, merged = ensure_bones(sk, doc, shoe, a.bundle,
                              a.cache or os.path.join(out_dir, "decode"), skel_path)

    # 静置态：外表面身份 / 参照边长 / 参照包围盒（一次算定，各姿态共用）
    sk.set_heel(0.0, 0.0, 0.0)
    V_rest = skin_shoe(sk, shoe)
    Vb_rest = sk.skin_indexed(body["V"], body["W"], body["I"], doc["bones"])
    outer = outer_surface(V_rest, shoe["T"], Vb_rest, body["T"])
    keep = outer & ~rim_triangles(shoe["T"], 1)
    edges = edges_of(shoe["T"])
    rest_len = np.linalg.norm(V_rest[edges[:, 0]] - V_rest[edges[:, 1]], axis=1)
    rest_center = (V_rest.min(axis=0) + V_rest.max(axis=0)) / 2.0
    rest_read = measure(V_rest, shoe["T"], Vb_rest, body["T"], foot_mask, keep, rest_len,
                        edges, rest_center, ankle_world_y(sk))

    # 摆姿
    sk.set_heel(a.height, a.angle, a.toe)
    Vp = skin_shoe(sk, shoe)
    Vb = sk.skin_indexed(body["V"], body["W"], body["I"], doc["bones"])
    read = measure(Vp, shoe["T"], Vb, body["T"], foot_mask, keep, rest_len, edges, rest_center,
                   ankle_world_y(sk))
    vd = verdict(read)

    npz = os.path.join(out_dir, "%s_pose.npz" % tag)
    extra = {"tri_mat": shoe["tri_mat"], "mats": np.array(shoe["mats"], dtype=str)}
    if shoe["uv"] is not None and len(shoe["uv"]) == len(Vp):
        extra["uv0"] = shoe["uv"]
    hm.save_npz(npz, Vp, shoe["T"], N=hm.vertex_normals(Vp, shoe["T"]),
                name=shoe.get("name") or "", **extra)
    body_npz = os.path.join(out_dir, "%s_body_posed.npz" % tag)
    hm.save_npz(body_npz, Vb, body["T"], UV=body["UV"], N=body["N"], W=body["W"], I=body["I"],
                name=str(body.get("name") or "body"))

    pngs = [] if a.no_render else render_views(shoe, Vp, body, Vb, a, out_dir, tag)

    readings = os.path.abspath(a.json or os.path.join(out_dir, "readings.json"))
    doc_out = {
        "tool": "heel_pose", "version": 1,
        "generatedAt": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "state": {"tag": tag, "height_m": float(a.height), "angle_deg": float(a.angle),
                  "toe_deg": float(a.toe)},
        "input": dict(src, skel=os.path.abspath(skel_path), body=os.path.abspath(body_path),
                      shoe_verts=int(len(shoe["V"])), shoe_tris=int(len(shoe["T"])),
                      foot_verts=int(foot_mask.sum()), skel_merge=merged,
                      outer_tris=int(outer.sum()), foot_surface_tris=int(keep.sum())),
        "camera": {"center": [float(v) for v in a.center], "dist": float(a.dist),
                   "size": int(a.size), "views": [v for v in a.views.split(",") if v]},
        "readings": read, "rest": rest_read, "verdict": vd,
        "outputs": {"npz": npz, "body_npz": body_npz, "png": pngs, "readings": readings},
    }
    write_json(doc_out, readings)
    print_readings(read, vd)
    return 0 if vd["ok"] else 1


def run_body_only(a, sk, doc, body, foot_mask, out_dir, tag):
    """不穿鞋：只回答「抬 height + 转脚之后脚还落不落地」。"""
    sk.set_heel(0.0, 0.0, 0.0)
    Vb_rest = sk.skin_indexed(body["V"], body["W"], body["I"], doc["bones"])
    sk.set_heel(a.height, a.angle, a.toe)
    Vb = sk.skin_indexed(body["V"], body["W"], body["I"], doc["bones"])
    sel = foot_mask if foot_mask.any() else np.ones(len(Vb), bool)
    read = {"sole_min_y": float(Vb[sel][:, 1].min()),
            "body_min_y": float(Vb[:, 1].min()),
            "foot_verts": int(foot_mask.sum()),
            "rest_sole_min_y": float(Vb_rest[sel][:, 1].min())}
    sole_mm = read["sole_min_y"] * 1000.0
    bad = [] if abs(sole_mm) <= TH["foot_sole_mm"] else [
        "sole_not_grounded: 脚最低点 %+.1f mm（目标 0 ± %.0f mm）"
        % (sole_mm, TH["foot_sole_mm"])]
    vd = {"ok": not bad, "anomalies": bad, "thresholds": dict(TH)}
    body_npz = os.path.join(out_dir, "%s_body_posed.npz" % tag)
    hm.save_npz(body_npz, Vb, body["T"], UV=body["UV"], N=body["N"], W=body["W"], I=body["I"],
                name=str(body.get("name") or "body"))
    readings = os.path.abspath(a.json or os.path.join(out_dir, "readings.json"))
    doc_out = {
        "tool": "heel_pose", "version": 1,
        "generatedAt": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "state": {"tag": tag, "height_m": float(a.height), "angle_deg": float(a.angle),
                  "toe_deg": float(a.toe)},
        "input": {"source": "body-only",
                  "body": os.path.abspath(a.body or first_existing(DEFAULT_BODY)),
                  "skel": os.path.abspath(a.skel or first_existing(DEFAULT_SKEL)),
                  "shoe": None, "foot_verts": int(foot_mask.sum())},
        "readings": read, "verdict": vd,
        "outputs": {"body_npz": body_npz, "png": [], "readings": readings},
    }
    write_json(doc_out, readings)
    print("SOLE> 脚最低点 y %+.4f m（%+.1f mm，目标 0 ± %.0f mm），静置 %+.4f m"
          % (read["sole_min_y"], sole_mm, TH["foot_sole_mm"], read["rest_sole_min_y"]))
    for msg in vd["anomalies"]:
        print("ANOMALY> " + msg)
    print("VERDICT> %s" % ("OK" if vd["ok"] else "ANOMALY"))
    return 0 if vd["ok"] else 1


def print_readings(read, vd):
    sole_mm = read["sole_min_y"] * 1000.0
    si, fo, er, lf = read["shoe_inside_body"], read["foot_out"], read["edge_ratio"], read["lift"]
    print("SOLE> y %+.4f m（%+.1f mm，目标 0 ± %.0f mm）"
          % (read["sole_min_y"], sole_mm, TH["sole_mm"]))
    print("SINK> 鞋外表面顶点在身体内 %d/%d，最深 %.1f mm，p95 %.1f mm"
          % (si["verts"], si["total"], si["max_mm"], si["p95_mm"]))
    print("OUT > 脚顶点在鞋面外 %d/%d，最深 %.1f mm" % (fo["verts"], fo["total"], fo["max_mm"]))
    print("EDGE> >1.25 %d 条，<0.8 %d 条（共 %d），min %.3f max %.3f"
          % (er["over_1_25"], er["under_0_8"], er["edges"], er["min"], er["max"]))
    print("LIFT> 包围盒中心 (%.4f, %.4f, %.4f) = %.1f mm"
          % (lf["dx"], lf["dy"], lf["dz"], lf["m"] * 1000.0))
    co = read.get("collar")
    if co:
        print("COLLAR> 鞋帮口沿高出鞋底 %.1f mm，踝关节高出鞋底 %.1f mm，口沿高出踝关节 %+.1f mm"
              % (co["rim_mm"], co["ankle_mm"], co["over_ankle_mm"]))
    for msg in vd["anomalies"]:
        print("ANOMALY> " + msg)
    print("VERDICT> %s" % ("OK" if vd["ok"] else "ANOMALY"))


def build_parser():
    ap = argparse.ArgumentParser(
        prog="heel_pose", description="HC 高跟鞋插件的摆脚语义 -> 读数 + 图（离线，不启动游戏）")
    ap.add_argument("--bundle", help="鞋/服装包（现场解码，走 cloth_verify.dump_bundle）")
    ap.add_argument("--fit", help="fit json（带 weights4）或 geom_dump 的 npz（配 --fit-bones）")
    ap.add_argument("--fit-bones", dest="fit_bones",
                    help="--fit 给 npz 时，该网格自己的 skel_dump.json（bone_indices 的骨序）")
    ap.add_argument("--mesh", help="--bundle 时按网格/渲染器名点名（子串匹配）")
    ap.add_argument("--prefab", help="--bundle 时只解码该名字的 SMR（子串匹配，提速用）")
    ap.add_argument("--min-verts", dest="min_verts", type=int, default=200)
    ap.add_argument("--height", type=float, default=0.0, help="cf_n_height.localPosition.y（m）")
    ap.add_argument("--angle", type=float, default=0.0, help="cf_j_foot_L/R 局部 X 旋转（度）")
    ap.add_argument("--toe", type=float, default=0.0, help="cf_j_toes_L/R 局部 X 旋转（度）")
    ap.add_argument("--body", help="素体 npz（默认 work/verify、work/geom 的 body.npz）")
    ap.add_argument("--skel", help="骨架 json（默认 work/verify、work/geom 的 body_skel.json）")
    ap.add_argument("--body-only", dest="body_only", action="store_true",
                    help="不穿鞋：只报脚最低点（验证抬 height 后脚仍落地）")
    ap.add_argument("--out", required=True, help="输出目录（npz / PNG / readings.json）")
    ap.add_argument("--tag", help="输出文件名前缀（默认按参数取 flat / heel）")
    ap.add_argument("--views", default=DEFAULT_VIEWS,
                    help="视角，逗号分隔（默认 %s；feet 是足部近景）" % DEFAULT_VIEWS)
    ap.add_argument("--size", type=int, default=900, help="画布边长（默认 900）")
    ap.add_argument("--center", help="机位中心 x,y,z（默认 0,0.35,0：腿以下，脚在画面里）")
    ap.add_argument("--dist", type=float, default=1.6, help="机位距离（m，默认 1.6）")
    ap.add_argument("--mode", default="game",
                    help="出图模式（game / texture / flat / heat / nofill）；默认 game = 游戏口径"
                         "（单 z-buffer、按材质 _Cull、无 BodyMask），即实机看到的样子")
    ap.add_argument("--json", help="读数 json 落盘路径（默认 <out>/readings.json）")
    ap.add_argument("--cache", help="--bundle 的解码缓存目录（默认 <out>/decode）")
    ap.add_argument("--no-render", dest="no_render", action="store_true", help="只出读数不出图")
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    if a.center:
        try:
            a.center = [float(v) for v in str(a.center).split(",")]
        except ValueError:
            print("INPUT ERROR> --center 要 x,y,z（收到 %r）" % a.center, file=sys.stderr)
            return 3
        if len(a.center) != 3:
            print("INPUT ERROR> --center 要三个数（收到 %r）" % a.center, file=sys.stderr)
            return 3
    else:
        a.center = [0.0, 0.35, 0.0]
    try:
        return run(a)
    except InputError as e:
        print("INPUT ERROR> %s" % e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())