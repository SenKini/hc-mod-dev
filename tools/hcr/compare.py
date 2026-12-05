# -*- coding: utf-8 -*-
"""内核快照 vs 运行时真值：逐件、逐字段误差表。

  compare.py --truth <work/probe 目录> --kernel <work/kernel 目录> --out <报告 json>

配对键 = `(bundle, prefab)`：
  真值侧 —— `item.listInfo` 的 `MainAB`（相对 `abdata/` 的包路径）+ `MainData`（prefab 名）；
  内核侧 —— `source.bundle`（绝对路径，按 `abdata/` 之后的部分归一）/ `source.bundleRel` + `source.prefab`。
两侧键相同才算同一件；`source.sample` / `source.category` 这类站点名不参与配对。

节点对齐：内核快照只展开 prefab，路径以 prefab 名为根；真值路径带整条角色链。同一个节点按
「内核路径去掉 prefab 根后的相对路径」在真值路径里做**整段后缀**匹配（不做尾名模糊匹配）。
骨骼按 `renderer.bonePaths` 的同一条相对路径规则配对，不按数组下标。

对每个配对的样件、每个可比字段算 `max|Δ|` 与样本数；真值缺失的样件如实列出，**不算通过**。
蒙皮读数按 `layout` 分开统计，不混报。
退出码：0 = 所有配对样件都比对成功且无超差；1 = 有超差；2 = 没有任何可配对的真值（无法判定）。
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

TOL = 1e-4
INSTANCE_SUFFIX = " (Instance)"
OUT_NAME = "report.json"


def out_file(path):
    """`--out` 给目录（或带尾分隔符）时落到 `<dir>/report.json`，否则按文件写。"""
    if os.path.isdir(path) or path.endswith(("/", "\\")):
        return os.path.join(path, OUT_NAME)
    return path


def flatten(v):
    """把顶点表摊平成标量序列（`[[x,y,z], ...]` -> `[x,y,z,...]`）；非列表原样返回。"""
    if not isinstance(v, (list, tuple)):
        return [v]
    out = []
    for x in v:
        if isinstance(x, (list, tuple)):
            out.extend(flatten(x))
        else:
            out.append(x)
    return out


def num(v):
    """数值化；数值化不了（字符串/None）返回 None，由调用方决定怎么记。"""
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class Field(object):
    def __init__(self, name, group):
        self.name = name
        self.group = group
        self.n = 0
        self.max_abs = 0.0
        self.max_rel = 0.0
        self.worst = None
        self.missing = 0

    def add(self, a, b, where):
        a, b = num(a), num(b)
        if a is None or b is None:
            self.missing += 1
            return
        d = abs(a - b)
        self.n += 1
        if d > self.max_abs or self.worst is None:
            self.max_abs = d
            self.worst = where
        den = max(abs(a), abs(b), 1e-9)
        self.max_rel = max(self.max_rel, d / den)

    def status(self, tol=TOL):
        if self.n == 0:
            return "UNKNOWN"
        if self.max_abs > tol:
            return "ERR"
        if self.missing:
            return "PARTIAL"
        return "OK"

    def merge(self, other):
        self.n += other.n
        self.missing += other.missing
        if other.n and (other.max_abs > self.max_abs or self.worst is None):
            self.max_abs = other.max_abs
            self.worst = other.worst
        self.max_rel = max(self.max_rel, other.max_rel)

    def as_dict(self, tol=TOL):
        return {"group": self.group, "status": self.status(tol), "n": self.n,
                "maxAbs": self.max_abs, "maxRel": self.max_rel,
                "worst": self.worst, "missing": self.missing}


class Report(object):
    def __init__(self, tol=TOL):
        self.tol = tol
        self.fields = {}

    def f(self, name, group):
        if name not in self.fields:
            self.fields[name] = Field(name, group)
        return self.fields[name]

    def numbers(self, prefix, group, av, bv, where):
        fa, fb = (None if av is None else flatten(av)), (None if bv is None else flatten(bv))
        fld = self.f(prefix, group)
        if fa is None or fb is None:
            fld.add(None, None, where)
            return
        fld.add(len(fa), len(fb), where + " (count)")
        for x, y in zip(fa, fb):
            fld.add(x, y, where)

    def matrix(self, prefix, group, a, b, where):
        fa = None if a is None else flatten(a)
        fb = None if b is None else flatten(b)
        fld = self.f(prefix, group)
        if fa is None or fb is None or len(fa) != 16 or len(fb) != 16:
            fld.add(None, None, where)
            return
        for i in range(16):
            fld.add(fa[i], fb[i], where)

    def same(self, prefix, group, a, b, where):
        """非数值字段（名字 / 格式名）：相等记 Δ=0，不等记 Δ=1；任一侧没给值记漏读。"""
        fld = self.f(prefix, group)
        if a in (None, "") or b in (None, ""):
            fld.add(None, None, where)
            return
        fld.add(0.0 if a == b else 1.0, 0.0, where)

    def merge_into(self, other):
        for name, fld in self.fields.items():
            if name not in other.fields:
                other.fields[name] = Field(name, fld.group)
            other.fields[name].merge(fld)


# --------------------------------------------------------------------------- 配对键
def norm_bundle(value):
    """包路径归一：反斜杠换正斜杠、去掉 `abdata/` 前缀与 `./`、大小写折叠（Windows 盘）。"""
    if not value:
        return None
    s = str(value).replace("\\", "/").strip()
    low = s.lower()
    for marker in ("/abdata/", "abdata/"):
        i = low.find(marker)
        if i >= 0:
            s = s[i + len(marker):]
            low = s.lower()
    while s.startswith("./"):
        s = s[2:]
    return s.strip("/").lower() or None


def norm_name(value):
    """材质名归一：真值侧运行期实例名带 ` (Instance)`，同一个材质资源。"""
    return None if value is None else str(value).replace(INSTANCE_SUFFIX, "")


def truth_item(doc):
    """真值 JSON 的 `item.listInfo.keys` -> {key: value}。"""
    li = (doc.get("item") or {}).get("listInfo") or {}
    keys = li.get("keys") or []
    return {k.get("key"): k.get("value") for k in keys if isinstance(k, dict)}


def truth_key(doc):
    """-> ((bundle, prefab), 来源说明) 或 (None, 原因)。"""
    doc_item = doc.get("item") or {}
    kv = truth_item(doc)
    ab, prefab = kv.get("MainAB"), kv.get("MainData")
    if ab and prefab:
        return (norm_bundle(ab), str(prefab)), "item.listInfo"
    src = doc.get("source") or {}
    ab, prefab = src.get("bundleRel") or src.get("bundle"), src.get("prefab")
    if ab and prefab:
        return (norm_bundle(ab), str(prefab)), "source"
    return None, ("item.listInfo 里没有 MainAB/MainData（item.id=%r），也没有 source.bundle/prefab"
                  % doc_item.get("id"))


def kernel_key(doc):
    src = doc.get("source") or {}
    ab = src.get("bundleRel") or src.get("bundle")
    prefab = src.get("prefab")
    if not ab or not prefab:
        return None
    return (norm_bundle(ab), str(prefab))


def load_truth(truth_dir):
    """-> ({key: rec}, [skipped])；同一 key 出现多次时优先 `on/`、其次节点多的那份。"""
    out, skipped, conflicts = {}, [], []
    for path in sorted(glob.glob(os.path.join(truth_dir, "**", "*.json"), recursive=True)):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError) as e:
            skipped.append({"path": path, "reason": "读不了：%s" % e})
            continue
        if not isinstance(d, dict) or "nodes" not in d:
            continue
        key, origin = truth_key(d)
        if key is None:
            skipped.append({"path": path, "reason": origin})
            continue
        is_on = "on" in [p.lower() for p in os.path.normpath(path).split(os.sep)[:-1]]
        rec = {"key": key, "doc": d, "path": path, "origin": origin,
               "id": os.path.splitext(os.path.basename(path))[0], "on": is_on,
               "nodes": len(d.get("nodes") or [])}
        old = out.get(key)
        if old is None:
            out[key] = rec
            continue
        # on/ 与 off/ 是同一件的两次采集，取 on 那份；同状态里重复才是冲突。
        better = (is_on, rec["nodes"]) > (old["on"], old["nodes"])
        if old["on"] != is_on:
            if better:
                out[key] = rec
            continue
        conflicts.append({"key": key, "kept": (path if better else old["path"]),
                          "dropped": (old["path"] if better else path)})
        if better:
            out[key] = rec
    return out, skipped, conflicts


def load_kernel(kernel_dir):
    out, skipped = {}, []
    for path in sorted(glob.glob(os.path.join(kernel_dir, "*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError) as e:
            skipped.append({"path": path, "reason": "读不了：%s" % e})
            continue
        key = kernel_key(d)
        if key is None:
            skipped.append({"path": path, "reason": "source 里没有 bundle/prefab"})
            continue
        out[key] = {"key": key, "doc": d, "path": path,
                    "id": os.path.splitext(os.path.basename(path))[0]}
    return out, skipped


# --------------------------------------------------------------------------- 节点 / 骨骼对齐
def rel_of(path, root):
    """内核路径 -> 去 prefab 根后的相对路径；本身就是根时返回 ''。"""
    if not path:
        return path
    if path == root:
        return ""
    prefix = root + "/"
    return path[len(prefix):] if path.startswith(prefix) else path


def match_path(candidates, rel):
    """在真值路径表里找以 `rel` 整段收尾的那一条；返回命中的键列表。"""
    if rel is None or rel == "":
        return []
    suffix = "/" + rel
    return [c for c in candidates if c == rel or c.endswith(suffix)]


def index_nodes(snap, root):
    """-> {真值侧可比对的相对路径: 节点}，同 rel 多份时按出现顺序保留第一份。"""
    out = {}
    for n in snap.get("nodes") or []:
        rel = rel_of(n.get("path"), root)
        if rel:
            out.setdefault(rel, n)
    return out


def bone_pairs(kr, tr, root):
    """按 bonePaths 的同一套相对路径规则配对骨骼，返回 [(kernel 下标, truth 下标)]。"""
    kbp = kr.get("bonePaths") or []
    tbp = tr.get("bonePaths") or []
    tindex = {}
    for j, p in enumerate(tbp):
        if p:
            tindex.setdefault(p, j)
    pairs, unpaired = [], []
    for i, p in enumerate(kbp):
        rel = rel_of(p, root)
        hits = match_path(tindex.keys(), rel) if rel else []
        if len(hits) == 1:
            pairs.append((i, tindex[hits[0]]))
        else:
            unpaired.append({"bone": p, "reason": "真值 bonePaths 里没有唯一同名骨骼"
                             if not hits else "同名骨骼不止一条"})
    return pairs, unpaired


def bone_matrix(seq, i):
    """骨骼矩阵：内核是 `[[16], ...]`，真值是摊平的 `[16*n]`；两种都吃。"""
    if not seq:
        return None
    head = seq[0] if len(seq) > i else None
    if isinstance(head, (list, tuple)):
        return seq[i] if i < len(seq) else None
    start = i * 16
    flat = seq[start:start + 16]
    return flat if len(flat) == 16 else None


def bone_matrix_count(seq):
    if not seq:
        return 0
    return len(seq) if isinstance(seq[0], (list, tuple)) else len(seq) // 16


def layout_of(node):
    r = node.get("renderer") or {}
    return r.get("bindposeLayout") or "declared"


def texture_format_name(value):
    """Unity `TextureFormat` 枚举值 -> 真值侧的格式名；真值已经是字符串就原样。"""
    if value is None or isinstance(value, str):
        return value
    try:
        from UnityPy.enums import TextureFormat
        return TextureFormat(int(value)).name
    except Exception:
        return "int:%s" % value


# --------------------------------------------------------------------------- 单件比对
def compare_pair(kernel, truth, root, rep):
    """一个配对样件 -> rep（含本件所有字段）。返回节点对齐与配对说明。"""
    kn, tn = index_nodes(kernel, root), index_nodes(truth, root)
    rel_hit = {rel: match_path(tn.keys(), rel) for rel in kn}
    matched = {rel: hits[0] for rel, hits in rel_hit.items() if len(hits) == 1}
    ambiguous = {rel: hits for rel, hits in rel_hit.items() if len(hits) > 1}
    covered = set(matched.values())
    note = {
        "root": root,
        "kernelNodes": len(kernel.get("nodes") or []),
        "kernelRelNodes": len(kn),
        "matchedNodes": len(matched),
        "truthNodes": len(truth.get("nodes") or []),
        "truthCovered": len(covered),
        "ambiguous": {rel: hits for rel, hits in ambiguous.items()},
        "kernelOnly": sorted(set(kn) - set(matched)),
        "truthOnly": sorted(set(tn) - covered),
    }
    for rel in sorted(matched):
        k, t = kn[rel], tn[matched[rel]]
        where = rel
        rep.matrix("scene.localToWorld", "scene", k.get("localToWorld"),
                   t.get("localToWorld"), where)
        rep.f("scene.activeSelf", "visibility").add(
            int(bool(k.get("activeSelf"))), int(bool(t.get("activeSelf"))), where)
        rep.f("scene.activeInHierarchy", "visibility").add(
            int(bool(k.get("activeInHierarchy"))), int(bool(t.get("activeInHierarchy"))), where)
        kr = k.get("renderer") or k.get("meshRenderer")
        tr = t.get("renderer") or t.get("meshRenderer")
        if not kr or not tr:
            continue
        is_smr = k.get("renderer") is not None
        grp = "skinning" if is_smr else "renderer"
        rep.f("renderer.enabled", "visibility").add(
            int(bool(kr.get("enabled"))), int(bool(tr.get("enabled"))), where)
        rep.same("renderer.typeMatch", "renderer", kr.get("type"), tr.get("type"), where)
        rep.f("renderer.boneCount", grp).add(kr.get("boneCount"), tr.get("boneCount"), where)
        rep.f("renderer.bindposeCount", grp).add(
            kr.get("bindposeCount"), tr.get("bindposeCount"), where)
        if tr.get("bakeMeshVertexCount") is not None:
            rep.f("renderer.bakeMeshVertexCount", grp).add(
                kr.get("bakeMeshVertexCount"), tr.get("bakeMeshVertexCount"), where)
        if not is_smr:
            rep.same("meshRenderer.sharedMeshMatch", "renderer",
                     (k.get("meshFilter") or {}).get("sharedMesh"),
                     tr.get("sharedMesh"), where)
            rep.f("meshRenderer.vertexCount", "renderer").add(
                (k.get("meshFilter") or {}).get("vertexCount"),
                tr.get("sharedMeshVertexCount"), where)
            continue
        lay = layout_of(k)
        kgroup = "skinning." + lay
        if tr.get("bounds") and kr.get("bakeMeshBounds"):
            for key in ("center", "size"):
                rep.numbers("renderer.bakeMeshBounds." + key, kgroup,
                            (kr.get("bakeMeshBounds") or {}).get(key),
                            (tr.get("bakeMeshBounds") or {}).get(key), where)
        kv, tv = kr.get("skinnedVerticesWorld"), tr.get("skinnedVerticesWorld")
        if tv:
            if not kv:
                rep.f("renderer.skinnedVerticesWorld.count", kgroup).add(None, len(flatten(tv)), where)
            else:
                rep.numbers("renderer.skinnedVerticesWorld", kgroup, kv, tv, where)
        kbp, tbp = kr.get("boneLocalToWorld"), tr.get("boneLocalToWorld")
        if tbp:
            if kbp:
                pairs, unpaired = bone_pairs(kr, tr, root)
                note.setdefault("bones", {})[where] = {
                    "kernel": bone_matrix_count(kbp), "truth": bone_matrix_count(tbp),
                    "paired": len(pairs), "unpaired": unpaired[:5]}
                kpaths = kr.get("bonePaths") or []
                for ki, ti in pairs:
                    bone = rel_of(kpaths[ki], root) if ki < len(kpaths) else "bone[%d]" % ki
                    rep.matrix("renderer.boneLocalToWorld", "skinning.world",
                               bone_matrix(kbp, ki), bone_matrix(tbp, ti),
                               where + " bone:" + str(bone))
            else:
                rep.f("renderer.boneLocalToWorld", "skinning.world").add(None, None, where)
    compare_materials(kernel, truth, rep, note)
    return note


def compare_materials(kernel, truth, rep, note):
    tm = {}
    for m in truth.get("materials") or []:
        tm.setdefault(norm_name(m.get("name")), m)
    km = {}
    for m in kernel.get("materials") or []:
        km.setdefault(norm_name(m.get("name")), m)
    matched = sorted(set(km) & set(tm))
    note["materials"] = {"kernel": len(km), "truth": len(tm), "matched": len(matched),
                         "kernelOnly": sorted(set(km) - set(tm)),
                         "truthOnly": sorted(set(tm) - set(km))}
    for name in matched:
        k, t = km[name], tm[name]
        where = "material:" + str(name)
        rep.same("material.shaderNameMatch", "material", k.get("shaderName"),
                 t.get("shaderName"), where)
        kt = (k.get("properties") or {}).get("texenv") or {}
        tt = (t.get("properties") or {}).get("texenv") or {}
        for prop, tname in sorted(tt.items()):
            rep.same("material.texenv[%s].nameMatch" % prop, "material",
                     kt.get(prop), tname, where)

    ttex = {}
    for x in truth.get("textures") or []:
        ttex.setdefault((norm_name(x.get("materialName")), x.get("property")), x)
    ktex = []
    for x in kernel.get("textures") or []:
        ktex.append((norm_name(x.get("materialName")), x.get("property"), x))
    tex_matched = 0
    for mname, prop, x in ktex:
        t = ttex.get((mname, prop))
        if not t:
            continue
        tex_matched += 1
        where = "texture:%s.%s" % (mname, prop)
        rep.same("texture.nameMatch", "texture", x.get("name"), t.get("name"), where)
        rep.f("texture.width", "texture").add(x.get("width"), t.get("width"), where)
        rep.f("texture.height", "texture").add(x.get("height"), t.get("height"), where)
        rep.same("texture.formatMatch", "texture",
                 texture_format_name(x.get("format")), texture_format_name(t.get("format")), where)
        rep.f("texture.mipmapCount", "texture").add(
            x.get("mipmapCount"), t.get("mipmapCount"), where)
    note["textures"] = {"kernel": len(ktex), "truth": len(ttex), "matched": tex_matched}


# --------------------------------------------------------------------------- 输出
def print_item(rec):
    note, item_rep = rec["note"], rec["report"]
    print("\n[%s] %s  %s | %s"
          % (rec["status"], rec["id"], rec["key"][0], rec["key"][1]))
    print("  节点: 内核 %d（prefab 内 %d）/ 真值 %d；相对路径命中 %d，真值被覆盖 %d；"
          "仅内核 %d，仅真值 %d（容器/父链）, 歧义 %d"
          % (note["kernelNodes"], note["kernelRelNodes"], note["truthNodes"],
             note["matchedNodes"], note["truthCovered"], len(note["kernelOnly"]),
             len(note["truthOnly"]), len(note["ambiguous"])))
    if note.get("bones"):
        for where, b in sorted(note["bones"].items()):
            print("  骨骼 %s: 内核 %d / 真值 %d，按 bonePaths 配对 %d，未配对 %d"
                  % (where, b["kernel"], b["truth"], b["paired"], len(b["unpaired"])))
    m = note.get("materials") or {}
    if m:
        print("  材料: 内核 %d / 真值 %d，配对 %d（仅内核 %s / 仅真值 %s）"
              % (m["kernel"], m["truth"], m["matched"],
                 m["kernelOnly"] or "无", m["truthOnly"] or "无"))
    flds = sorted(item_rep.fields.values(), key=lambda f: (-f.max_abs, f.name))
    err = [f for f in flds if f.status(item_rep.tol) == "ERR"]
    print("  字段: %d 个（有读数 %d，超差 %d）"
          % (len(flds), sum(1 for f in flds if f.n), len(err)))
    for f in err:
        print("    超差 %-44s n=%-5d max|Δ|=%-10.3e %s"
              % (f.name, f.n, f.max_abs, f.worst or ""))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="compare", description="内核快照 vs 运行时真值（按 bundle+prefab 配对）")
    ap.add_argument("--truth", default="work/probe")
    ap.add_argument("--kernel", default="work/kernel")
    ap.add_argument("--tol", type=float, default=TOL)
    ap.add_argument("--out", default=None, help="把逐件逐字段误差表另存为 JSON")
    a = ap.parse_args(argv)

    truth, t_skipped, conflicts = load_truth(a.truth)
    kernel, k_skipped = load_kernel(a.kernel)

    total = Report(a.tol)
    records, missing_truth = [], []
    for key in sorted(kernel):
        k = kernel[key]
        t = truth.get(key)
        if t is None:
            missing_truth.append(k)
            continue
        item_rep = Report(a.tol)
        note = compare_pair(k["doc"], t["doc"], k["key"][1], item_rep)
        item_rep.merge_into(total)
        err = sorted(n for n, f in item_rep.fields.items()
                     if f.status(a.tol) == "ERR")
        records.append({
            "id": t["id"], "kernelId": k["id"], "key": list(key),
            "truthPath": os.path.relpath(t["path"], ROOT),
            "kernelPath": os.path.relpath(k["path"], ROOT),
            "status": "FAIL" if err else ("UNKNOWN" if not item_rep.fields else "PASS"),
            "overTol": err, "note": note,
            "fields": {n: f.as_dict(a.tol) for n, f in item_rep.fields.items()},
            "report": item_rep,
        })
    truth_only = [t for k, t in sorted(truth.items()) if k not in kernel]

    print("==" * 40)
    print("配对键 = (bundle, prefab)：内核快照 %d / 真值样件 %d，已配对 %d"
          % (len(kernel), len(truth), len(records)))
    print("配对: %s" % (", ".join("%s←%s" % (r["id"], r["key"][1]) for r in records) or "（无）"))
    if missing_truth:
        print("内核独有（无真值，不参与判定）: %s"
              % ", ".join(k["id"] for k in missing_truth))
    if truth_only:
        print("真值有内核没有: %s" % ", ".join(t["id"] for t in truth_only))
    if conflicts:
        print("真值同键多份，按 on/ 与节点数取舍: %s"
              % "; ".join("%s 留 %s" % (c["key"], os.path.basename(c["kept"])) for c in conflicts))
    for s in t_skipped + k_skipped:
        print("跳过 %s：%s" % (os.path.relpath(s["path"], ROOT), s["reason"]))
    print("==" * 40)

    for rec in records:
        print_item(rec)

    groups = {}
    for name, fld in total.fields.items():
        groups.setdefault(fld.group, []).append(fld)
    for g in sorted(groups):
        print("\n--- %s（全部配对样件合计）---" % g)
        print("%-46s %-8s %10s %10s %s" % ("field", "status", "n", "max|Δ|", "worst"))
        for fld in sorted(groups[g], key=lambda x: x.name):
            print("%-46s %-8s %10d %10.3e %s"
                  % (fld.name, fld.status(a.tol), fld.n, fld.max_abs, fld.worst or ""))

    unknown = sorted(n for n, f in total.fields.items() if f.status(a.tol) == "UNKNOWN")
    partial = sorted(n for n, f in total.fields.items() if f.status(a.tol) == "PARTIAL")
    bad = sorted(n for n, f in total.fields.items() if f.status(a.tol) == "ERR")
    print("\nUNKNOWN 字段 %d 个: %s" % (len(unknown), ", ".join(unknown[:12])
                                      + ("..." if len(unknown) > 12 else "")))
    print("PARTIAL 字段 %d 个: %s" % (len(partial), ", ".join(partial[:12])
                                     + ("..." if len(partial) > 12 else "")))
    print("超差字段 %d 个: %s" % (len(bad), ", ".join(bad[:12])
                                 + ("..." if len(bad) > 12 else "")))
    if records:
        print("逐件超差: %s" % "; ".join(
            "%s=%d" % (r["id"], len(r["overTol"])) for r in records))

    payload = {
        "tol": a.tol,
        "pairKey": ["bundle", "prefab"],
        "truth": os.path.relpath(os.path.abspath(a.truth), ROOT),
        "kernel": os.path.relpath(os.path.abspath(a.kernel), ROOT),
        "pairs": [{k: v for k, v in r.items() if k != "report"} for r in records],
        "kernelOnly": [{"id": k["id"], "key": list(k["key"]),
                        "path": os.path.relpath(k["path"], ROOT)} for k in missing_truth],
        "truthOnly": [{"id": t["id"], "key": list(t["key"]),
                       "path": os.path.relpath(t["path"], ROOT)} for t in truth_only],
        "skipped": [{"path": os.path.relpath(s["path"], ROOT), "reason": s["reason"]}
                    for s in t_skipped + k_skipped],
        "conflicts": conflicts,
        "fields": {n: f.as_dict(a.tol) for n, f in total.fields.items()},
        "overTol": sorted(bad),
    }
    if a.out:
        target = out_file(a.out)
        os.makedirs(os.path.dirname(os.path.abspath(target)) or ".", exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print("误差表 -> %s" % target)

    if not records:
        print("\nRESULT: NO-TRUTH（%d 份内核快照没有可配对的真值，无法判定）" % len(kernel))
        return 2
    if bad:
        print("\nRESULT: FAIL（%d 个字段超差 tol=%g）" % (len(bad), a.tol))
        return 1
    print("\nRESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())