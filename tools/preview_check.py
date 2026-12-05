# -*- coding: utf-8 -*-
"""`hc_preview check`：一次调试出判决——门禁 / 真值三判据 / 渲染证据 / 缺陷清单。

判据一律复用同源实现，本模块只编排与汇总，不新增判据、不改阈值：
  * 门禁 HARD/REVIEW/PASS  逐行调用 `tools/hc_equiv.py`（`gather` / `check_one` / `cmd_batch` 同路）。
  * 真值三判据            逐件调用 `tools/hcr_iou.py` 的 `check_item`（只读，不改阈值）。
  * 渲染证据              走 T01 的 `preview_render` / `preview_snapshot` 出图，不另写光栅化。

无真值 / 无配对一律 `UNVERIFIABLE`，绝不折算成 `PASS`。

退出码：0 PASS / 1 HARD 或 FAIL / 2 REVIEW 或 UNVERIFIABLE / 3 输入错误。
"""
import datetime
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import hc_equiv as hc                                          # noqa: E402
import hcr_iou as hi                                           # noqa: E402
import preview_render as pr                                    # noqa: E402
import preview_snapshot as ps                                  # noqa: E402
from preview_snapshot import (InputError, NO_BUNDLE,  # noqa: E402
                              Snapshot, site_from_text, site_of_bundle, site_of_snapshot)
from preview_render import Unruleable                           # noqa: E402

SEV = {"PASS": 0, "REVIEW": 1, "UNVERIFIABLE": 1, "HARD": 2, "FAIL": 2}
CHECK_VIEWS = "front,three,left,back"


def rel(p):
    return hc.rel_to_root(p) if p else p


def _rows(rep):
    return [{"name": x.name, "level": x.level, "evidence": list(x.evidence)} for x in rep.rows]


def _parse_hidden(text):
    raw = str(text or "").strip()
    return {"all"} if raw.lower() == "all" else {x.strip() for x in raw.split(",") if x.strip()}


def _count_rows(rows):
    c = {"HARD": 0, "REVIEW": 0, "PASS": 0}
    for r in rows:
        c[r["level"]] = c.get(r["level"], 0) + 1
    return c


# --------------------------------------------------------------------------- 门禁
def gate_bundle(bundle):
    """单包门禁，与 `hc_equiv check --bundle` 同源同路。"""
    scans = hc.gather([bundle])
    if not scans:
        raise InputError("没有可检查的包：%s" % bundle)
    mains = [s for s in scans if not hc.is_list_path(s["path"])]
    if not mains:
        raise InputError("没有可检查的主件包（只有列表包）：%s" % bundle)
    reps = [hc.check_one(b, scans, None, None, None) for b in mains]
    rows, lines = [], []
    for rep in reps:
        rows += _rows(rep)
        lines += [x.line() for x in rep.rows]
    level = max((r.level() for r in reps), key=lambda x: hc.RANK[x])
    return {"mode": "bundle", "level": level, "counts": _count_rows(rows),
            "lines": lines, "evidence": rows, "packages": None}


def gate_roots(roots):
    """整目录逐包门禁，与 `hc_equiv batch --root ...` 同源同路。"""
    scans = hc.gather(list(roots))
    if not scans:
        raise InputError("扫描不到任何包：%s" % ", ".join(roots))
    by_ab = {(s["ab"] or {}).get("m_AssetBundleName") or "": s for s in scans}
    rows_by_ab, reps = {}, []
    for s in scans:
        if not hc.is_list_path(s["path"]):
            continue
        rep = hc.Report(s["path"])
        hc.check_identity(rep, s, scans)
        hc.check_container(rep, s)
        hc.check_assets(rep, s)
        for r in hc.check_list_bundle(rep, s, by_ab):
            rows_by_ab.setdefault(r.get("MainAB"), []).append(r)
            hc.check_list_row(rep, r, by_ab, s)
        reps.append(rep)
    for s in scans:
        if hc.is_list_path(s["path"]):
            continue
        rows = rows_by_ab.get((s["ab"] or {}).get("m_AssetBundleName") or "") or []
        lr = rows[0] if len(rows) == 1 else None
        rep = hc.check_one(s, scans, lr, None, True)
        if not rows:
            rep.review("list.row", "整套里没有唯一指向本包的列表行")
        elif len(rows) > 1:
            rep.review("list.row", "有 %d 条列表行指向本包" % len(rows))
        reps.append(rep)
    for rep in reps:
        uns = rep.unsupported()
        if uns:
            rep.hard("gate.selfCheck", "上述 %d 条 PASS 没有 data-equal/runtime 依据" % len(uns))
    level = max((r.level() for r in reps), key=lambda x: hc.RANK[x]) if reps else hc.REVIEW
    counts = {"HARD": 0, "REVIEW": 0, "PASS": 0}
    packages, lines, allrows = [], [], []
    for rep in reps:
        lv = rep.level()
        counts[lv] = counts.get(lv, 0) + 1
        c = rep.counts()
        packages.append({"bundle": rel(rep.bundle), "level": lv,
                         "counts": c, "evidence": _rows(rep)})
        allrows += [{"bundle": rel(rep.bundle), **r} for r in _rows(rep)]
        lines.append("%-7s %-64s H=%d R=%d P=%d"
                     % (lv, rel(rep.bundle), c[hc.HARD], c[hc.REVIEW], c[hc.PASS]))
    return {"mode": "roots", "level": level, "counts": counts, "lines": lines,
            "evidence": allrows, "packages": packages}


# --------------------------------------------------------------------------- 真值三判据
def truth_block(truth, kernel, hidden, out_dir, sample=None):
    """按 C4 §4.1 三判据出读数：逐件调用 `hcr_iou.check_item`（只读，不改阈值）。"""
    if not truth or not kernel:
        return {"result": "UNVERIFIABLE",
                "reason": "未给 --truth/--kernel：无运行时真值可对表，三判据不可判",
                "criteria": {}, "readings": [], "items": []}
    troot, kroot = os.path.abspath(truth), os.path.abspath(kernel)
    on, off = os.path.join(troot, "on"), os.path.join(troot, "off")
    ids = set()
    for d in (on, off):
        if os.path.isdir(d):
            ids |= {os.path.splitext(n)[0] for n in os.listdir(d) if n.endswith(".json")}
    ids = sorted(ids)
    if sample:
        scoped = [i for i in ids if i == sample] or ids
        ids = scoped
    if not ids:
        return {"result": "UNVERIFIABLE",
                "reason": "无真值：%s 与 %s 下都没有 <id>.json" % (rel(on), rel(off)),
                "criteria": {}, "readings": [], "items": []}
    args = types.SimpleNamespace(truth=troot, kernel=kroot,
                                 out=os.path.join(os.path.abspath(out_dir), "truth"),
                                 threshold=hi.DIFF_THRESHOLD, views="front", cull="back",
                                 bones=os.path.join(ROOT, "work", "view", "snap"),
                                 allow_hidden_body=_parse_hidden(hidden), game=hc.DEFAULT_GAME)
    os.makedirs(args.out, exist_ok=True)
    items, readings = [], []
    for iid in ids:
        rec = hi.check_item(troot, kroot, iid, args)
        items.append(rec)
        readings.append(_reading(rec))
    per = {"position": [], "shape": [], "texture": []}
    for r in readings:
        for k in per:
            per[k].append(r["criteria"][k])
    crit = {k: _agg([s for s in per[k]]) for k in per}
    result = ("FAIL" if any(r["status"] == "FAIL" for r in readings) else
              "UNVERIFIABLE" if any(r["status"] == "UNVERIFIABLE" for r in readings) else "PASS")
    return {"result": result, "criteria": crit, "readings": readings, "items": items,
            "sources": {"truth": rel(troot), "kernel": rel(kroot), "items": ids},
            "reason": None}


def _agg(statuses):
    if "FAIL" in statuses:
        return "FAIL"
    if "UNVERIFIABLE" in statuses:
        return "UNVERIFIABLE"
    return "PASS"


def _reading(rec):
    crit = rec.get("criteria") or {}
    pos = rec.get("position") or (rec.get("raw") or {}).get("position") or {}
    shp = rec.get("shape") or (rec.get("raw") or {}).get("shape") or {}
    col = ((crit.get("texture") or {}).get("color") or {})
    def _st(key):
        return (crit.get(key) or {}).get("status", "UNVERIFIABLE")
    return {"id": rec.get("id"), "status": rec.get("status", "UNVERIFIABLE"),
            "criteria": {"position": _st("position"), "shape": _st("shape"),
                         "texture": _st("texture")},
            "position": {"dxPx": pos.get("dxPx"), "dyPx": pos.get("dyPx"),
                         "sizeRatio": pos.get("sizeRatio")},
            "shape": {"iouStroke": shp.get("iouStroke"), "edgeP95Px": shp.get("edgeP95Px"),
                      "mismatchPx": shp.get("mismatchPx")},
            "texture": {"chromaRms": col.get("value"), "pixels": col.get("pixels")}}


# --------------------------------------------------------------------------- 渲染证据
def renders(bundle, snapshot, site, out_dir, views, mode, size):
    """走 T01 的 render 路径出证据图；出不了的件如实跳过。"""
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    NO_BUNDLE[0] = bool(snapshot) and not bundle
    try:
        if bundle:
            return _renders_bundle(bundle, site, out_dir, views, mode, size)
        return _renders_snapshot(snapshot, site, out_dir, views, mode, size)
    finally:
        NO_BUNDLE[0] = False


def _resolve_site(bundle, snapshot, site):
    if site:
        got = site_from_text(site)
        if got is None:
            raise InputError("未知部位 %r" % site)
        return got
    if bundle:
        return site_of_bundle(bundle)
    return site_of_snapshot(os.path.abspath(snapshot))


def _do_render(snap, site, base, out_dir, views, mode, size):
    recs = []
    for view in views:
        png = os.path.join(out_dir, "evidence_%s_%s.png" % (site["id"], view))
        try:
            info = pr.render_view(snap, site, view, mode, "back", False, png, size, base=base,
                                  refs_dir=ps.REFERENCE_DIR)
        except (Unruleable, SystemExit, Exception):            # noqa: BLE001 - 证据图尽力而为
            continue
        if info.get("png") and os.path.isfile(info["png"]):
            recs.append({"png": rel(info["png"]), "abs": info["png"], "site": site["id"],
                         "view": view, "mode": mode, "bbox": info.get("bbox"),
                         "pixels": info.get("pixels")})
    return recs


def _renders_bundle(bundle, site_arg, out_dir, views, mode, size):
    site = _resolve_site(bundle, None, site_arg)
    if site is None:
        return []
    snap_path = os.path.join(out_dir, "%s.json" % os.path.splitext(os.path.basename(bundle))[0])
    try:
        from preview_decode import export_bundle
        export_bundle(bundle, snap_path, site)
    except (InputError, SystemExit, Exception):                # noqa: BLE001 - 解码不出图不算门禁失败
        return []
    base, _frames = ps.load_frames(site, None, None, build=False)
    snap = Snapshot(snap_path)
    return _do_render(snap, site, base, out_dir, views, mode, size)


def _renders_snapshot(snapshot, site_arg, out_dir, views, mode, size):
    path = os.path.abspath(snapshot)
    if not os.path.isfile(path):
        raise InputError("快照不存在：%s" % snapshot)
    site = _resolve_site(None, path, site_arg)
    if site is None:
        return []
    base, _frames = ps.load_frames(site, None, None, build=False)
    snap = Snapshot(path)
    return _do_render(snap, site, base, out_dir, views, mode, size)


# --------------------------------------------------------------------------- 缺陷清单
def defects(gate, truth, renders_recs):
    anchor = None
    if renders_recs:
        r = renders_recs[0]
        anchor = {"site": r["site"], "view": r["view"], "mode": r["mode"], "png": r["png"]}
    out = []
    for row in gate["evidence"]:
        if row["level"] not in ("HARD", "REVIEW"):
            continue
        d = {"level": row["level"], "rule": row["name"], "evidence": row["evidence"],
             "view": anchor}
        if "bundle" in row:
            d["bundle"] = row["bundle"]
        out.append(d)
    for rec in truth.get("readings") or []:
        crit = truth.get("criteria") or {}
        for key in ("position", "shape", "texture"):
            if crit.get(key) == "FAIL":
                out.append({"level": "FAIL", "rule": "truth.%s" % key, "item": rec["id"],
                            "evidence": [json.dumps(rec[key], ensure_ascii=False)],
                            "view": anchor})
    return out


# --------------------------------------------------------------------------- 组织
def _validate(a):
    kinds = [k for k in ("bundle", "snapshot", "root") if getattr(a, k)]
    if len(kinds) != 1:
        raise InputError("check 需要且只需要一种输入（--bundle / --snapshot / --root）；"
                         "现在给了 %s" % (",".join(kinds) or "无"))
    if a.bundle and not os.path.isfile(a.bundle):
        raise InputError("包不存在：%s" % a.bundle)
    if a.snapshot and not os.path.isfile(a.snapshot):
        raise InputError("快照不存在：%s" % a.snapshot)
    if bool(a.truth) != bool(a.kernel):
        raise InputError("--truth 与 --kernel 必须同时给出（缺一即无真值配对）")
    if not a.out:
        raise InputError("--out 必填（debug.json 与证据图的目录）")
    for m in ([a.mode] if a.mode else ["texture"]):
        if m not in ps.MODES:
            raise InputError("未知模式 %r（可选 %s）" % (m, ",".join(ps.MODES)))
    return kinds[0]


def run_check(a):
    kind = _validate(a)
    out_dir = os.path.abspath(a.out)
    os.makedirs(out_dir, exist_ok=True)
    views = [v for v in str(a.views or CHECK_VIEWS).split(",") if v.strip()] or ["front"]

    if kind == "bundle":
        gate = gate_bundle(a.bundle)
        sample = None
        inputs = {"bundle": os.path.abspath(a.bundle)}
    elif kind == "root":
        gate = gate_roots(a.root)
        sample = None
        inputs = {"roots": [os.path.abspath(r) for r in a.root]}
    else:
        gate = {"mode": "snapshot", "level": "PASS",
                "counts": {"HARD": 0, "REVIEW": 0, "PASS": 0}, "lines": [], "evidence": [],
                "packages": None,
                "note": "快照输入不是 .unity3d 主件包，门禁不适用（只出真值三判据）"}
        sample = _sample_of(a.snapshot)
        inputs = {"snapshot": os.path.abspath(a.snapshot)}

    truth = truth_block(a.truth, a.kernel, a.allow_hidden_body, out_dir, sample)
    if kind == "root":
        renders_recs = []                         # 整目录逐包渲染成本高，证据图只留给单包/快照
    else:
        renders_recs = renders(a.bundle, a.snapshot, a.site, out_dir, views, a.mode or "texture",
                               a.size)

    dfx = defects(gate, truth, renders_recs)
    code = _exit_code(gate, truth)
    doc = {"tool": "hc_preview check",
           "generatedAt": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
           "input": inputs, "gate": gate, "truth": truth,
           "renders": [{k: v for k, v in r.items() if k != "abs"} for r in renders_recs],
           "defects": dfx, "exit": code}
    if gate.get("packages") is not None:
        doc["packages"] = gate["packages"]
    pr.write_json(doc, os.path.join(out_dir, "debug.json"))
    _print(gate, truth, renders_recs, dfx, code, out_dir)
    return code


def _sample_of(snapshot):
    try:
        src = (json.load(open(os.path.abspath(snapshot), encoding="utf-8")).get("source") or {})
    except (OSError, ValueError):
        return None
    return str(src.get("sample")) if src.get("sample") is not None else None


def _exit_code(gate, truth):
    if gate["level"] == hc.HARD or truth["result"] == "FAIL":
        return 1
    if gate["level"] == hc.REVIEW or truth["result"] == "UNVERIFIABLE":
        return 2
    return 0


def _print(gate, truth, renders_recs, dfx, code, out_dir):
    c = gate["counts"]
    print("=== hc_preview check (%s) -> %s" % (gate["mode"], rel(out_dir)))
    print("GATE   %-6s HARD=%d REVIEW=%d PASS=%d" % (gate["level"], c["HARD"], c["REVIEW"], c["PASS"]))
    print("TRUTH  %-6s %s" % (truth["result"],
          truth.get("reason") or "criteria=%s" % truth.get("criteria")))
    print("RENDERS %d  DEFECTS %d" % (len(renders_recs), len(dfx)))
    print("EXIT %d" % code)
