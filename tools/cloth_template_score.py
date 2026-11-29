# -*- coding: utf-8 -*-
"""Score HC clothing bundles as templates for a given Blender garment.

Answers "is this template structurally compatible and close enough in silhouette?" with
numbers instead of eyeballing.  For every prefab root in a bundle it reports

  structure : mesh slots, vertices, bone counts, vertex channels, materials, cloth sim,
              HC-specific nodes (n_in / n_out / n_skout / n_top_b)
  geometry  : after a search over scale + vertical alignment (p_game = s*(x,z,-y)+t),
              distance from every garment vertex to the nearest template vertex,
              p50/p95/max, coverage@2cm / @3cm, and y-range coverage

usage:
  python tools/cloth_template_score.py --garment work/art/garment_top.json \
      --bundle "D:\\game_copy\\HC\\abdata\\chara\\co_top_00.unity3d" \
      --bundle "D:\\game_copy\\HC\\abdata\\chara\\joji\\co_top_00_smock.unity3d" \
      [--prefab-substr p_cf_top] [--json out.json]
"""
import argparse, json, struct, sys

import numpy as np
from scipy.spatial import cKDTree
import UnityPy

FMT_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2,
            10: 4, 11: 4, 12: 4, 13: 4, 14: 4}


def mesh_positions(tree):
    """Vertices of a Mesh typetree (stream 0, position channel)."""
    vd = tree.get("m_VertexData", {})
    n = vd.get("m_VertexCount", 0)
    chans = vd.get("m_Channels", [])
    stride = sum(c.get("dimension", 0) * FMT_SIZE.get(c.get("format", 0), 4)
                 for c in chans if c.get("stream", 0) == 0)
    data = vd.get("m_DataSize", b"")
    if isinstance(data, str):
        data = data.encode("latin-1", "ignore")
    data = bytes(data)
    if n == 0 or stride == 0:
        return np.zeros((0, 3))
    pos = next((c for c in chans if c.get("dimension", 0) and c.get("stream", 0) == 0), None)
    if pos is None:
        return np.zeros((0, 3))
    off = pos.get("offset", 0)
    raw = np.frombuffer(data, dtype=np.uint8, count=n * stride).reshape(n, stride)
    return raw[:, off:off + 12].copy().view(np.float32).reshape(n, 3).astype(float)


def bundle_index(path):
    env = UnityPy.load(path)
    objs = {o.path_id: o for o in env.objects}
    go_name, tr_go, tr_child, tr_father = {}, {}, {}, {}
    for pid, o in objs.items():
        if o.type.name == "GameObject":
            try:
                go_name[pid] = o.read_typetree().get("m_Name")
            except Exception:
                go_name[pid] = "?"
        elif o.type.name == "Transform":
            t = o.read_typetree()
            tr_go[pid] = (t.get("m_GameObject") or {}).get("m_PathID")
            tr_child[pid] = [(c or {}).get("m_PathID") for c in (t.get("m_Children") or [])]
            tr_father[pid] = (t.get("m_Father") or {}).get("m_PathID")
    return env, objs, go_name, tr_go, tr_child, tr_father


def prefab_slots(env, objs, go_name, tr_go, tr_child, root_pid):
    """SMR slots belonging to the subtree of a prefab root transform."""
    stack, seen_tr = [root_pid], set()
    smr_pids = []
    while stack:
        t = stack.pop()
        if t in seen_tr:
            continue
        seen_tr.add(t)
        stack.extend(tr_child.get(t, []))
    # collect SMRs whose GameObject transform is inside the subtree
    inside = set()
    for t in seen_tr:
        go = tr_go.get(t)
        if go is not None:
            inside.add(go)
    for pid, o in objs.items():
        if o.type.name != "SkinnedMeshRenderer":
            continue
        try:
            tt = o.read_typetree()
        except Exception:
            continue
        go = (tt.get("m_GameObject") or {}).get("m_PathID")
        if go in inside:
            smr_pids.append((pid, tt))
    return smr_pids, seen_tr


def node_names(go_name, tr_go, seen_tr):
    names = set()
    for t in seen_tr:
        n = go_name.get(tr_go.get(t))
        if n:
            names.add(n)
    return names


def analyse_prefab(env, objs, go_name, tr_go, tr_child, father, root_pid, garment_pts, scales):
    smrs, seen_tr = prefab_slots(env, objs, go_name, tr_go, tr_child, root_pid)
    if not smrs:
        return None
    pts_all, mats, bones_total, chans_ok = [], set(), 0, True
    slot_desc = []
    for pid, tt in smrs:
        mesh_o = objs.get((tt.get("m_Mesh") or {}).get("m_PathID"))
        if mesh_o is None:
            continue
        mt = mesh_o.read_typetree()
        P = mesh_positions(mt)
        ch = [(i, c.get("dimension"), c.get("format")) for i, c in
              enumerate(mt.get("m_VertexData", {}).get("m_Channels", [])) if c.get("dimension")]
        for (_, _, fmt) in ch:
            if fmt not in (0, 1, 2, 8, 10, 11):
                chans_ok = False
        mn = mt.get("m_Name")
        nb = len(tt.get("m_Bones") or [])
        bones_total = max(bones_total, nb)
        for m in (tt.get("m_Materials") or []):
            mo = objs.get((m or {}).get("m_PathID"))
            if mo is not None:
                try:
                    mats.add(mo.read_typetree().get("m_Name"))
                except Exception:
                    pass
        slot_desc.append({"mesh": mn, "verts": int(len(P)), "bones": nb, "chans": ch})
        if len(P):
            pts_all.append(P)
    if not pts_all:
        return None
    REF = np.concatenate(pts_all, axis=0)
    tree = cKDTree(REF)

    # ---- alignment search: p_game = s*(x, z, -y) + t
    G = np.stack([garment_pts[:, 0], garment_pts[:, 2], -garment_pts[:, 1]], axis=1)
    best = None
    for s in scales:
        Q = G * s
        # align vertical: garment top -> reference top; horizontal centre -> reference centre
        ty = REF[:, 1].max() - Q[:, 1].max()
        tz = REF[:, 2].mean() - Q[:, 2].mean()
        R = Q + np.array([0.0, ty, tz])
        d, _ = tree.query(R)
        p95 = float(np.percentile(d, 95))
        cov3 = float((d <= 0.03).mean())
        cov2 = float((d <= 0.02).mean())
        if best is None or p95 < best[1]:
            best = (s, p95, cov2, cov3, float(d.mean()), float(d.max()), R)
    s, p95, cov2, cov3, mean, mx, R = best

    # y coverage of the garment relative to this prefab; distances inside the band are the
    # fair comparison (a long skirt tail falling outside every top must not sink every score)
    ylo, yhi = REF[:, 1].min(), REF[:, 1].max()
    inband = (R[:, 1] >= ylo - 0.02) & (R[:, 1] <= yhi + 0.02)
    ycover = float(inband.mean())
    d, _ = tree.query(R)
    if inband.any():
        db = d[inband]
        p95_band = float(np.percentile(db, 95))
        cov3_band = float((db <= 0.03).mean())
        mean_band = float(db.mean())
    else:
        p95_band, cov3_band, mean_band = 9.99, 0.0, 9.99

    cloth = False
    inside_go = {tr_go.get(t) for t in seen_tr}
    for o in objs.values():
        if o.type.name != "MonoBehaviour":
            continue
        try:
            tt = o.read_typetree()
        except Exception:
            continue
        if (tt.get("m_GameObject") or {}).get("m_PathID") in inside_go and "clothParams" in tt:
            cloth = True
            break
    names = node_names(go_name, tr_go, seen_tr)
    hc_nodes = {n: (n in names) for n in ("n_top_a", "n_top_b", "n_in", "n_out", "n_skout")}

    return {
        "slots": slot_desc,
        "slot_count": len(slot_desc),
        "verts_total": int(sum(sd["verts"] for sd in slot_desc)),
        "bones_max": bones_total,
        "materials": sorted(mats),
        "channels_ok": chans_ok,
        "cloth_sim": bool(cloth),
        "hc_nodes": hc_nodes,
        "fit": {"scale": round(s, 3),
                "mean": round(mean, 4), "p95": round(p95, 4), "max": round(mx, 4),
                "cov2": round(cov2, 3), "cov3": round(cov3, 3), "y_cover": round(ycover, 3),
                "p95_band": round(p95_band, 4), "cov3_band": round(cov3_band, 3),
                "mean_band": round(mean_band, 4)},
        "ref_y_range": [round(ylo, 3), round(yhi, 3)],
    }


def verdict(rec):
    """Hard structure gates -> REJECT / CONDITIONAL / PASS, plus a 0-100 fit score."""
    bad, warn = [], []
    if not rec["channels_ok"]:
        bad.append("顶点通道格式超出写入器支持")
    if rec["slot_count"] < 1:
        bad.append("没有可用网格槽")
    if rec["bones_max"] < 30:
        bad.append("骨骼数 %d：几乎不随身体变形" % rec["bones_max"])
    if len(rec["materials"]) > 1:
        warn.append("多材质(%d)：需合并贴图或拆槽" % len(rec["materials"]))
    if rec["cloth_sim"]:
        warn.append("含布料模拟组件：换网格后模拟数据仍是原版")
    if rec["bones_max"] < 100:
        warn.append("骨骼数偏少(%d)：可能只挂 1~2 根骨" % rec["bones_max"])
    f = rec["fit"]
    if f["p95_band"] <= 0.025 and f["cov3_band"] >= 0.90:
        geo = "A"
    elif f["p95_band"] <= 0.040 and f["cov3_band"] >= 0.80:
        geo = "B"
    elif f["p95_band"] <= 0.060 and f["cov3_band"] >= 0.60:
        geo = "C"
    else:
        geo = "D"
        warn.append("band 轮廓差(p95 %.0fcm, cov3 %.0f%%)" % (f["p95_band"] * 100, f["cov3_band"] * 100))
    if f["y_cover"] < 0.95:
        warn.append("下摆够不到：模板只覆盖服装纵向 %.0f%%" % (f["y_cover"] * 100))

    score = 100.0
    score -= min(30.0, f["p95_band"] * 100 * 3.0)
    score -= (1.0 - f["y_cover"]) * 100 * 1.5
    if rec["cloth_sim"]:
        score -= 8.0
    if len(rec["materials"]) > 1:
        score -= 5.0
    if rec["bones_max"] < 100:
        score -= 5.0
    if rec["bones_max"] < 30:
        score -= 30.0
    score = max(0.0, round(score, 1))
    rec["score"] = score

    if bad:
        return "REJECT", bad + warn, geo
    if warn:
        return "CONDITIONAL", warn, geo
    return "PASS", ["结构 + 轮廓均达标"], geo


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--garment", required=True)
    ap.add_argument("--bundle", action="append", required=True)
    ap.add_argument("--prefab-substr", default="p_")
    ap.add_argument("--scales", default="0.94:1.06:0.01")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()

    lo, hi, step = [float(x) for x in a.scales.split(":")]
    scales = list(np.arange(lo, hi + 1e-9, step))

    g = json.load(open(a.garment, encoding="utf-8"))
    garment_pts = np.asarray(g["verts"], dtype=float)

    rows = []
    for path in a.bundle:
        env, objs, go_name, tr_go, tr_child, father = bundle_index(path)
        roots = []
        for tpid in tr_go:
            nm = go_name.get(tr_go.get(tpid)) or ""
            if nm.startswith(a.prefab_substr) and father.get(tpid) in (None, 0):
                roots.append((tpid, nm))
        print("BUNDLE %s : %d prefab roots" % (path.split("\\")[-1], len(roots)))
        for tpid, nm in roots:
            rec = analyse_prefab(env, objs, go_name, tr_go, tr_child, father, tpid, garment_pts, scales)
            if not rec:
                continue
            rec["bundle"] = path
            rec["prefab"] = nm
            v, why, geo = verdict(rec)
            rec["verdict"], rec["reasons"], rec["geo_grade"] = v, why, geo
            rows.append(rec)

    rows.sort(key=lambda r: -r["score"])
    print("\n%-30s %-5s %-3s %-4s %-13s %-13s %-6s %-4s %s" % (
        "prefab", "score", "geo", "slot", "band p95/cov3", "all p95/cov3", "y_cov", "mats", "verdict"))
    for r in rows:
        f = r["fit"]
        print("%-30s %-5.1f %-3s %-4d %-13s %-13s %-6.2f %-4d %s %s" % (
            r["prefab"][:30], r["score"], r["geo_grade"], r["slot_count"],
            "%.1fcm/%.0f%%" % (f["p95_band"] * 100, f["cov3_band"] * 100),
            "%.1fcm/%.0f%%" % (f["p95"] * 100, f["cov3"] * 100),
            f["y_cover"], len(r["materials"]), r["verdict"],
            "; ".join(r["reasons"])[:64]))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
        print("\nwrote", a.json)


if __name__ == "__main__":
    main()
