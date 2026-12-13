# -*- coding: utf-8 -*-
"""head_part_export.py - 源模型按材质分区导出（几何 + UV + 逐 shape key 逐分区 delta）

在 Blender 无头模式下跑：

    blender --background --python tools/head_part_export.py -- \
        --blend <源.blend> --object <网格对象名> --out out/src/parts

产物（两个文件）：
    <out>.json          分区几何：每分区 pos / nrm / uv / tris / 全局行号 + 材质表 + 变换
    <out>_deltas.npz    逐分区逐 key 的 delta（key - Basis），键名 "<分区>__<key>"，
                        另有 "<分区>__rows"（该分区在源网格里的行号）与 "key_names"

为什么要它：分区源忠实门禁（`tools/head_part_fidelity.py`）需要"源作者值"这一唯一基准。
基准必须是**同一行空间**的 pos/nrm/uv/tris + delta，不能是"看起来该动/不该动"的口头判断。

分区口径：一个顶点只有在它参与的所有多边形都属于同一材质时才算该分区的"纯顶点"（与
`头/脸` 线的历史做法一致，保证分区之间不共享行、delta 不串味）。跨材质顶点单独计数报告。

UV 缺失时的 fallback：`--blend` 里的网格没有 UV 层时，按 `--uv-fallback` 指定的
（默认：同目录下名字含 `Tpose` 的主 blend）另一个 .blend 里同名对象的 UV，按位置匹配
（默认 1e-5 m）取回，并在 JSON 的 `uv_fallback` 里报告用了哪个文件、匹配了多少行。

变换：可选把源坐标直接换到交付空间，`p' = s·A·p + T`（法线只转 A，delta 同乘 s·A）。
`--axis-map` 用紧凑写法 `negx,z,negy` 表示 (x,y,z) -> (-x, z, -y)。
"""
import argparse
import json
import os
import sys

import numpy as np

TOL_UV_ROW = 1e-5


def axis_matrix(spec):
    """'negx,z,negy' -> 3x3 float matrix (columns are the source axes)."""
    if not spec:
        return np.eye(3)
    out = np.zeros((3, 3))
    for i, tok in enumerate([t.strip() for t in spec.split(",")]):
        tok = tok.replace(" ", "")
        neg = tok.startswith("neg")
        ax = tok[-1]
        j = "xyz".index(ax)
        out[i, j] = -1.0 if neg else 1.0
    return out


def pure_partitions(me):
    """material index -> sorted vertex ids whose incident polygons are all that material."""
    mats = [m.name for m in me.materials]
    seen = {}
    for p in me.polygons:
        for vi in p.vertices:
            seen.setdefault(vi, set()).add(p.material_index)
    pure = {}
    mixed = {}
    for vi, s in seen.items():
        if len(s) == 1:
            pure.setdefault(next(iter(s)), []).append(vi)
        else:
            for mi in s:
                mixed[mi] = mixed.get(mi, 0) + 1
    return mats, {k: sorted(v) for k, v in pure.items()}, mixed


def vertex_uv(me):
    """vertex -> (u, v) from the first loop that references it; None when the mesh has no UV layer."""
    uvl = me.uv_layers.active
    if uvl is None:
        return None
    out = {}
    for p in me.polygons:
        for k, li in enumerate(p.loop_indices):
            vi = p.vertices[k]
            if vi not in out:
                out[vi] = (float(uvl.data[li].uv[0]), float(uvl.data[li].uv[1]))
    return out


def uv_lookup_from(other_blend, object_name, tol=TOL_UV_ROW):
    """load another .blend and build {(x,y,z) rounded: (u,v)} from the same-named object."""
    import bpy
    if not os.path.exists(other_blend):
        return None, "file not found: %s" % other_blend
    bpy.ops.wm.open_mainfile(filepath=other_blend)
    ob = bpy.data.objects.get(object_name)
    if ob is None or ob.type != "MESH":
        return None, "object %r not found in %s" % (object_name, other_blend)
    me = ob.data
    uv = vertex_uv(me)
    if uv is None:
        return None, "object %r in %s has no UV layer either" % (object_name, other_blend)
    q = 1.0 / tol
    tbl = {}
    for vi, c in enumerate(me.vertices):
        if vi in uv:
            key = tuple(int(round(x * q)) for x in c.co[:3])
            tbl.setdefault(key, uv[vi])
    return tbl, "ok"


def main(argv):
    ap = argparse.ArgumentParser(
        prog="head_part_export.py",
        description="源模型按材质分区导出 pos/nrm/uv/tris + 逐 key 逐分区 delta（Blender 无头）")
    ap.add_argument("--blend", required=True, help="源 .blend（只读打开）")
    ap.add_argument("--object", required=True, help="网格对象名")
    ap.add_argument("--out", required=True,
                    help="输出前缀，会写 <out>.json 与 <out>_deltas.npz")
    ap.add_argument("--parts", default="",
                    help="只导出这些材质名（逗号分隔，默认全部纯分区）")
    ap.add_argument("--uv-fallback", default="auto",
                    help="主 blend 没有 UV 时用的备用 .blend；auto=同目录下名字含 Tpose 的 blend，"
                         "none=不 fallback")
    ap.add_argument("--uv-tol", type=float, default=TOL_UV_ROW,
                    help="UV fallback 的位置匹配容差（m，默认 1e-5）")
    ap.add_argument("--scale", type=float, default=1.0,
                    help="可选：pos/delta 乘 s（p' = s*A*p + T），默认 1.0")
    ap.add_argument("--translate", default="0,0,0",
                    help="可选：平移 T（m，逗号分隔），默认 0,0,0")
    ap.add_argument("--axis-map", default="",
                    help="可选：轴/手性映射，紧凑写法 negx,z,negy 表示 (x,y,z)->(-x,z,-y)")
    ap.add_argument("--no-deltas", action="store_true", help="只导几何，不导 shape key delta")
    ap.add_argument("--list", action="store_true", help="只列出分区与顶点数，不写文件")
    args = ap.parse_args(argv)

    try:
        import bpy
    except ImportError:
        print("this script must run inside Blender: blender --background --python "
              "tools/head_part_export.py -- --blend ... --object ... --out ...")
        return 3

    A = axis_matrix(args.axis_map)
    s = float(args.scale)
    T = np.array([float(x) for x in args.translate.split(",")], dtype=np.float64)

    bpy.ops.wm.open_mainfile(filepath=args.blend)
    ob = bpy.data.objects.get(args.object)
    if ob is None or ob.type != "MESH":
        print("object %r not found (or not a mesh) in %s" % (args.object, args.blend))
        return 3
    me = ob.data
    mats, pure, mixed = pure_partitions(me)
    cross = set()
    for mi in range(len(mats)):
        per = set()
        for p in me.polygons:
            if p.material_index == mi:
                per.update(p.vertices)
        cross.update(per)
    seen = set()
    mixed_verts = []
    for mi in range(len(mats)):
        vs = set(pure.get(mi, []))
        seen.update(vs)
    for v in sorted(cross):
        if v not in seen:
            mixed_verts.append(v)
    print("cross-material (not in any pure partition): %d verts" % len(mixed_verts))
    print("object %s : %d verts / %d polys / %d materials"
          % (ob.name, len(me.vertices), len(me.polygons), len(mats)))
    for mi, name in enumerate(mats):
        n = len(pure.get(mi, []))
        if n or mixed.get(mi):
            print("  [%2d] %-12s pure=%5d  cross-material verts=%d"
                  % (mi, name, n, mixed.get(mi, 0)))

    wanted = [x.strip() for x in args.parts.split(",") if x.strip()]
    use = [mi for mi in range(len(mats)) if pure.get(mi) and (not wanted or mats[mi] in wanted)]
    if wanted:
        missing = [w for w in wanted if w not in mats]
        if missing:
            print("WARN parts not in material list: %s" % missing)
    if not use:
        print("no pure partition to export")
        return 3
    if args.list:
        for mi in use:
            print("  %-12s %d verts" % (mats[mi], len(pure[mi])))
        return 0

    uv = vertex_uv(me)
    uv_fallback = {"used": False}
    if uv is None:
        uv_fallback["used"] = True
        fb = args.uv_fallback
        if fb == "auto":
            d = os.path.dirname(os.path.abspath(args.blend))
            cand = [f for f in sorted(os.listdir(d))
                    if f.lower().endswith(".blend") and "tpose" in f.lower()
                    and os.path.abspath(os.path.join(d, f)) != os.path.abspath(args.blend)]
            fb = os.path.join(d, cand[0]) if cand else ""
        if not fb or fb == "none":
            print("WARN mesh has no UV layer and no usable UV fallback; UV will be zeros")
            uv_fallback["error"] = "no fallback"
            uvtbl = {}
        else:
            uvtbl, why = uv_lookup_from(fb, args.object, args.uv_tol)
            uv_fallback["from"] = fb
            uv_fallback["status"] = why
            if uvtbl is None:
                print("WARN UV fallback failed: %s" % why)
                uvtbl = {}
            else:
                print("UV fallback: %s (%d positions)" % (fb, len(uvtbl)))
        q = 1.0 / args.uv_tol
        uv = {}
        n_hit = 0
        for vi, v in enumerate(me.vertices):
            key = tuple(int(round(x * q)) for x in v.co[:3])
            hit = uvtbl.get(key)
            uv[vi] = hit
            n_hit += hit is not None
        uv_fallback["matched_rows"] = int(n_hit)
        uv_fallback["total_rows"] = int(len(me.vertices))
        print("UV fallback matched %d/%d rows" % (n_hit, len(me.vertices)))
        # re-open the main blend (uv_lookup_from replaced the scene)
        bpy.ops.wm.open_mainfile(filepath=args.blend)
        ob = bpy.data.objects[args.object]
        me = ob.data

    kb = me.shape_keys.key_blocks if me.shape_keys else None
    keys = [k.name for k in kb[1:]] if kb else []
    basis = None
    if kb and not args.no_deltas:
        basis = np.empty((len(me.vertices), 3))
        kb[0].data.foreach_get("co", basis.ravel())

    doc = {"object": ob.name, "blend": os.path.abspath(args.blend),
           "materials": mats,
           "cross_material": {
               "note": "同时属于多个材质的顶点：不属于任何纯分区，导出里拿不到它们的 delta；"
                       "按纯分区口径对账时必须把落在这些位置上的行当作「无源对应」",
               "count": int(sum(1 for v in mixed_verts)),
               "pos": (s * (np.array([me.vertices[v].co[:] for v in mixed_verts],
                                     dtype=np.float64).reshape(-1, 3) @ A.T) + T).tolist()
               if mixed_verts else []},
           "transform": {"s": s, "T": T.tolist(),
                         "axis_map": args.axis_map or "identity",
                         "applied": bool(s != 1.0 or np.any(T != 0) or
                                         (args.axis_map not in (None, "", "identity"))),
                         "formula": "p' = s*A*p + T ; n' = n*A ; d' = s*A*d"},
           "uv_fallback": uv_fallback,
           "deltas": {"file": os.path.basename(args.out) + "_deltas.npz",
                      "keys": keys,
                      "note": "delta = key - Basis, saved per partition in source row order"},
           "partitions": {}}
    store = {}
    for mi in use:
        vs = pure[mi]
        name = mats[mi]
        P = np.array([me.vertices[v].co[:] for v in vs], dtype=np.float64)
        N = np.array([me.vertices[v].normal[:] for v in vs], dtype=np.float64)
        UV = np.array([uv.get(v) or (0.0, 0.0) for v in vs], dtype=np.float64)
        n_uv_missing = sum(1 for v in vs if uv.get(v) is None)
        vset = set(vs)
        tris = [[vs.index(v) for v in p.vertices] for p in me.polygons
                if p.material_index == mi and all(v in vset for v in p.vertices)]
        Pw = s * (P @ A.T) + T
        Nw = N @ A.T
        nn = np.linalg.norm(Nw, axis=1)
        Nw = Nw / np.maximum(nn, 1e-12)[:, None]
        doc["partitions"][name] = {"nv": len(vs), "ntri": len(tris),
                                   "material_index": int(mi),
                                   "global_ids": [int(v) for v in vs],
                                   "uv_missing_rows": int(n_uv_missing),
                                   "pos": Pw.tolist(), "nrm": Nw.tolist(),
                                   "uv": UV.tolist(), "tris": tris}
        if basis is not None and keys:
            idx = np.array(vs, dtype=np.int64)
            for k in kb[1:]:
                co = np.empty((len(me.vertices), 3))
                k.data.foreach_get("co", co.ravel())
                d = s * ((co[idx] - basis[idx]) @ A.T)
                store["%s__%s" % (name, k.name)] = d.astype(np.float32)
            store["%s__rows" % name] = idx
        print("  %-12s nv=%-5d ntri=%-5d uv_missing=%-3d"
              % (name, len(vs), len(tris), n_uv_missing))

    store["key_names"] = np.array(keys)
    d = os.path.dirname(os.path.abspath(args.out))
    if d:
        os.makedirs(d, exist_ok=True)
    json.dump(doc, open(args.out + ".json", "w", encoding="utf-8"), ensure_ascii=False)
    np.savez_compressed(args.out + "_deltas.npz", **store)
    print("wrote %s.json (%d partitions) and %s_deltas.npz (%d keys)"
          % (args.out, len(doc["partitions"]), args.out, len(keys)))
    return 0


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    sys.exit(main(argv))
