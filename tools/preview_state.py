# -*- coding: utf-8 -*-
"""B6 集成：把 `face_state` 的默认态（B2 脸型骨 TRS + B3 表情通道）接到 `hc_preview face` 的出图路径。

分工（判包不判施加态）：出图吃这里重解的**施加后快照**，门禁判决吃 `hc_preview` 已解码的**原始包
快照**。本模块只做"重解 + 读数 + 两态差"，不碰判档（检查规则与阈值全在 `preview_face.report`），
也不重复实现施加算法（常量表与施加都在 `tools/face_state.py`）。
"""
import os

import numpy as np

import preview_snapshot as ps


def applied_snapshot(a, snap, site, out_dir):
    """原始包快照 -> (施加后快照路径, 施加读数)。贴图与材质目录沿用原始快照那份，不重复转储。

    施加钩子按 `face_state` 的默认常量：脸型 `curve25` 按 rest 锚定取中性帧（默认态=rest，
    盲取 f12 会引入耳/眼假形变）、表情通道权重 100。
    """
    import face_state as fs
    from preview_decode import export_bundle

    bundle = (snap.data.get("source") or {}).get("bundle") or a.bundle
    if not bundle or not os.path.isfile(bundle):
        raise ps.InputError("--state applied 要按包重解施加态，包读不到：%s"
                            "（用 --bundle 输入，或 --state rest）" % (bundle or "无"))
    prefab = a.prefab or (snap.data.get("source") or {}).get("prefab") or site.get("prefab")
    host = ps.open_host(bundle)                    # 快照输入下 NO_BUNDLE 会在这里挡住
    report = {"prefab": prefab, "defaultNeutral": "rest-anchored", "weight": 100,
              "map": os.path.relpath(fs.DEFAULT_MAP, ps.ROOT).replace("\\", "/"),
              "fbs": os.path.relpath(fs.DEFAULT_FBS, ps.ROOT).replace("\\", "/")}
    bones, driven_from, note = fs.load_driven(fs.DEFAULT_MAP, host.graph)
    if bones is None:
        report["shape"], report["shapeNote"] = "unmapped", note
        bones = []
    else:
        report["shape"] = "applied" if bones else "no_bone_in_hierarchy"
        report["drivenFrom"], report["drivenCount"] = driven_from, len(bones)
    expr = fs.load_expression(fs.DEFAULT_FBS)
    report["exprChannels"] = {m: [c[0] for c in lst] for m, lst in expr.items()}

    stem = os.path.splitext(os.path.basename(snap.path))[0]
    app_path = os.path.join(out_dir, "%s_applied.json" % stem)
    export_bundle(bundle, app_path, site, prefab=prefab, game=a.game,
                  state=fs.make_state(bones, expr, report),
                  tex_dir=os.path.splitext(snap.path)[0] + ".tex")
    app = ps.load_snapshot(app_path)
    report["skinnedDisp"] = _skinned_disp(snap.data, app, expr, fs)
    return app_path, report


def _skinned_disp(rest, app, expr, fs):
    """施加后 vs 原始包态的蒙皮顶点位移（`face_state` 同款读数，不另解一份包）。"""
    out = {}
    for mesh in expr:
        p0, p1 = fs._skinned(rest, mesh), fs._skinned(app, mesh)
        if p0 is None or p1 is None or p0.shape != p1.shape:
            continue
        n = np.linalg.norm(p1 - p0, axis=1)
        out[mesh] = {"maxSkinnedDispM": round(float(n.max()), 6),
                     "movedVerts": int((n > 1e-5).sum())}
    return out


def state_diff(gate, app):
    """两态出图读数差（记录用，不参与判决）：头型包围盒、瞳距、逐件可见像素。"""
    def head(doc):
        return (doc.get("geometry") or {}).get("head") or {}

    b0, b1 = head(gate).get("bboxM") or [], head(app).get("bboxM") or []
    i0, i1 = (gate.get("geometry") or {}).get("ipdMm"), (app.get("geometry") or {}).get("ipdMm")
    px_app = {p["name"]: p["visiblePixels"] for p in app.get("parts") or []}
    px = {p["name"]: [p["visiblePixels"], px_app.get(p["name"])]
          for p in gate.get("parts") or [] if px_app.get(p["name"]) != p["visiblePixels"]}
    return {"bboxM": b1,
            "bboxDeltaMm": ([round((x - y) * 1000, 1) for x, y in zip(b1, b0)]
                            if len(b0) == len(b1) == 3 else None),
            "ipdMm": i1,
            "ipdDeltaMm": (round(i1 - i0, 1) if i0 is not None and i1 is not None else None),
            "visiblePixels": px, "level": app.get("level")}
