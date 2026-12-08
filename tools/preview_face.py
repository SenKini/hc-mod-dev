# -*- coding: utf-8 -*-
"""面部验收出图：按件分层的 RGBA 光栅 + 游戏口径的层合成。

与 `preview_render.compose` 的单 z-buffer 不同：脸/眼白/虹膜/眼睑是**不透明层**，睫毛/眉是
**透明卡片**。透明卡片的透明像素不能挡住后面的皮肤，所以这里按层光栅，再做深度测试 + alpha
混合；所有层都落一张 PNG（分层图可选），并给出每件的可见像素、贴图、颜色与几何读数。

贴图来源两层：
1. 包内材质（mod 自带，`lif_main_acs` 的 `_Main_texture` / 各面部 shader 的专用槽）；
2. 包内没有材质时，按列表行 + `mm_base.unity3d` 的默认材质补（原版头、只换网格的 mod）。

透明口径按件定义（`OPAQUE`）：皮肤/牙/眼白/眼睑用不透明，睫毛/眉用纹理 alpha。花火头的
`cf_eyelid_01_00` alpha 全 0 但 RGB 里有泪滴和眼线，所以眼睑必须走不透明——这也是这里不
用“纹理 alpha 统一当透明度”的原因。原版头补默认资源时，眼睑贴图是纯肤色掩膜、补上去只会
在眼周糊出色块，按 `RESOURCE[...]["skip"]` 跳过。
"""
import json
import os

import numpy as np
from PIL import Image

import preview_render as pr
import preview_snapshot as ps
from tools.hcr import lists as lists_mod
from tools.hcr import material as material_mod
from tools.hcr.snapshot import Bundle
from preview_decode import dump_texture

ROLE = {
    "cf_O_face": "skin",
    "cf_O_tooth": "tooth",
    "cf_O_mayuge": "brow",
    "cf_O_eyelash_up": "lash",
    "cf_O_eyelash_dw": "lash",
    "cf_O_eyelid": "eyelid",
    "cf_O_hitomi_L": "eye",
    "cf_O_hitomi_R": "eye",
}
ORDER = {"skin": 0, "tooth": 1, "eye": 2, "eyelid": 3, "lash": 4, "brow": 5, "other": 6}
OPAQUE = {"skin", "tooth", "eye", "eyelid"}
EXPECTED = {"skin": 1, "eye": 2, "brow": 1, "lash": 1}

# 原版头缺材质时，按这个表补默认材质 + 列表行贴图（行可被 --preset 覆盖）
RESOURCE = {
    "cf_O_mayuge": {"cat": "mt_eyebrow", "col": "EyebrowTex", "prop": "_eyebrow_texture",
                    "mat": "cf_m_mayuge_00", "color": [0.30, 0.22, 0.16, 1.0]},
    "cf_O_eyelash_up": {"cat": "mt_eyeline_up", "col": "EyelineUpTex",
                        "prop": "_Eyelash_up_texture", "mat": "cf_m_eyelash_up_00",
                        "color": [0.10, 0.09, 0.09, 1.0], "maskFill": True},
    "cf_O_eyelid": {"cat": "mt_eyelid", "col": "EyelidTex", "prop": "_Eyelid_texture",
                    "mat": "cf_m_eyelid_00", "color": [0.96, 0.83, 0.78, 1.0],
                    "skip": True},
    "cf_O_hitomi_L": {"cat": "mt_eye", "col": "EyeTex", "prop": "_Eye_mask",
                      "mat": "cf_m_hitomi_00_L", "color": [0.55, 0.40, 0.33, 1.0]},
    "cf_O_hitomi_R": {"cat": "mt_eye", "col": "EyeTex", "prop": "_Eye_mask",
                      "mat": "cf_m_hitomi_00_R", "color": [0.55, 0.40, 0.33, 1.0]},
    "cf_O_tooth": {"mat": "cf_m_tooth", "color": [0.97, 0.95, 0.92, 1.0]},
}

DEFAULT_PRESET = {
    "rows": {"mt_eyebrow": 0, "mt_eyeline_up": 0, "mt_eyelid": 1, "mt_eye": 0},
    "material": "chara/mm_base.unity3d",
}


class FaceError(Exception):
    pass


_REF_CACHE = {}


def shapes_amp(shapes):
    """shapes 的形变幅度：任一 frame 任一顶点位置增量非 0 即为活（返回 True）。

    `shapes` 是 `mesh.decode_shapes` 的产物（[{name, frames:[{indices, deltas}]}]）。全 0（或
    各 frame `vertexCount=0`、无顶点）即「表情死形」——通道名都在但没有任何位移，游戏里表情不驱动。
    """
    for c in shapes or []:
        for fr in c.get("frames") or []:
            for d in fr.get("deltas") or []:
                if any(abs(float(v)) > 1e-9 for v in d):
                    return True
    return False


def degen_of(verts):
    """网格是否「真退化」：顶点去重后只剩 1 点，或 bbox extent 三轴全 0（塌成一点/一线/一面）。

    `verts` 为 (N,3) 坐标（rest 或蒙皮后皆可——塌缩点经刚变换/同点 LBS 仍是一点）。空/取不到 → 不判退化。
    """
    if verts is None or len(verts) == 0:
        return False
    v = np.atleast_2d(np.asarray(verts, dtype=np.float64))
    uniq = np.unique(np.round(v, 6), axis=0)
    ext = v.max(0) - v.min(0)
    return len(uniq) <= 1 or bool(np.all(ext <= 1e-6))


def reference(game, name="oo_base.unity3d"):
    """原版头参照（门禁比对用）：`cf_O_face` 表情通道名 + 形变幅度 + 头骨架 `cf_J_*` 骨名。

    读 `D:\\game_copy\\HC\\abdata\\chara\\oo_base.unity3d`（`game` 默认 HC 根），通道名走
    `mesh.decode_shapes`（`m.m_Shapes.channels`），骨名走场景图里全部 `cf_J_*` 节点。参照读的是
    固定资产，不受 `NO_BUNDLE` 约束；读不到就给空集，调用方据此跳过对应判据（不假判 PASS）。
    """
    path = os.path.join(game or ps.DEFAULT_GAME, "abdata", "chara", name)
    if path in _REF_CACHE:
        return _REF_CACHE[path]
    shapes, bones, amp = [], [], False
    degen = {}                                    # 头部件名 -> 原版是否退化（真值=非退化才可对比）
    if os.path.isfile(path):
        try:
            b = Bundle(path)
            for m in b.meshes().values():
                if m.name and m.name not in degen and m.positions is not None \
                        and str(m.name).startswith(("cf_O_", "o_")):
                    degen[m.name] = degen_of(m.positions)
                if m.name == "cf_O_face":
                    shapes = [c.get("name") for c in (m.shapes or []) if c.get("name")]
                    amp = shapes_amp(m.shapes)
            for n in b.graph.nodes.values():
                if n.name and str(n.name).startswith("cf_J_"):
                    bones.append(n.name)
        except Exception:                           # noqa: BLE001 - 参照读不出只记空集
            shapes, bones, amp = [], [], False
    _REF_CACHE[path] = {"path": path, "shapes": shapes, "bones": sorted(set(bones)),
                        "shape_amp": amp, "degen": degen}
    return _REF_CACHE[path]


def mod_part_verts(snap):
    """mod 侧各头部件名 -> 包内 rest 顶点（`verticesLocal`，与参照 `md.positions` 同口径），供退化比对。"""
    out = {}
    for n in ((snap.data.get("nodes") or []) if snap is not None else []):
        r = n.get("renderer") or n.get("meshRenderer") or {}
        nm = r.get("sharedMesh")
        if nm and nm not in out and r.get("verticesLocal"):
            out[nm] = np.asarray(r["verticesLocal"], dtype=np.float64)
    return out


def mod_shape_names(layers):
    """mod 侧 `cf_O_face` 的表情通道名（从快照 mesh 的 shapes 字段取）。"""
    for layer in layers:
        if layer["part"].name == "cf_O_face":
            return [c.get("name") for c in (layer["part"].shapes or []) if c.get("name")]
    return None


def mod_face_shapes(layers):
    """mod 侧 `cf_O_face` 的完整 shapes（含各 frame deltas），无则 None。"""
    for layer in layers:
        if layer["part"].name == "cf_O_face":
            return layer["part"].shapes or []
    return None


def mod_bone_names(snap):
    """mod 侧头骨架 `cf_J_*` 骨名（快照节点路径尾名）。"""
    out = set()
    for n in (snap.data.get("nodes") or []):
        tail = (n.get("path") or "").rsplit("/", 1)[-1]
        if tail.startswith("cf_J_"):
            out.add(tail)
    return out


def preset_of(path=None):
    """默认预设 + （可选）JSON 覆盖：`rows` / `material`。"""
    preset = json.loads(json.dumps(DEFAULT_PRESET))
    if path:
        with open(path, encoding="utf-8") as fp:
            doc = json.load(fp)
        for key in ("rows", "material"):
            if key in doc:
                if isinstance(doc[key], dict) and isinstance(preset.get(key), dict):
                    preset[key].update(doc[key])
                else:
                    preset[key] = doc[key]
    return preset


class FaceTextures(object):
    """跨包取贴图：`mm_base` 的默认材质 + 列表行指向的贴图包，落 PNG 到 `<out>/face_tex/`。"""

    def __init__(self, game, out_dir, preset):
        self.game = game
        self.dir = os.path.join(out_dir, "face_tex")
        self.preset = preset
        self.db = lists_mod.ListDB(game).load_all()
        self._b = {}
        self._mats = {}
        self._tex = {}

    def _bundle(self, rel):
        rel = str(rel or "").replace("\\", "/")
        if not rel or rel == "0":
            return None
        if rel not in self._b:
            path = lists_mod.ab_file(self.game, rel)
            self._b[rel] = Bundle(path) if os.path.isfile(path) else None
        return self._b[rel]

    def _dump(self, bundle, name):
        key = (bundle.path, name)
        if key in self._tex:
            return self._tex[key]
        out = None
        for o in bundle.env.objects:
            if o.type.name != "Texture2D":
                continue
            if o.read_typetree().get("m_Name") == name:
                fname, ok, _why = dump_texture(o, self.dir, "%s._%s" % (name, o.path_id))
                if ok:
                    out = os.path.join(self.dir, fname)
                break
        self._tex[key] = out
        return out

    def material(self, name):
        """`mm_base.unity3d` 里的默认面部材质：已有贴图 + 颜色 + 浮点。"""
        if name in self._mats:
            return self._mats[name]
        bundle = self._bundle(self.preset.get("material") or DEFAULT_PRESET["material"])
        out = {"textures": {}, "colors": {}, "floats": {}, "shader": None}
        if bundle is not None:
            for o in bundle.env.objects:
                if o.type.name != "Material":
                    continue
                tree = o.read_typetree()
                if tree.get("m_Name") != name:
                    continue
                info = material_mod.material_info(tree, bundle.objs, bundle.containers)
                for prop, desc in info["textures"].items():
                    tn = (desc or {}).get("texture")
                    if tn and not str(tn).startswith("<"):
                        path = self._dump(bundle, tn)
                        if path:
                            out["textures"][prop] = path
                out["colors"] = info["colors"]
                out["floats"] = info["floats"]
                out["shader"] = info["shader"]
                break
        self._mats[name] = out
        return out

    def row(self, cat):
        rid = (self.preset.get("rows") or {}).get(cat)
        if rid is not None:
            return self.db.get(cat, rid)
        for row_id in sorted(self.db.category(cat)):
            row = self.db.get(cat, row_id)
            if row is not None:
                return row
        return None

    def row_texture(self, row, col):
        name = str((row.get(col) if row else "") or "").strip()
        if not name or name == "0":
            return None, None
        bundle = self._bundle(row.get("MainAB"))
        if bundle is None:
            return None, None
        return name, self._dump(bundle, name)


def slots_of(snap, part):
    """包内槽 -> [{material, tex, color, floats}]；取不到材质的槽留空。"""
    out = []
    for mname, props in part.slots:
        tex = {k: v for k, v in (props or {}).items()
               if v and os.path.isfile(v) and "_normal" not in k.lower()}
        color = (snap.material_color.get(mname) or {}).get("_Color")
        if color is None:
            color = (snap.material_color.get(mname) or {}).get("_BaseColor")
        out.append({"material": mname, "tex": tex, "color": color,
                    "colors": snap.material_color.get(mname) or {},
                    "floats": snap.material_float.get(mname) or {}})
    return out


def resolve_slots(part, res):
    """包内没有可用贴图时补默认面部材质 + 列表行贴图；`None` = 这个件不参与出图。"""
    spec = RESOURCE.get(part.name)
    if not spec:
        return None, "none"
    if spec.get("skip"):
        return None, "skip"
    mat = res.material(spec["mat"])
    tex = dict(mat["textures"])
    texname = None
    if spec.get("cat"):
        texname, path = res.row_texture(res.row(spec["cat"]), spec["col"])
        if path:
            tex[spec["prop"]] = path
    if not tex:
        return None, "none"
    color = spec.get("color") or (mat["colors"] or {}).get("_Color")
    return [{"material": spec["mat"], "tex": tex, "color": color,
             "colors": mat["colors"], "floats": mat["floats"],
             "maskFill": bool(spec.get("maskFill")), "rowTexture": texname}], "preset"


def build(parts, snap, res):
    """快照件 -> 面部层（含补齐的默认材质）。

    原版头按列表行给每个件注入了同一张头皮材质（`materialInjected`），五官件不能沿用；
    mod 自己指定的材质（含把五官烘焙进脸贴图的写法）一律按包的材质出图，不覆盖。
    """
    injected = set()
    for _n, r in snap.nodes():
        if r.get("materialInjected") and r.get("sharedMesh"):
            injected.add(r["sharedMesh"])
    layers = []
    for part in parts:
        role = ROLE.get(part.name, "other")
        slots = slots_of(snap, part)
        picked = {ps.pick_texture(s.get("tex") or {})[1] for s in slots}
        picked.discard(None)
        source = "bundle"
        if role not in ("skin", "tooth") and (not picked or part.name in injected):
            fixed, fixed_source = resolve_slots(part, res)
            if fixed is None:
                slots, source = [], fixed_source
            else:
                slots, source = fixed, fixed_source
        layers.append({"part": part, "role": role, "slots": slots, "source": source,
                       "shader": snap.material_shader.get(slots[0]["material"]) if slots else None,
                       "tints": []})
    return sorted(layers, key=lambda l: (ORDER.get(l["role"], 99), l["part"].name))


def _tint(slot):
    c = slot.get("color")
    if not c:
        return np.array([1.0, 1.0, 1.0, 1.0])
    return np.asarray(c[:4], dtype=np.float64)


def _representative(tex):
    """贴图非白区的平均色：原版头的 UV 落在白板上，靠这个还原肤色/线色。"""
    a = np.asarray(tex.convert("RGB"), dtype=np.float64)
    ok = a.min(2) < 235
    return a[ok].mean(0) if ok.any() else a.reshape(-1, 3).mean(0)


def _eye_color(rgb, role, slot, prop):
    """`_Eye_mask` 是无眼色的通道掩膜：按「眼白 / 虹膜 / 瞳孔」三态压成近似色。

    原版头没有角色卡眼色时只能给基线观感；mod 自带 `_Main_texture` 的眼不走这里。
    """
    if role != "eye" or prop != "_Eye_mask":
        return rgb
    cols = slot.get("colors") or {}
    iris = cols.get("_Eye_color_01") or cols.get("_eye_color_01") or [0.62, 0.45, 0.36, 1.0]
    iris = np.asarray(iris[:3], dtype=np.float64) * 255.0
    a = np.clip(rgb, 0, 255) / 255.0
    red = np.clip(a[:, 0] - np.maximum(a[:, 1], a[:, 2]), 0.0, 1.0)[:, None]
    out = 255.0 * (1.0 - red) + iris[None, :] * red
    out[a.max(1) < 0.2] = 0.0
    return out


def _layer_rgba(layer, snap, cam):
    """单件独立 z-buffer 光栅：返回 RGB、alpha、深度与覆盖掩码。"""
    part = layer["part"]
    W, H = cam.W, cam.H
    rb = pr.raster([part], cam, cull_back=True)
    img = np.zeros((H, W, 3))
    alp = np.zeros((H, W))
    seen = np.zeros((H, W), dtype=bool)
    for idx, slot in enumerate(layer["slots"]):
        _prop, path = ps.pick_texture(slot.get("tex") or {})
        if not path:
            continue
        tex = snap.texture(path)
        if tex is None:
            continue
        a, b = part.tri_range(idx)
        if b <= a:
            continue
        sx, sy, _sz = cam.project(part.verts)
        X, Y = sx[part.tris], sy[part.tris]
        fi, ti, wt = pr.covered(X[a:b], Y[a:b], rb["idbuf"], 0, W, H, rb["tribuf"], a)
        if fi is None:
            continue
        uv = part.uv[part.tris[ti + a]]
        uu = np.clip(wt[:, 0:1] * uv[:, 0] + wt[:, 1:2] * uv[:, 1] + wt[:, 2:3] * uv[:, 2],
                     0, 1)
        sm = pr._sample(tex, uu)
        tint = _tint(slot)
        rgb = np.clip(sm[:, :3], 0, 255) * tint[:3]
        alpha = np.clip(sm[:, 3] / 255.0, 0, 1) * tint[3]
        if slot.get("maskFill"):
            # 默认面部资源是通道掩膜（RGB 选颜色），形状看 alpha、颜色填固定色，避免彩虹边
            cov = np.clip(sm[:, 3] / 255.0, 0, 1) * (rgb.max(1) > 5)
            rgb = np.tile(tint[:3] * 255.0, (len(cov), 1))
            alpha = cov * tint[3]
        rgb = _eye_color(rgb, layer["role"], slot, _prop)
        if layer["role"] in OPAQUE:
            alpha = np.ones_like(alpha)
            pale = rgb.min(1) > 235
            if pale.mean() > 0.9:            # 白板贴图：按代表色平涂（原版头）
                rgb = np.where(pale[:, None], _representative(tex), rgb)
        if layer["source"] == "bundle":
            # 游戏把 `_Main_texture` 再乘一遍 lerp(_Main_color_01, _Main_color_02, mask.g)
            cols = slot.get("colors")
            mg = pr.mask_green(snap, (slot.get("tex") or {}).get("_Main_color_mask"), uu)
            rgb = pr.apply_color_slots(rgb, cols, mg)
            mult = pr.color_slot_tint(cols, mg)
            if mult is not None:
                # mult 无掩膜时是 (3,) 常量因子（每像素同色）、有掩膜时是 (N,3)；
                # atleast_2d 保证两种都按行平均成 (3,) 主色，不再被压成标量。
                layer["tints"].append(np.mean(np.atleast_2d(mult), 0))
        flat, flata, flatseen = img.reshape(-1, 3), alp.reshape(-1), seen.reshape(-1)
        flat[fi] = rgb
        flata[fi] = alpha
        flatseen[fi] = True
    if layer["tints"]:
        layer["mainTint"] = np.round(np.mean(np.stack(layer["tints"]), 0), 4).tolist()
    return {"rgb": img, "alpha": alp, "seen": seen, "z": rb["zbuf"]}


def composite(layers, snap, cam):
    """不透明层按深度、透明层按顺序 + 深度测试 + alpha 混合。"""
    W, H = cam.W, cam.H
    out = np.zeros((H, W, 3))
    alpha = np.zeros((H, W))
    depth = np.full((H, W), np.inf)
    vis = {}
    bufs = {}
    for layer in layers:
        buf = _layer_rgba(layer, snap, cam)
        bufs[layer["part"].name] = buf
    for layer in [l for l in layers if l["role"] in OPAQUE]:
        buf = bufs[layer["part"].name]
        m = buf["seen"] & (buf["z"] < depth)
        out[m] = buf["rgb"][m]
        alpha[m] = 1.0
        depth[m] = buf["z"][m]
        vis[layer["part"].name] = m
    for layer in [l for l in layers if l["role"] not in OPAQUE]:
        buf = bufs[layer["part"].name]
        m = buf["seen"] & (buf["z"] < depth - 1e-4)
        a = np.clip(buf["alpha"], 0, 1)
        src = buf["rgb"] * a[:, :, None]
        out[m] = src[m] + out[m] * (1.0 - a[m])[:, None]
        alpha[m] = 1.0
        vis[layer["part"].name] = m & (a > 0.01)
    # 合成边界之外用白底，和其余预览图一致
    return out, alpha, vis, bufs


def _mean_rgb(img, mask):
    if mask is None or not mask.any():
        return None
    return [round(float(v), 1) for v in img[mask].mean(0)]


def _delta(rgb, ref):
    if not rgb or not ref:
        return None
    return round(float(np.linalg.norm(np.asarray(rgb) - np.asarray(ref))), 1)


def render_face(snap, site, view, size, out_png, res, base=None, layers_dir=None, camera=None):
    prefab = site.get("prefab")
    src = (snap.data.get("source") or {}).get("prefab")
    if src and not any((n.get("path") or "").startswith(prefab + "/")
                       for n in snap.data.get("nodes") or []):
        prefab = src
    parts = snap.parts(prefab=prefab, meshes=site.get("meshes"), role="sample", base=base)
    if not parts:
        parts = snap.parts(prefab=prefab, meshes=None, role="sample", base=base)
    if not parts:
        raise FaceError("%s 在快照里没有可渲染件" % site["id"])
    layers = build(parts, snap, res)
    if camera is not None:
        # 真值机位（口径同 render）：投影复用 preview_render.TruthCamera，不另写
        cam = camera
        cam.W, cam.H = size[0], size[1]
    else:
        target, _unit = pr.aim(site, [l["part"] for l in layers], view)
        if _unit is None:
            target[0] = pr.lateral(site, view, [l["part"] for l in layers])
        cam = pr.Camera(view, size[0], size[1], target, 0.55)
    out, alpha, vis, bufs = composite(layers, snap, cam)
    out = np.where(alpha[:, :, None] > 0, out, 255.0)
    pr.save(np.clip(out, 0, 255).astype(np.uint8), out_png)
    if layers_dir:
        os.makedirs(layers_dir, exist_ok=True)
        for layer in layers:
            buf = bufs[layer["part"].name]
            rgba = np.zeros((cam.H, cam.W, 4), dtype=np.uint8)
            rgba[..., :3] = np.clip(buf["rgb"], 0, 255).astype(np.uint8)
            rgba[..., 3] = (np.clip(buf["alpha"], 0, 1) * 255).astype(np.uint8)
            Image.fromarray(rgba, "RGBA").save(
                os.path.join(layers_dir, "%s.png" % layer["part"].name))
    return out, vis, bufs, layers, cam


def report(layers, vis, out, cam, view, size, out_json, meta=None, snap=None):
    skin_mask = vis.get("cf_O_face")
    skin_rgb = _mean_rgb(out, skin_mask)
    items = []
    for layer in layers:
        name = layer["part"].name
        mask = vis.get(name)
        rgb = _mean_rgb(out, mask)
        item = {"name": name, "role": layer["role"], "source": layer["source"],
                "mainTint": layer.get("mainTint"), "shader": layer.get("shader"),
                "verts": int(len(layer["part"].verts)),
                "tris": int(len(layer["part"].tris)),
                "visiblePixels": int(mask.sum()) if mask is not None else 0,
                "coverage": round(float(mask.sum()) / max(1, skin_mask.sum()), 4)
                if mask is not None and skin_mask is not None else None,
                "meanRGB": rgb, "deltaE": _delta(rgb, skin_rgb),
                "textures": textures_of(layer)}
        items.append(item)
    eyes = [p for p in layers if p["role"] == "eye"]
    ipd_mm = sym_mm = None
    if len(eyes) == 2:
        c = {p["part"].name: p["part"].verts.mean(0) for p in eyes}
        if "cf_O_hitomi_L" in c and "cf_O_hitomi_R" in c:
            L, R = c["cf_O_hitomi_L"], c["cf_O_hitomi_R"]
            ipd_mm = round(float(np.linalg.norm(L - R)) * 1000, 1)
            sym_mm = round(abs(float(L[0] + R[0])) * 1000, 2)
    hidden = list((meta or {}).get("hidden") or [])
    hidden_names = {os.path.basename(h.get("path") or "") for h in hidden}
    hidden_roles = {ROLE.get(n) for n in hidden_names} - {None}
    checks = []
    by_role = {}
    for item in items:
        by_role.setdefault(item["role"], []).append(item)
    for role, need in EXPECTED.items():
        if role in hidden_roles:                  # 包内就关着：由 face.hidden 报，不重复报遮挡
            continue
        got = [i for i in by_role.get(role, []) if i["visiblePixels"] > 0]
        if len(got) < need and view == "front":   # 侧视被鼻梁/脸挡住是正常遮挡
            checks.append({"code": "face.layer.%s" % role, "level": "REVIEW",
                           "message": "有 %d 个 %s 件不可见（可能烘焙在脸贴图里，看合成图确认）"
                                      % (need - len(got), role)})
    feature_px = sum(i["visiblePixels"] for i in items
                     if i["role"] in ("brow", "lash", "eye"))
    if feature_px == 0 and not (hidden_roles & {"brow", "lash", "eye"}):
        checks.append({"code": "face.flat", "level": "HARD",
                       "message": "眉/睫/眼全部不可见：面部只有皮肤（五官缺失）"})
    for item in items:
        if item["role"] in ("other", "tooth"):
            continue
        if not item["textures"] and item["visiblePixels"] > 0:
            checks.append({"code": "face.texture.%s" % item["name"], "level": "HARD",
                           "message": "%s 没有可用贴图" % item["name"]})
        if item["role"] in ("brow", "lash", "eye") and item["visiblePixels"] > 0 \
                and item["deltaE"] is not None and item["deltaE"] < 8.0:
            checks.append({"code": "face.sameColor.%s" % item["name"], "level": "HARD",
                           "message": "%s 与肤色几乎同色（ΔRGB %.1f），五官不可辨"
                                      % (item["name"], item["deltaE"])})
    tinted = [i for i in items if i.get("mainTint")
              and max(abs(float(v) - 1.0) for v in i["mainTint"]) > 0.02]
    if tinted:
        tint = tinted[0]["mainTint"]
        checks.append({"code": "face.colorSlot", "level": "HARD",
                       "message": "%s 的颜色槽没置白（主色 ×(%.2f, %.2f, %.2f)）：游戏会在贴图上"
                                  "二次上色，出图已按游戏口径乘上；建包时 _Main_color_01..04 应置白"
                                  % ("、".join(sorted(i["name"] for i in tinted)),
                                     tint[0], tint[1], tint[2])})
    if hidden:
        checks.append({"code": "face.hidden", "level": "HARD",
                       "message": "包内这些件是关着的（%s）：游戏里一个像素都不画，出图已按游戏口径剔除；"
                                  "原版头这些件全是开的"
                                  % "、".join("%s:%s" % (os.path.basename(h["path"]), h["why"])
                                              for h in hidden)})
    want_shader = {"skin": ("lif_main_skin_head",),
                   "tooth": ("lif_main_acs", "lif_main_skin_head"),
                   "eye": ("lif_main_eye",), "eyelid": ("lif_main_eyelid",),
                   "lash": ("lif_main_eyelash_up",), "brow": ("lif_main_eyebrow",)}
    wrong = ["%s=%s（应 %s）" % (i["name"], i["shader"], "/".join(want_shader[i["role"]]))
             for i in items if i.get("shader") and i["role"] in want_shader
             and i["shader"] not in want_shader[i["role"]]]
    if wrong:
        checks.append({"code": "face.shader", "level": "HARD",
                       "message": "头部件的 shader 不是游戏的面部 shader：%s —— 游戏的面部管线"
                                  "（_Create_jm_main_skin_head / _FaceTex / _Eye_mask）只驱动原版那几支，"
                                  "脸贴图合成与皮肤着色都不会按脸部口径走（配件 shader 还会吃颜色槽）"
                                  % "、".join(wrong)})
    ref = reference((meta or {}).get("game"))
    if ref["shapes"]:
        mod_shapes = set(mod_shape_names(layers) or [])
        miss = [s for s in ref["shapes"] if s not in mod_shapes]
        if miss:
            checks.append({"code": "face.shape", "level": "HARD",
                           "message": "cf_O_face 缺 %d 个原版表情通道（%s）：游戏按名/索引驱动表情"
                                      "（face.eye_f00_* 13 + face.kuti_f00_* 40），缺通道 = 表情崩坏；"
                                      "原版 %s 共 %d 名，mod 须全含（顺序可不同）"
                                      % (len(miss), "、".join(miss[:10]) + ("…" if len(miss) > 10 else ""),
                                         os.path.basename(ref["path"]), len(ref["shapes"]))})
    face_shapes = mod_face_shapes(layers)
    if ref.get("shape_amp") and face_shapes is not None:
        nchan = len(face_shapes)
        if nchan and not shapes_amp(face_shapes):
            checks.append({"code": "face.shapeAmp", "level": "HARD",
                           "message": "cf_O_face 有 %d 个表情通道但全部 deltas 恒 0（原版非 0）："
                                      "通道名齐、形变数据空=表情死形，游戏里表情滑杆推满也无位移；"
                                      "须按原版各通道写入顶点位置增量（参照 %s）"
                                      % (nchan, os.path.basename(ref["path"]))})
    if ref["bones"] and snap is not None:
        mod_bones = mod_bone_names(snap)
        miss = [b for b in ref["bones"] if b not in mod_bones]
        if miss:
            checks.append({"code": "face.bones", "level": "HARD",
                           "message": "头骨架缺 %d 根原版 cf_J_* 骨（%s）：游戏用同一张骨表驱动任何头模的"
                                      "脸型滑杆（cf_J_FaceBase..cf_J_EarLow_R），缺骨 = 脸型失效或撕裂；"
                                      "原版 %s 共 %d 根，mod 须全含"
                                      % (len(miss), "、".join(miss[:10]) + ("…" if len(miss) > 10 else ""),
                                         os.path.basename(ref["path"]), len(ref["bones"]))})
    ref_degen = ref.get("degen") or {}
    if ref_degen:
        bad = [nm for nm, v in mod_part_verts(snap).items()
               if ref_degen.get(nm) is False and degen_of(v)]
        if bad:
            checks.append({"code": "face.degen", "level": "HARD",
                           "message": "头部件网格包内真退化（顶点全坍一点 / bbox extent 全 0）：%s——原版"
                                      "同名件非退化，退化件游戏里渲染成不可见/畸形，须按原版拓扑写有效顶点（参照 %s）"
                                      % ("、".join(sorted(bad)[:10]) + ("…" if len(bad) > 10 else ""),
                                         os.path.basename(ref["path"]))})
    if ipd_mm is not None and feature_px > 0 and not (40.0 <= ipd_mm <= 120.0):
        checks.append({"code": "face.ipd", "level": "REVIEW",
                       "message": "瞳距 %.1f mm 超出 40–120 mm" % ipd_mm})
    if sym_mm is not None and feature_px > 0 and sym_mm > 2.0:
        checks.append({"code": "face.symmetry", "level": "REVIEW",
                       "message": "左右眼球质心镜像偏差 %.2f mm" % sym_mm})
    head = None
    if layers:
        pts = np.vstack([l["part"].verts for l in layers])
        ext = pts.max(0) - pts.min(0)
        head = {"bboxM": [round(float(v), 4) for v in ext],
                "verts": int(sum(len(l["part"].verts) for l in layers)),
                "tris": int(sum(len(l["part"].tris) for l in layers)),
                "partCount": len(layers)}
    doc = {"site": "head", "view": view, "size": list(size),
           "parts": items,
           "geometry": {"ipdMm": ipd_mm, "eyeMirrorMm": sym_mm, "head": head},
           "checks": checks,
           "level": "HARD" if any(c["level"] == "HARD" for c in checks) else
                    ("REVIEW" if checks else "PASS")}
    doc.update(meta or {})
    with open(out_json, "w", encoding="utf-8") as fp:
        json.dump(doc, fp, ensure_ascii=False, indent=1, sort_keys=True)
    return doc


def compare(runs, ref_paths):
    """与参照 `face_<视角>.json` 对表：头型包围盒、瞳距、逐件可见像素与颜色。"""
    refs = {}
    for path in ref_paths or []:
        with open(path, encoding="utf-8") as fp:
            doc = json.load(fp)
        for r in doc.get("views") or [doc]:
            refs.setdefault(r.get("view"), (path, r))
    out = []
    for doc in runs:
        hit = refs.get(doc["view"])
        if not hit:
            continue
        path, ref = hit
        checks, rows = [], []
        front = doc["view"] == "front"   # 侧视可见面不同，像素/颜色只有正视可比
        by_name = {i["name"]: i for i in ref.get("parts") or []}
        for item in doc["parts"]:
            r = by_name.get(item["name"])
            if not r:
                continue
            row = {"name": item["name"], "px": item["visiblePixels"],
                   "refPx": r.get("visiblePixels")}
            if r.get("meanRGB") and item.get("meanRGB"):
                row["dRGB"] = round(float(np.linalg.norm(
                    np.asarray(item["meanRGB"]) - np.asarray(r["meanRGB"]))), 1)
            if not front:
                rows.append(row)
                continue
            feature = ROLE.get(item["name"], "other") in ("skin", "eye", "brow", "lash")
            if feature and r.get("visiblePixels", 0) > 0 and item["visiblePixels"] == 0:
                checks.append({"code": "compare.lost.%s" % item["name"], "level": "HARD",
                               "message": "%s 在参照里可见（%d px），这里 0 px"
                                          % (item["name"], r["visiblePixels"])})
            elif row.get("dRGB", 0) > 60:
                checks.append({"code": "compare.color.%s" % item["name"], "level": "REVIEW",
                               "message": "%s 与参照平均色差 ΔRGB %.1f"
                                          % (item["name"], row["dRGB"])})
            rows.append(row)
        g1, g2 = doc["geometry"], ref.get("geometry") or {}
        h1, h2 = g1.get("head") or {}, g2.get("head") or {}
        d_bbox = None
        if h1.get("bboxM") and h2.get("bboxM"):
            d_bbox = [round(abs(a - b) * 1000, 1)  # mm
                      for a, b in zip(h1["bboxM"], h2["bboxM"])]
            rel = max(abs(a - b) / max(b, 1e-6) for a, b in zip(h1["bboxM"], h2["bboxM"]))
            if front and rel > 0.2:
                checks.append({"code": "compare.bbox", "level": "REVIEW",
                               "message": "头型包围盒与参照差 %s mm（>20%%）" % d_bbox})
        d_ipd = None
        if g1.get("ipdMm") and g2.get("ipdMm"):
            d_ipd = round(abs(g1["ipdMm"] - g2["ipdMm"]), 1)
            if front and d_ipd > 10.0:
                checks.append({"code": "compare.ipd", "level": "REVIEW",
                               "message": "瞳距与参照差 %.1f mm（>10 mm）" % d_ipd})
        out.append({"view": doc["view"], "reference": os.path.abspath(path),
                    "bboxDeltaMm": d_bbox, "ipdDeltaMm": d_ipd,
                    "parts": rows, "checks": checks})
    return out


def textures_of(layer):
    """该层实际参与出图的主贴图（按文件去重），不是材质里全部 texenv。"""
    out, index = [], {}
    for slot in layer["slots"]:
        prop, path = ps.pick_texture(slot.get("tex") or {})
        if not path:
            continue
        base = os.path.basename(path)
        if base in index:
            index[base]["alsoFrom"].append([slot.get("material"), prop])
            continue
        item = {"material": slot.get("material"), "property": prop, "file": base,
                "source": layer["source"], "alsoFrom": []}
        try:
            img = Image.open(path).convert("RGBA")
            item["size"] = list(img.size)
            arr = np.asarray(img)
            item["alphaCoverage"] = round(float((arr[..., 3] > 10).mean()), 4)
        except (OSError, ValueError):
            pass
        if slot.get("rowTexture"):
            item["rowTexture"] = slot["rowTexture"]
        out.append(item)
        index[base] = item
    return out