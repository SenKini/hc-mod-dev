# -*- coding: utf-8 -*-
"""解码层：把一个 `.unity3d` 读成出图快照（唯一顶点通道表 = `tools/geom_dump.py`）。

`export_bundle(bundle, out_json, site, prefab)` 一次补齐出图要用的字段：
`triangles` / `triSlots` / `uv0` / `allVerticesWorld` / `allVertexCount`（通道按 offset 反推，
外置 `.resS` 流按 offset/size 切出后走同一套通道表）、包内 `Texture2D` 原样转 PNG、材质槽 ->
贴图 uri（包内 sharedMaterial 为空时按列表行 MatAB/MatData 补解析）。解码本身复用
`tools/hcr/**`（场景图 / 蒙皮 / 材质）；本模块只补出图字段，不另写通道表。

`index_tris` 在全仓只定义一处，避免同名函数重复定义互相盖掉、导致
`TypeError: index_tris() takes 1 positional argument but 2 were given` 那类通道表分叉。
"""
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import geom_dump                                   # noqa: E402  唯一顶点通道表
from tools.hcr import lists as lists_mod           # noqa: E402
from tools.hcr import material as material_mod     # noqa: E402
from tools.hcr import mesh as mesh_mod             # noqa: E402
from tools.hcr import snapshot as snap_mod         # noqa: E402

from preview_snapshot import (BUNDLE_READS, InputError, SITE, _mat16, _pp,  # noqa: E402
                             open_host, write_json)

SLUG = re.compile(r"[^A-Za-z0-9._-]+")


def res_index(env):
    """包内全部 `.resS` 外置顶点流（去扩展名的名字 -> 流对象）。"""
    out = {}
    for _fname, bundle in env.files.items():
        for inner, obj in (bundle.files or {}).items():
            s = str(inner)
            if s.endswith(".resS"):
                out.setdefault(os.path.basename(s)[:-5], obj)
    return out


def index_tris(tree, nverts=None):
    """`m_IndexBuffer` + `m_SubMeshes` -> (tris, triSlots, 读不出的原因)。"""
    raw = tree.get("m_IndexBuffer")
    if not raw:
        return None, [], "m_IndexBuffer 为空（包里没有三角形）"
    width = 2 if int(tree.get("m_IndexFormat") or 0) == 0 else 4
    idx = np.frombuffer(bytes(raw), dtype="<u2" if width == 2 else "<u4")
    if idx.size % 3:
        return None, [], "m_IndexBuffer 长度 %d 不是 3 的倍数" % idx.size
    tris = idx.reshape(-1, 3).astype(np.int64)
    n = int(nverts if nverts is not None else tree["m_VertexData"]["m_VertexCount"])
    if len(tris) and int(tris.max()) >= n:
        return None, [], "m_IndexBuffer 最大下标 %d 越界（顶点数 %d）" % (int(tris.max()), n)
    spans = [[i, int(s.get("firstByte", 0)) // width // 3, int(s.get("indexCount", 0)) // 3]
             for i, s in enumerate(tree.get("m_SubMeshes") or [])]
    if spans and sum(s[2] for s in spans) != len(tris):
        # 有的 mod 写入器把 SubMesh.indexCount 写成字节数：按字节换算后能对上就认这一口径
        counts = [int(s.get("indexCount", 0)) for s in tree.get("m_SubMeshes") or []]
        if sum(counts) == len(raw) and sum(c // width for c in counts) == len(idx):
            spans = [[i, int(s.get("firstByte", 0)) // width // 3,
                      int(s.get("indexCount", 0)) // width // 3]
                     for i, s in enumerate(tree.get("m_SubMeshes") or [])]
    if spans and sum(s[2] for s in spans) != len(tris):
        return None, [], "子网格 indexCount 合计 %d != 三角形数 %d" % (
            sum(s[2] for s in spans), len(tris))
    return tris, (spans or [[0, 0, len(tris)]]), None


def mesh_channels(env, tree, ress=None):
    """(顶点位置, uv0, 三角形, triSlots, 原因)；通道口径全部来自 geom_dump。"""
    vd = tree["m_VertexData"]
    n = int(vd["m_VertexCount"])
    tris, spans, why = index_tris(tree, n)
    pos = uv = None
    data = bytes(vd["m_DataSize"])
    try:
        if not data:
            ress = res_index(env) if ress is None else ress
            data = mesh_mod._external_buffer(env, tree, ress)
            if data is None:
                return None, None, tris, spans, (why or
                                                  "没有顶点数据（既无内联流也无 m_StreamData）")
        ch = geom_dump.norm_channels(vd["m_Channels"], len(data), n)
        offs, strides, _total = geom_dump.layout(ch, n)
        pos = geom_dump.chan_val(ch, 0, offs, strides, data, n)
        raw = geom_dump.chan_val(ch, 4, offs, strides, data, n)
        uv_ch = next((c for c in ch if int(c.get("channel", -1)) == 4), None)
        if raw is not None and np.isfinite(raw).all():
            if float(np.abs(raw).max()) <= 1.0001:
                uv = np.round(raw, 6)               # 已是归一化浮点，不能再除 65535
            elif uv_ch is not None and int(uv_ch.get("format") or 0) == 0:
                uv = np.round(raw / 65535.0, 6)     # format 0 = kUInt16 归一化
            else:
                uv = np.round(raw, 6)
    except (KeyError, ValueError, mesh_mod.MeshError) as e:
        return pos, None, tris, spans, (why or "uv0 读不出：%s（三角形仍可用）" % e)
    return pos, uv, tris, spans, why


def all_meshes_of(env):
    """包内所有 Mesh（含 prefab 之外的那份拷贝）：名字 -> 三角形 / uv / 顶点数。"""
    out = {}
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        tree = o.read_typetree()
        name = tree.get("m_Name")
        if not name:
            continue
        try:
            pos, uv, tris, spans, _why = mesh_channels(env, tree)
        except Exception:                           # noqa: BLE001 - 解不出的外置流
            continue
        if tris is None:
            continue
        out[name] = {"tris": tris.tolist(), "triSlots": spans,
                     "uv0": (uv.tolist() if uv is not None else None),
                     "nverts": (0 if pos is None else len(pos))}
    return out


def meshfilter_by_path(host):
    """静态件的网格挂在同节点的 MeshFilter 上：`{节点路径: mesh path_id}`。"""
    from tools.hcr import snapshot as snap_build
    out = {}
    for o in host.env.objects:
        if o.type.name != "MeshFilter":
            continue
        t = o.read_typetree()
        node = host.graph.node_of_go(_pp(t.get("m_GameObject")))
        mid = _pp(t.get("m_Mesh"))
        if node is not None and mid:
            out[snap_build.node_path(host.graph, node.pid)] = mid
    return out


def dump_texture(obj, out_dir, slug_name):
    """转储包内贴图像素（不改尺寸、不做色彩解释）；解不出记 decoded=false + 原因。"""
    from PIL import Image
    os.makedirs(out_dir, exist_ok=True)
    fname = SLUG.sub("_", slug_name) + ".png"
    path = os.path.join(out_dir, fname)
    why = None
    try:
        pic = obj.read().image
        if pic is None or not isinstance(pic, Image.Image):
            return fname, False, "read().image 不是 PIL 图像"
        if pic.mode not in ("RGB", "RGBA"):
            pic = pic.convert("RGBA")
        pic.save(path)
        return fname, True, None
    except Exception as e:                          # noqa: BLE001 - 格式解不出只留证据
        why = "%s: %s" % (type(e).__name__, e)
        try:
            t = obj.read()
            data = getattr(getattr(t, "m_ImageData", None), "data", None)
            size = getattr(t, "m_Size", None)
            if data and size and all(size.get(k) for k in ("x", "y")):
                w, h = int(size["x"]), int(size["y"])
                arr = np.frombuffer(bytes(data), dtype=np.uint8)
                if arr.size == w * h * 4:
                    Image.fromarray(arr.reshape(h, w, 4), "RGBA").save(path)
                    return fname, True, None
                return fname, False, "raw m_ImageData 长度 %d != %dx%d x4" % (arr.size, w, h)
        except Exception as e2:                     # noqa: BLE001
            why = "%s / fallback %s: %s" % (why, type(e2).__name__, e2)
        return fname, False, why


def main_texture_name(row):
    """列表行里这件自己的主色图名（`MainTex` 列）。"""
    v = row.get("MainTex") if hasattr(row, "get") else (row or {}).get("MainTex")
    return v if v and v != "0" else None


def material_fallback(row, game, bundle_rel, textures, out_dir, snap_json):
    """列表行 `MatAB` + `MatData` 指向的材质包：解析出材质槽 -> 贴图 uri（uri 落在快照目录的 matsrc/）。

    `oo_base` 的头/脸件在包内没有材质（材质按列表行注入），`bo_head[0]` 的 `MatAB=chara/mm_base.unity3d`
    / `MatData=cf_m_head_00` 指的是 `lif_main_skin_head`。这里只读材质包自己的 `Material` +
    `Texture2D`，与 `tools.hcr.material.material_info` 同一口径。
    """
    if row is None:
        return None
    rel = str(row.get("MatAB") or "").strip()
    name = str(row.get("MatData") or "").strip()
    if not rel or rel == "0" or not name or name == "0":
        return None
    rel = rel.replace("\\", "/")
    path = os.path.join(game, rel if rel.startswith("abdata") else os.path.join("abdata", rel))
    if not os.path.isfile(path):
        return None
    layer = os.path.join(os.path.dirname(os.path.abspath(snap_json)), "matsrc")
    tex = {t.get("name"): t for t in (textures or []) if t.get("uri")}
    try:
        host = open_host(path)
    except Exception:                               # noqa: BLE001 - 材质包读不了就不补
        return None
    for o in host.env.objects:
        if o.type.name != "Texture2D":
            continue
        tn = o.read_typetree().get("m_Name")
        if not tn or tn in tex:
            continue
        fname, ok, _why = dump_texture(o, layer, str(tn))
        if ok:
            tex[tn] = {"name": tn, "uri": os.path.relpath(os.path.join(layer, fname),
                                                          os.path.dirname(os.path.abspath(snap_json)))}
    for o in host.env.objects:
        if o.type.name != "Material":
            continue
        t = o.read_typetree()
        if t.get("m_Name") != name:
            continue
        info = material_mod.material_info(t, host.objs, host.containers)
        props, used = {}, {}
        for prop, d in info["textures"].items():
            tn = d.get("texture")
            if not tn or str(tn).startswith("<") or tn not in tex or not tex[tn]["uri"]:
                continue
            props[prop] = tex[tn]["uri"]
            used[prop] = {"texture": tn, "uri": tex[tn]["uri"]}
        if not used:
            return None
        return {"material": name, "shader": info["shader"], "source": rel, "props": props,
                "textures": used, "main": main_texture_name(row)}
    return None


def list_row_for(bundle, game, site=None):
    """在列表链里找这个包对应的行（按 MainAB 文件名匹配）：只用于材质兜底，匹配不到返回 None。"""
    if not os.path.isdir(os.path.join(game or "", "abdata", "list", "characustom")):
        return None
    base = os.path.basename(bundle).lower()
    cat = site["category"] if site else None
    try:
        db = lists_mod.ListDB(game).load_all()
    except Exception:                               # noqa: BLE001 - 列表读不了就不兜底
        return None
    best = None
    for cid, table in db.tables.items():
        name = lists_mod.CATEGORY_NAME.get(cid, str(cid))
        for _rid, row in table.items():
            rel = str(row.get("MainAB") or "").replace("\\", "/")
            if rel.rsplit("/", 1)[-1].lower() != base:
                continue
            if name == cat:
                return row
            best = best or row
    return best


def prefab_of(host, site=None, want=None):
    """包里的 prefab 根（无父节点的 GameObject）：`--prefab` 优先，其次按部位名匹配。

    原版包用 `p_` 前缀，社区 mod 不保证（如 Graf 头的根就叫 `Bremarton_Head_00`）：
    先按 `p_` 前缀找，找不到时整包只有一个根就直接用它。
    """
    roots = []
    for o in host.env.objects:
        if o.type.name != "GameObject":
            continue
        nm = o.read_typetree().get("m_Name") or ""
        node = host.graph.node_of_go(o.path_id)
        if node is not None and node.father:
            continue
        roots.append(nm)
    names = [n for n in roots if str(n).startswith("p_")]
    if want:
        if want in roots:
            return want, names or roots
        if len(roots) == 1:                 # 部位默认 prefab 是原版的；mod 包只有自己一个根
            return roots[0], roots
        raise InputError("包里没有名为 %r 的 prefab 根（候选：%s）"
                         % (want, ",".join(sorted(names or roots)) or "无"))
    if len(names) == 1:
        return names[0], names
    if not names:
        if len(roots) == 1:
            return roots[0], roots
        raise InputError("包里没有 p_ 开头的 prefab 根，用 --prefab 指定")
    hit = [n for n in names if site and (site["id"] in n.lower())]
    if len(hit) == 1:
        return hit[0], names
    return None, names


def dump_textures(s, host, out_json, tex_dir=None):
    """包内 `Texture2D` 原样落 PNG（`<快照名>.tex/`，可用 `tex_dir` 指定已有目录），
    填 `textures[].uri/decoded` 与材质槽 uri。"""
    out_dir = (os.path.abspath(tex_dir) if tex_dir
               else os.path.splitext(os.path.abspath(out_json))[0] + ".tex")
    objs, env = host.objs, host.env
    tex_id = {}
    for o in env.objects:
        if o.type.name == "Texture2D":
            tex_id.setdefault(o.read_typetree().get("m_Name"), o.path_id)
    dumped = {}
    for t in s.get("textures") or []:
        pid = tex_id.get(t.get("name"))
        if pid is None:
            t["uri"], t["decoded"] = None, False
            t["decodeError"] = "包内没有这个名字的 Texture2D（贴图在别的包里）"
            continue
        if pid not in dumped:
            dumped[pid] = dump_texture(objs[pid], out_dir, "%s._%s" % (t.get("name"), pid))
        fname, ok, why = dumped[pid]
        t["decoded"] = ok
        t["uri"] = (os.path.relpath(os.path.join(out_dir, fname),
                                    os.path.dirname(os.path.abspath(out_json))) if ok else None)
        t["source"] = "bundle Texture2D read().image -> PNG (RGBA, no resample)"
        if not ok:
            t["decodeError"] = why
    by_key = {(t.get("materialName"), t.get("property")): t for t in s.get("textures") or []}
    for m in s.get("materials") or []:
        env_tex = (m.get("properties") or {}).get("texenv") or {}
        for prop, v in list(env_tex.items()):
            if isinstance(v, str) and v:
                env_tex[prop] = {"texture": v, "uri": (by_key.get((m.get("name"), prop))
                                                       or {}).get("uri")}
            elif not v:
                env_tex[prop] = None
    return out_dir


def fill_geometry(s, host):
    """逐件补三角形 / uv0 / 顶点：同名多段网格换段解、色块 uv 记参考、静态件走 MeshFilter。"""
    objs, env = host.objs, host.env
    mesh_name, mesh_all = {}, {}
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        nm = o.read_typetree().get("m_Name")
        if not nm:
            continue
        mesh_name.setdefault(nm, o.path_id)
        mesh_all.setdefault(nm, []).append(o.path_id)
    mf_pid = meshfilter_by_path(host)
    cache, all_meshes, st = {}, None, {"meshes": 0, "indexed": 0, "uv": 0, "verts": 0,
                                       "unindexed": [], "why": {}}

    def channels(pid):
        if pid not in cache:
            cache[pid] = mesh_channels(env, objs[pid].read_typetree(), None)
        return cache[pid]

    for n in s.get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer")
        if not r:
            continue
        mid = mesh_name.get(r.get("sharedMesh")) or mf_pid.get(n.get("path") or "")
        if mid is None or mid not in objs:
            st["unindexed"].append(r.get("sharedMesh"))
            st["why"][r.get("sharedMesh") or n.get("path")] = "包内没有这个 Mesh"
            continue
        r["sharedMesh"] = objs[mid].read_typetree().get("m_Name")
        pos, uv, tris, spans, why = channels(mid)
        n_target = len(r.get("skinnedVerticesWorld") or []) or (0 if pos is None else len(pos))
        bad = uv is None or not np.isfinite(uv).all() or (
            len(uv) and float(np.abs(uv - uv[0]).max()) < 1e-6)
        for alt in mesh_all.get(r["sharedMesh"]) or []:          # 同名多段流：换一段再解
            if alt == mid or not bad:
                continue
            p2, u2, t2, sp2, w2 = channels(alt)
            if u2 is None or not len(u2) or (p2 is not None and n_target and len(p2) != n_target):
                continue
            pos, uv, tris, spans, why, bad = p2 or pos, u2, t2, sp2, w2, False
            st["why"][r["sharedMesh"]] = "同名网格的另一段（顶点数 %d）" % len(u2)
        if uv is not None and bad:
            st["why"][r["sharedMesh"]] = "uv0 全等/非有限（解错段）"
            uv = None
        duv = None
        if uv is not None and uv.size:
            umin = np.minimum(np.percentile(uv, 1, axis=0), uv[0])
            if float(np.max(np.percentile(uv, 99, axis=0) - umin)) < 0.02:
                duv = np.asarray(uv, np.float64)                 # 色块坐标：只用于认形状
                uv = None
                st["why"][r["sharedMesh"]] = "uv0 是色块坐标，贴图按参考色铺"
        if tris is not None:
            r["triangles"] = tris.tolist()
            r["triSlots"] = spans
            r["triDecode"] = "m_IndexBuffer + m_SubMeshes"
        if uv is not None:
            r["uv0"] = np.round(uv, 6).tolist()
        if duv is not None:
            r["uv0Ref"] = np.round(duv, 6).tolist()
        if uv is None and duv is None and r.get("triangles"):
            all_meshes = all_meshes_of(env) if all_meshes is None else all_meshes
            got = all_meshes.get(r["sharedMesh"]) or {}
            if got.get("uv0") is not None and got.get("nverts") == n_target:
                r["uv0Ref"] = got["uv0"]
                r["triangles"] = got["tris"]
                r["triSlots"] = got["triSlots"]
                r["triDecode"] = ("同一份网格在包内另有拷贝（prefab 外的那份），用它的 index 与 uv"
                                  "（形状一致、非猜测）")
                st["why"][r["sharedMesh"]] = "本段没有 uv0，用包内同名拷贝的 uv 作参考色"
        if pos is not None:
            if r.get("type") == "MeshRenderer" or not r.get("skinnedVerticesWorld"):
                r["verticesLocal"] = np.round(pos, 6).tolist()
                r["localToWorld"] = r.get("localToWorld") or n.get("localToWorld")
            else:
                r["allVerticesWorld"] = np.round(pos, 6).tolist()
            r["allVertexCount"] = int(len(pos))
        if why:
            r["triWhy"] = why
        st["meshes"] += 1
        st["indexed"] += int(tris is not None)
        st["uv"] += int(uv is not None)
        st["verts"] += int(pos is not None)
        if tris is None:
            st["unindexed"].append(r["sharedMesh"])
            st["why"][r["sharedMesh"]] = why or "没有可用三角形"
    s["source"]["geometry"] = st
    return st


def inject_material(s, row, game, out_json):
    """列表行材质兜底：包内没有材质（或槽里全空）时按 `MatAB`/`MatData` 注入材质与贴图。"""
    names = [(n.get("renderer") or n.get("meshRenderer") or {}).get("sharedMaterialNames")
             for n in s.get("nodes") or [] if (n.get("renderer") or n.get("meshRenderer"))]
    empty = any(not nm or None in nm for nm in names)
    if row is None or not empty:
        s["source"]["materialInjection"] = None
        return None
    out_dir = os.path.splitext(os.path.abspath(out_json))[0] + ".tex"
    injected = material_fallback(row, game, s["source"].get("bundleRel") or "", s["textures"],
                                 out_dir, out_json)
    if not injected:
        s["source"]["materialInjection"] = None
        return None

    def _abs(rel):
        return os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(out_json)), rel))

    for prop, d in injected["textures"].items():
        base = os.path.splitext(os.path.basename(d["uri"]))[0]
        s.setdefault("textures", []).append({
            "materialName": injected["material"], "property": prop, "name": base,
            "uri": d["uri"], "decoded": True, "source": "MatAB Texture2D -> PNG",
            "fromMaterialAB": injected["source"]})
    main = injected["main"]
    s.setdefault("materials", []).append({
        "name": injected["material"], "shaderName": injected["shader"], "shaderKeywords": [],
        "renderQueue": None, "enabledKeywords": [], "propertySourceIsOffline": True,
        "properties": {"floats": {}, "texenv": {
            (k if k != main else "_Main_texture"): {"texture": os.path.basename(v), "uri": v}
            for k, v in injected["props"].items()}}})
    s.setdefault("materials", []).append({
        "name": injected["material"], "shaderName": injected["shader"], "shaderKeywords": [],
        "renderQueue": None, "enabledKeywords": [], "propertySourceIsOffline": True,
        "properties": {"floats": {}, "texenv": {k: {"texture": os.path.basename(v), "uri": v}
                                                for k, v in injected["props"].items()}}})
    for n in s.get("nodes") or []:
        blk = n.get("renderer") or n.get("meshRenderer")
        if blk is not None and (not blk.get("sharedMaterialNames")
                                or None in blk["sharedMaterialNames"]):
            blk["sharedMaterialNames"] = [injected["material"]] * max(
                1, len(blk.get("sharedMaterialNames") or []))
            blk["materialInjected"] = True
    s["source"]["materialInjection"] = {
        "material": injected["material"], "shader": injected["shader"], "from": injected["source"],
        "listRow": {"MatAB": row.get("MatAB"), "MatData": injected["material"]},
        "properties": sorted(injected["props"])}
    return injected


def export_bundle(bundle, out_json, site=None, prefab=None, game=None, state=None, tex_dir=None):
    """包 -> 出图快照（JSON + 同目录 `<名>.tex/` 贴图像素）；返回快照文件路径。

    `state` 透传给 `tools.hcr.snapshot.build`（默认态施加钩子，见 `tools/face_state.py`）；
    `tex_dir` 让施加后的那份快照复用已有贴图目录，不重复转储同一批像素。
    """
    bundle = os.path.abspath(bundle)
    if not os.path.isfile(bundle):
        raise InputError("包不存在：%s" % bundle)
    game = game or os.environ.get("HC_ROOT", r"D:\game_copy\HC")
    host = open_host(bundle)
    row = None
    want = prefab or (site.get("prefab") if site and site.get("prefabFixed") else None)
    name, roots = prefab_of(host, site, want)
    if name is None:                                # 多个根：按列表行的 MainData 再试一次
        row = list_row_for(bundle, game, site)
        cand = row.get("MainData") if row is not None else None
        if cand not in roots:
            raise InputError("包里多个 prefab 根（%s），用 --prefab 指定（列表行 MainData=%r）"
                             % (",".join(sorted(roots)), cand))
        name = cand
    s = snap_mod.build(bundle, name, game, state=state)
    s["source"]["prefabCandidates"] = roots
    if site:
        s["source"]["site"] = site["id"]
    if row is None:
        row = list_row_for(bundle, game, site)
    if row is not None:
        s["source"]["listRow"] = {str(k): v for k, v in row.values.items()}
        s["source"]["bundleRel"] = row.get("MainAB")
        s["source"]["category"] = (s["source"].get("category")
                                   or lists_mod.CATEGORY_NAME.get(row.category)
                                   or (site["category"] if site else None))
    os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
    dump_textures(s, host, out_json, tex_dir)
    fill_geometry(s, host)
    inject_material(s, row, game, out_json)
    return write_json(s, out_json)


def bundle_geometry(bundle, meshes):
    """按 `source.bundle` 离线补三角形 / uv0 / 顶点（缺什么补什么）-> {mesh: (pos, uv, tris, spans)}。

    只读包里的 Mesh 对象；补不出的件留给调用方记 `UNRULEABLE`，不猜索引。
    """
    want = {m for m in meshes if m}
    if not want:
        return {}
    host = open_host(bundle)
    out = {}
    for o in host.env.objects:
        if o.type.name != "Mesh":
            continue
        tree = o.read_typetree()
        name = tree.get("m_Name")
        if name not in want:
            continue
        try:
            pos, uv, tris, spans, _why = mesh_channels(host.env, tree)
        except Exception:                           # noqa: BLE001 - 外置流解不出
            continue
        out[name] = (pos, uv, tris, spans)
    return out
