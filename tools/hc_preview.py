# -*- coding: utf-8 -*-
"""HC 预览调试器：`render` 一条命令出图，`check` 一次调试出判决。

    python tools/hc_preview.py render --bundle <unity3d> --views front,back,left,three --out <dir>
    python tools/hc_preview.py render --snapshot <snap.json> --views front --out <dir>
    python tools/hc_preview.py render --fit <fit.json|npz> --body <body.npz> --mode heat --out <dir>

    python tools/hc_preview.py check --bundle <unity3d> --out <dir>
    python tools/hc_preview.py check --snapshot work/kernel/truth-22.json --truth work/probe \\
        --kernel work/kernel --allow-hidden-body 1,22 --out <dir>
    python tools/hc_preview.py check --root dist/Sparkle_Cloth --root dist/Sparkle_Hair --out <dir>

    python tools/hc_preview.py face --bundle <unity3d> --views front --out <dir>
    python tools/hc_preview.py face --bundle <unity3d> --views front --camera <真值json> --out <dir>

`render`：每种输入都走同一颗光栅（`tools/preview_render.py`）：六类部位、四种模式（texture / flat /
heat / nofill）、默认三视图（front / left / back）、真值机位 `--camera`、近景视角（waist / neck / hem / feet）。
每张 PNG 配同名 sidecar（`.json`），目录里再落一份 `preview.json` 汇总 `runs[]` 与
`unruleable[]`。出不了图（缺 uv0、缺贴图、看不见参照面）只记原因，不落占位色图。

`check`（`tools/preview_check.py`）：对单包 / 快照 / 整目录，一次给出与 `hc_equiv` 同源的
HARD/REVIEW/PASS 逐行证据、有真值时按 C4 §4.1 的三判据读数、可锚定到渲染图的缺陷清单，写
`debug.json`。无真值 / 无配对一律 `UNVERIFIABLE`，不折算 `PASS`。

`face`（`tools/preview_face.py` + `tools/preview_state.py`）：出图态 `--state applied|rest`（头包默认
`applied` = `face_state` 施加 B2 脸型骨 + B3 表情后的快照）。**门禁判决恒读原始包快照**（判包不判
施加态），两态判档一致；`face.json` 记 `state` 与 `faceState` 施加读数、逐视角 `applied` 两态出图差。
`--camera <真值json>`：合成投影改用真值相机（口径同 render 的 `preview_render.truth_camera`，透视
`P·V`；复用 render 相机代码，不另写投影）——仅支持单视图，多视图报只支持单视图或逐视图同名 cam 文件。

退出码：render 0 = 至少出一张图 / 3 = 输入错误 / 4 = 全部 UNRULEABLE；
check 0 PASS / 1 HARD 或 FAIL / 2 REVIEW 或 UNVERIFIABLE / 3 输入错误。
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import preview_fit as pf                                         # noqa: E402
import preview_render as pr                                      # noqa: E402
import preview_snapshot as ps                                    # noqa: E402
from preview_render import Unruleable, parse_color                # noqa: E402
from preview_snapshot import (BUNDLE_READS, MODES, NO_BUNDLE, SITE, Snapshot,  # noqa: E402
                             InputError, site_from_text, site_of_bundle, site_of_snapshot)


def parse_views(text, names):
    out = []
    for v in str(text or "").split(","):
        v = v.strip()
        if not v:
            continue
        if v == "all":
            out.extend(n for n in names if n not in out)
            continue
        if v not in names:
            raise InputError("未知视角 %r（可选 %s）" % (v, ",".join(names)))
        out.append(v)
    if not out:
        raise InputError("--views 为空")
    return out


def apply_runtime(snap, path):
    """运行时快照（`hcr runtime` 的 json）覆盖静态顶点 / 节点矩阵：按网格名 + 节点尾名匹配。"""
    if not os.path.isfile(path):
        raise InputError("runtime json 不存在：%s" % path)
    doc = json.load(open(path, encoding="utf-8"))
    by_name = {}
    for n in doc.get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer") or {}
        if r.get("sharedMesh"):
            by_name.setdefault(r["sharedMesh"], []).append((n, r))
    hits = 0
    for n in snap.data.get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer")
        if not r:
            continue
        cands = by_name.get(r.get("sharedMesh")) or []
        tail = (n.get("path") or "").rsplit("/", 1)[-1]
        pick = next((c for c in cands if (c[0].get("path") or "").rsplit("/", 1)[-1] == tail),
                    cands[0] if len(cands) == 1 else None)
        if not pick:
            continue
        rn, rr = pick
        sw = rr.get("skinnedVerticesWorld")
        if sw:
            r["skinnedVerticesWorld"] = sw
            r["verticesLocal"] = None
            hits += 1
        elif rn.get("localToWorld"):
            r["localToWorld"] = rn["localToWorld"]
            hits += 1
    return {"nodes": len(by_name), "applied": hits, "file": os.path.abspath(path)}


def truth_cam_for(a, view, W, H):
    if not os.path.isfile(a.camera):
        raise InputError("真值机位 json 不存在：%s" % a.camera)
    try:
        with open(a.camera, encoding="utf-8") as fp:
            doc = json.load(fp)
    except ValueError as e:
        raise InputError("真值机位 json 读不出来：%s（%s）" % (a.camera, e))
    canvas = (W, H)
    if not a.size:
        rend = doc.get("render") or {}
        if rend.get("screenWidth") and rend.get("screenHeight"):
            canvas = (int(rend["screenWidth"]), int(rend["screenHeight"]))
    cam, why = pr.truth_camera(doc, canvas, view)
    if cam is None:
        raise InputError("真值机位不可用：%s（%s）" % (why, a.camera))
    return cam


def write_sidecar(info, out_png, snap_path, site, stamp_text, extra=None):
    data = pr.sidecar(info, snap_path, site, extra)
    data["stamp"] = stamp_text
    path = os.path.splitext(out_png)[0] + ".json"
    pr.write_json(data, path)
    return path


def run_render(a):
    inputs = [k for k in ("bundle", "snapshot", "fit") if getattr(a, k)]
    if len(inputs) != 1:
        raise InputError("render 需要且只需要一种输入（--bundle / --snapshot / --fit+--body）；"
                         "现在给了 %s" % (",".join(inputs) or "无"))
    if inputs[0] == "fit" and not a.body:
        raise InputError("--fit 需要 --body <body.npz>")
    if a.refs and not os.path.isdir(a.refs):
        raise InputError("参照目录不存在：%s（默认 %s）" % (a.refs, ps.REFERENCE_DIR))
    if a.runtime and not os.path.isfile(a.runtime):
        raise InputError("runtime json 不存在：%s" % a.runtime)
    if a.site and site_from_text(a.site) is None:
        raise InputError("未知部位 %r（可选 %s）" % (a.site, ",".join(sorted(SITE))))
    if not a.out:
        raise InputError("--out 必填（图与 sidecar、preview.json 的目录）")
    out_dir = os.path.abspath(a.out)
    os.makedirs(out_dir, exist_ok=True)
    W, H = pr.parse_size(a.size) or (pr.FALLBACK["size"], pr.FALLBACK["size"])
    modes = list(MODES) if a.sweep else [a.mode]
    for m in modes:
        if m not in MODES:
            raise InputError("未知模式 %r（可选 %s）" % (m, ",".join(MODES)))

    runs, unruleable = [], []
    snap_path, site, base, frames, geo, pen = None, None, None, None, None, None
    fit = body = None

    if inputs[0] == "bundle":
        if not os.path.isfile(a.bundle):
            raise InputError("包不存在：%s" % a.bundle)
        site = site_from_text(a.site) or site_of_bundle(a.bundle, a.prefab)
        if site is None:                      # 名字认不出：开包按网格名再认一次
            host = ps.open_host(a.bundle)
            names = [o.read_typetree().get("m_Name") for o in host.env.objects
                     if o.type.name == "Mesh"]
            site = site_of_bundle(a.bundle, a.prefab, names)
        if site is None:
            raise InputError("认不出 %s 属于哪类部位，用 --site 指定（body,head,cloth,shoes,acc,hair）"
                             % os.path.basename(a.bundle))
        snap_path = os.path.join(out_dir, "%s.json" % os.path.splitext(
            os.path.basename(a.bundle))[0])
        NO_BUNDLE[0] = False
        from preview_decode import export_bundle                 # noqa: E402
        export_bundle(a.bundle, snap_path, site, prefab=a.prefab, game=a.game)
        base, frames = ps.load_frames(site, a.refs, a.game, build=a.build_bones)
    elif inputs[0] == "snapshot":
        if not os.path.isfile(a.snapshot):
            raise InputError("快照不存在：%s" % a.snapshot)
        NO_BUNDLE[0] = True
        snap_path = os.path.abspath(a.snapshot)
        site = site_from_text(a.site) or site_of_snapshot(snap_path)
        base, frames = ps.load_frames(site, a.refs, a.game, build=False)
        if not frames.get("framed"):
            print("NOTE> 骨架参照缺失：%s" % frames.get("reason"))
    else:
        site = pf.guess_site(a.fit, a.site)
        snap_path = os.path.abspath(a.fit)
        fit = pf.load_fit(a.fit, a)
        body = pf.load_body(a.body, a.pose, a.fit, a.skel)
        _sd, pen = pf.pen_readings(fit, body)
        print("PREVIEW> pen verts %d / %d  max %.1f mm  median sd %.1f mm"
              % (pen["verts"], pen["total"], pen["maxMm"], pen["medianMm"]))

    snap = None
    if inputs[0] != "fit":
        snap = Snapshot(snap_path)
        if a.runtime:
            if inputs[0] == "bundle":
                raise InputError("--runtime 只对 --snapshot 有效（包输入已含最新几何）")
            geo = apply_runtime(snap, a.runtime)

    names = sorted(pf.FIT_VIEWS) if inputs[0] == "fit" else list(pr.VIEWS)
    views = parse_views(a.views or "front,three,left,back", names)

    for mode in modes:
        for view in views:
            png = os.path.join(out_dir, "%s_%s_%s.png" % (site["id"], mode, view))
            cam = None if inputs[0] == "fit" or not a.camera else truth_cam_for(a, view, W, H)
            try:
                if inputs[0] == "fit":
                    info = pf.render_fit(fit, body, view, mode, png, a.size,
                                         None, a.dist, a.fov, a.tex, a.flat_color_rgb,
                                         a.flat_body_rgb)
                else:
                    info = pr.render_view(snap, site, view, mode, png, a.size,
                                          a.flat_color_rgb, a.flat_body_rgb, base, a.refs, cam,
                                          a.camera)
            except Unruleable as e:
                unruleable.append({"site": site["id"], "view": view, "mode": mode,
                                   "reason": str(e), "png": None})
                print("UNRULEABLE %s %s %s: %s" % (site["id"], mode, view, e))
                continue
            info["snapshot"] = snap_path
            extra = {"input": {inputs[0]: os.path.abspath(getattr(a, inputs[0]))},
                     "bundle": os.path.abspath(a.bundle) if inputs[0] == "bundle" else None,
                     "frames": (frames or {}).get("used"), "pen": info.get("pen"),
                     "runtime": geo, "pose": a.pose}
            side = write_sidecar(info, png, snap_path, site,
                                 pr.stamp(info, site, view, snap_path),
                                 {k: v for k, v in extra.items() if v is not None})
            rec = pr.run_record(info, site)
            rec["sidecar"] = side
            runs.append(rec)
            print("OK %s %s %s -> %s bbox=%s px=%d cam=%s"
                  % (site["id"], mode, view, os.path.relpath(png, ROOT), info["bbox"],
                     info["pixels"], info["cameraSource"]))

    ok = [r for r in runs if r["status"] == "OK"]
    if inputs[0] == "snapshot" and BUNDLE_READS:
        raise InputError("快照模式不应打开任何包，却打开了：%s" % ", ".join(BUNDLE_READS))
    doc = {"tool": "hc_preview render",
           "generatedAt": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
           "input": {k: os.path.abspath(getattr(a, k)) for k in inputs},
           "site": site["id"], "views": views, "modes": modes,
           "size": [W, H], "snapshot": snap_path, "camera": a.camera, "refs": a.refs,
           "bundleReads": list(BUNDLE_READS) if inputs[0] == "bundle" else [],
           "snapshotOnly": inputs[0] == "snapshot", "frames": frames, "runtime": geo,
           "pen": pen, "counts": {"ok": len(ok), "unruleable": len(unruleable)},
           "runs": runs, "unruleable": unruleable}
    pr.write_json(doc, os.path.join(out_dir, "preview.json"))
    print("RENDER> %s ok=%d unruleable=%d -> %s"
          % (site["id"], len(ok), len(unruleable), os.path.relpath(out_dir, ROOT)))
    return 0 if ok else 4


def build_parser():
    ap = argparse.ArgumentParser(prog="hc_preview", description="HC 预览渲染内核")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="包 / 快照 / 旧 fit 输入 -> PNG + sidecar + preview.json")
    r.add_argument("--bundle", help="一个 .unity3d（现场解码成快照再出图）")
    r.add_argument("--snapshot", help="出图快照 json（不打开任何 .unity3d）")
    r.add_argument("--fit", help="旧 previewer 输入：fit json / npz（角色空间）")
    r.add_argument("--body", help="素体 npz（配合 --fit）")
    r.add_argument("--site", help="强制部位（%s，默认自动识别）" % ",".join(sorted(SITE)))
    r.add_argument("--prefab", help="包内 prefab 根名（多个根时指定）")
    r.add_argument("--views", default="front,left,back",
                   help="视角，逗号分隔（默认三视图 front,left,back；可选 %s）" % ",".join(pr.VIEWS))
    r.add_argument("--mode", default="game", help="出图模式（%s；默认 game = 游戏口径）"
                                 % ",".join(MODES))
    r.add_argument("--sweep", action="store_true", help="四种模式各出一遍（× --views）")
    r.add_argument("--camera", help="真值机位 json（work/probe 的 camera 段）")
    r.add_argument("--runtime", help="运行时快照 json（覆盖静态顶点/矩阵）")
    r.add_argument("--size", help="画布：1024 或 1920x1080")
    r.add_argument("--refs", help="参照目录（body.json / bones_body.json）")
    r.add_argument("--out", help="输出目录（work/preview/**）")
    r.add_argument("--flat-color", dest="flat_color", help="样本件平涂色 r,g,b")
    r.add_argument("--flat-body-color", dest="flat_body_color", help="参照件平涂色 r,g,b")
    r.add_argument("--tex", help="旧 fit 输入的贴图 atlas（png）")
    r.add_argument("--pose", help="姿态预设名（需 --skel 的骨架 json）")
    r.add_argument("--skel", help="骨架 json（默认在 work/geom、work/verify 找 body_skel.json）")
    r.add_argument("--align", help="source export 的对齐 json（s/tx/ty/tz）")
    r.add_argument("--dist", type=float, default=None, help="旧 fit 输入的机位距离")
    r.add_argument("--fov", type=float, default=None, help="旧 fit 输入的视场角")
    r.add_argument("--s", type=float, default=1.0)
    r.add_argument("--tx", type=float, default=0.0)
    r.add_argument("--ty", type=float, default=0.241)
    r.add_argument("--tz", type=float, default=0.0)
    r.add_argument("--build-bones", dest="build_bones", action="store_true",
                   help="缺 bones_body.json 时按列表行现场解码一份")
    r.add_argument("--game", default=ps.DEFAULT_GAME, help="游戏根（默认 %s）" % ps.DEFAULT_GAME)
    r.set_defaults(func=run_render)
    c = sub.add_parser("check", help="包 / 快照 / 整目录 -> debug.json（门禁 + 真值三判据 + 证据）")
    c.add_argument("--bundle", help="一个 .unity3d（现场解码出图，门禁走 hc_equiv check 同源）")
    c.add_argument("--snapshot", help="快照 json（不打开任何 .unity3d，配合 --truth 出三判据）")
    c.add_argument("--root", action="append", default=[],
                   help="整目录逐包门禁（可重复，等价 hc_equiv batch）")
    c.add_argument("--truth", help="真值目录（work/probe）：给了才跑三判据，否则 UNVERIFIABLE")
    c.add_argument("--kernel", help="内核快照目录（work/kernel）：与 --truth 同时给")
    c.add_argument("--allow-hidden-body", dest="allow_hidden_body", default="",
                   help="BodyMask 遮挡件 id（逗号分隔或 all），透传给 hcr_iou 三判据")
    c.add_argument("--prefab", help="包内 prefab 根名")
    c.add_argument("--site", help="强制部位（%s）" % ",".join(sorted(SITE)))
    c.add_argument("--views", default="front,three,left,back", help="证据图视角（逗号分隔）")
    c.add_argument("--mode", default="game", help="证据图模式（%s；默认 game = 游戏口径）"
                                 % ",".join(MODES))
    c.add_argument("--size", help="证据图画布：1024 或 1920x1080")
    c.add_argument("--out", help="输出目录（work/preview/**）：写 debug.json + 渲染证据")
    c.set_defaults(func=run_check)
    f = sub.add_parser("face", help="头/脸包 -> 分层合成图 + face.json（面部验收：按包内显隐与游戏颜色槽出图，头部 shader 门禁）")
    f.add_argument("--bundle", help="一个 .unity3d（现场解码成快照再出图）")
    f.add_argument("--snapshot", help="出图快照 json（不打开任何 .unity3d）")
    f.add_argument("--prefab", help="包内 prefab 根名（多个根时指定）")
    f.add_argument("--views", default="front,three,left",
                   help="视角，逗号分隔（默认 front,three,left）")
    f.add_argument("--camera", help="真值机位 json（口径同 render：perspective P·V）；"
                                    "合成投影改用该相机，仅支持单视图")
    f.add_argument("--size", help="画布：1024 或 1920x1080")
    f.add_argument("--out", help="输出目录（face.json + 合成图 + 可选分层图）")
    f.add_argument("--preset", help="面部预设 json（默认内建：眉/睫/眼/眼睑行 0/0/0/1）")
    f.add_argument("--layers", action="store_true", help="另存每件的分层 RGBA 图（--out/layers_<视角>/）")
    f.add_argument("--state", default="applied", choices=("applied", "rest"),
                   help="出图态：applied（默认，按 face_state 施加 B2 脸型骨 + B3 表情）"
                        "/ rest（包内静止态）。门禁判决恒读原始包快照，不随本参数变")
    f.add_argument("--compare", action="append", default=[],
                   help="参照 face_<视角>.json（可重复）：对表头型/瞳距/逐件像素与颜色")
    f.add_argument("--build-bones", dest="build_bones", action="store_true",
                   help="缺 bones_body.json 时按列表行现场解码一份")
    f.add_argument("--refs", help="参照目录（body.json / bones_body.json）")
    f.add_argument("--game", default=ps.DEFAULT_GAME, help="游戏根（默认 %s）" % ps.DEFAULT_GAME)
    f.set_defaults(func=run_face)
    return ap


def run_face(a):
    import preview_face as pf
    import preview_state as pst
    inputs = [k for k in ("bundle", "snapshot") if getattr(a, k)]
    if len(inputs) != 1:
        raise InputError("face 需要且只需要一种输入（--bundle / --snapshot）")
    if a.out is None:
        raise InputError("--out 必填（face.json、合成图与分层图的目录）")
    if a.refs and not os.path.isdir(a.refs):
        raise InputError("参照目录不存在：%s（默认 %s）" % (a.refs, ps.REFERENCE_DIR))
    if a.preset and not os.path.isfile(a.preset):
        raise InputError("预设不存在：%s" % a.preset)
    if not os.path.isdir(a.game):
        raise InputError("游戏根不存在：%s" % a.game)
    out_dir = os.path.abspath(a.out)
    os.makedirs(out_dir, exist_ok=True)
    W, H = pr.parse_size(a.size) or (1024, 1024)
    site = ps.site_from_text("head")
    if inputs[0] == "bundle":
        if not os.path.isfile(a.bundle):
            raise InputError("包不存在：%s" % a.bundle)
        snap_path = os.path.join(out_dir, "%s.json" % os.path.splitext(
            os.path.basename(a.bundle))[0])
        ps.NO_BUNDLE[0] = False
        from preview_decode import export_bundle
        export_bundle(a.bundle, snap_path, site, prefab=a.prefab, game=a.game)
        base, _frames = ps.load_frames(site, a.refs, a.game, build=a.build_bones)
    else:
        if not os.path.isfile(a.snapshot):
            raise InputError("快照不存在：%s" % a.snapshot)
        ps.NO_BUNDLE[0] = True
        snap_path = os.path.abspath(a.snapshot)
        base, _frames = ps.load_frames(site, a.refs, a.game, build=False)
    snap = ps.Snapshot(snap_path)
    preset = pf.preset_of(a.preset)
    res = pf.FaceTextures(a.game or ps.DEFAULT_GAME, out_dir, preset)
    views = parse_views(a.views or "front,three,left", list(pr.VIEWS))
    truthcam = None
    if a.camera:
        if len(views) != 1:
            raise InputError("face --camera 只支持单视图（多视图请逐视图提供同名 cam 文件）")
        truthcam = truth_cam_for(a, views[0], W, H)
    applied = None
    if a.state == "applied":
        app_path, app_report = pst.applied_snapshot(a, snap, site, out_dir)
        applied = {"path": app_path, "snapshot": ps.Snapshot(app_path), "report": app_report}
        disp = app_report.get("skinnedDisp") or {}
        mx = max([d["maxSkinnedDispM"] for d in disp.values()] or [0.0])
        print("STATE> shape=%s driven=%d bonesApplied=%d exprChannels=%d 蒙皮位移 max=%.2f cm -> %s"
              % (app_report["shape"], app_report.get("drivenCount", 0),
                 len(app_report.get("bonesApplied") or []),
                 len(app_report.get("channelsApplied") or []), mx * 100.0,
                 os.path.relpath(app_path, ROOT)))
    runs, level = [], "PASS"
    for view in views:
        png = os.path.join(out_dir, "head_face_%s.png" % view)
        layers_dir = os.path.join(out_dir, "layers_%s" % view) if a.layers else None
        gate_png = png if applied is None else os.path.join(out_dir, "head_face_%s_gate.png" % view)
        out, vis, bufs, layers, cam = pf.render_face(
            snap, site, view, (W, H), gate_png, res, base,
            None if applied is not None else layers_dir, truthcam)
        doc = pf.report(layers, vis, out, cam, view, (W, H),
                        os.path.join(out_dir, "face_%s.json" % view),
                        meta={"preset": preset, "source": os.path.basename(snap_path),
                              "game": a.game, "state": "rest",
                              "hidden": [h for h in snap.hidden if h.get("role") == "sample"]},
                        snap=snap)
        doc["png"] = os.path.abspath(png)
        if applied is not None:
            app_json = os.path.join(out_dir, "face_%s_applied.json" % view)
            app_snap = applied["snapshot"]
            aout, avis, abufs, alayers, acam = pf.render_face(
                app_snap, site, view, (W, H), png, res, base, layers_dir, truthcam)
            adoc = pf.report(alayers, avis, aout, acam, view, (W, H), app_json,
                             meta={"preset": preset,
                                   "source": os.path.basename(applied["path"]),
                                   "game": a.game, "state": "applied",
                                   "hidden": [h for h in app_snap.hidden
                                              if h.get("role") == "sample"]},
                             snap=app_snap)
            adoc["png"] = os.path.abspath(png)
            doc["applied"] = dict({"report": os.path.abspath(app_json)},
                                  **pst.state_diff(doc, adoc))
        runs.append(doc)
        if doc["level"] == "HARD" or (doc["level"] == "REVIEW" and level == "PASS"):
            level = doc["level"]
        print("FACE> %-5s %-7s parts=%d HARD=%d REVIEW=%d（判决=原始包快照）"
              % (view, doc["level"], len(doc["parts"]),
                 sum(1 for c in doc["checks"] if c["level"] == "HARD"),
                 sum(1 for c in doc["checks"] if c["level"] != "HARD")))
        for item in doc["parts"]:
            print("  %-18s %-6s px=%-6d dE=%s tex=%s"
                  % (item["name"], item["source"], item["visiblePixels"],
                     "-" if item["deltaE"] is None else "%.1f" % item["deltaE"],
                     ",".join(t.get("file", "?") for t in item["textures"]) or "-"))
        for check in doc["checks"]:
            print("  [%s] %s" % (check["level"], check["message"]))
        if applied is not None:
            d = doc["applied"]
            print("  STATE> applied bbox=%s Δ=%s mm ipd=%s px变=%s 处"
                  % (d["bboxM"], d["bboxDeltaMm"], d["ipdMm"],
                     d["visiblePixels"] or "无"))
    for path in a.compare:
        if not os.path.isfile(path):
            raise InputError("参照不存在：%s" % path)
    cmp = pf.compare(runs, a.compare) if a.compare else []
    for block in cmp:
        print("CMP> %-5s ref=%s bboxΔ=%s mm ipdΔ=%s mm"
              % (block["view"], os.path.basename(block["reference"]),
                 block["bboxDeltaMm"], block["ipdDeltaMm"]))
        for row in block["parts"]:
            print("  %-18s px=%-6d vs %-6s dRGB=%s"
                  % (row["name"], row["px"], row["refPx"], row.get("dRGB", "-")))
        for check in block["checks"]:
            print("  [%s] %s" % (check["level"], check["message"]))
            if check["level"] == "HARD":
                level = "HARD"
            elif level == "PASS":
                level = "REVIEW"
    summary = {"snapshot": os.path.abspath(snap_path), "state": a.state, "size": [W, H],
               "views": runs, "compare": cmp, "level": level}
    if truthcam is not None:
        summary["camera"] = truthcam.describe()
        summary["cameraSource"] = truthcam.source
        summary["cameraFile"] = os.path.abspath(a.camera)
    if applied is not None:
        summary["appliedSnapshot"] = applied["path"]
        summary["faceState"] = applied["report"]
    pr.write_json(summary, os.path.join(out_dir, "face.json"))
    return 1 if level == "HARD" else (2 if level == "REVIEW" else 0)


def run_check(a):
    import preview_check
    return preview_check.run_check(a)


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    a.flat_color_rgb = parse_color(getattr(a, "flat_color", None))
    a.flat_body_rgb = parse_color(getattr(a, "flat_body_color", None))
    try:
        return a.func(a)
    except ps.BundleForbidden as e:
        print("INPUT ERROR> %s" % e, file=sys.stderr)
        return 3
    except InputError as e:
        print("INPUT ERROR> %s" % e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
