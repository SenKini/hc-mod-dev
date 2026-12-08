# -*- coding: utf-8 -*-
"""快照层：快照 JSON 的读取、部位识别、骨架摆放（`hc_preview render` 的数据面）。

出图（`preview_render` / `preview_fit`）只吃这里给出的快照与件；把包读成快照在
`preview_decode.export_bundle`。顶点通道解码一律复用 `tools/hcr/**` + `tools/geom_dump.py`
的唯一通道表，本模块不另写一份。

`NO_BUNDLE` 打开时（`--snapshot` 输入），任何 `.unity3d` 的读取都抛 `BundleForbidden`；
`BUNDLE_READS` 记录本进程真正打开过的包，写进 `preview.json` 留证。
"""
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_GAME = os.environ.get("HC_ROOT", r"D:\game_copy\HC")
SKIN = (214, 182, 160)
BG = (255, 255, 255)
SAMPLE = (200, 40, 40)
BODY = (40, 90, 200)
HEAT_SCALE = 0.08                 # 热力图满量程：±8 cm
# 参照快照（body.json / head.json / bones_*.json）的默认目录。
REFERENCE_DIR = os.path.join(ROOT, "work", "view", "snap")
MODES = ("game", "texture", "flat", "heat", "nofill")

NO_BUNDLE = [False]               # --snapshot 输入：禁止打开任何 .unity3d
BUNDLE_READS = []                 # 本进程真正打开过的包（留证用）


class BundleForbidden(RuntimeError):
    """快照模式试图打开包。"""


class InputError(SystemExit):
    """输入错误（退出码 3）。

    `code = 3`：argparse 的 SystemExit(2) 与本工具的输入错误区分开。
    """

    def __init__(self, msg):
        SystemExit.__init__(self, msg)
        self.code = 3


def open_host(path):
    """唯一的包入口（`tools.hcr.snapshot.Bundle`）；快照模式下被 `NO_BUNDLE` 拦住。"""
    path = os.path.abspath(path)
    if NO_BUNDLE[0]:
        raise BundleForbidden("快照输入不打开任何 .unity3d（被拒：%s）" % path)
    if path not in BUNDLE_READS:
        BUNDLE_READS.append(path)
    from tools.hcr import snapshot as snap_mod
    return snap_mod.Bundle(path)


# --------------------------------------------------------------------------- 六类部位
# `anchor` 说清这一类件的顶点在哪个空间：
#   none  素体/服装：顶点本来就在角色空间（布在角色坐标下 authored）
#   fit   鞋：与本包骨骼同名，用同名骨骼刚性拟合摆回角色空间
#   head  头/饰品/头发：顶点是头骨局部坐标（头骨原点在 y≈1.45 处），借素体骨架的 cf_j_head 摆回
SITES = [
    {"part": "body", "id": "body", "category": "bo_head", "row": 0, "label": "素体",
     "prefab": "p_cf_jm_body_00", "meshes": ["o_body", "o_nail_foot"], "prefabFixed": True,
     "anchor": "none"},
    {"part": "head", "id": "head", "category": "bo_head", "row": 0, "label": "头/脸",
     "prefab": "p_cf_jm_head_00", "prefabFixed": True,
     "meshes": ["cf_O_face", "cf_O_mayuge", "cf_O_eyelash_up", "cf_O_eyelid",
                "cf_O_hitomi_L", "cf_O_hitomi_R", "cf_O_tooth"], "anchor": "head"},
    {"part": "cloth", "id": "cloth", "category": "co_top", "row": 1, "label": "服装",
     "anchor": "none"},
    {"part": "shoes", "id": "shoes", "category": "co_shoes", "row": 1, "label": "鞋",
     "anchor": "fit"},
    {"part": "acc", "id": "acc", "category": "ao_head", "row": 5, "label": "饰品",
     "anchor": "head"},
    {"part": "hair", "id": "hair", "category": "bo_hair_f", "row": 1, "label": "头发",
     "anchor": "head"},
]
SITE = {s["id"]: s for s in SITES}

CLOTH_WORDS = ("top", "bot", "glove", "sock", "panst", "bra", "shorts", "cloth", "dress",
               "skirt")


def site_from_text(text):
    """`--site` 的部位名（body/head/cloth/shoes/acc/hair）；认不出返回 None。"""
    return SITE.get(str(text or "").strip().lower())


def site_of_bundle(bundle, prefab=None, meshes=None):
    """`--bundle` 的部位识别：文件名 / prefab -> 目录段 -> 网格名；认不出返回 None。

    文件名优先：HC 把鞋也放在 `.../cloth/` 下，先看目录会把 `hanabi_shoes01.unity3d`
    判成 cloth，机位就按胸高摆，默认预览里鞋只剩一小块。
    """
    for txt in (os.path.basename(bundle), prefab):
        low = str(txt or "").lower()
        if not low:
            continue
        if "hair" in low:
            return SITE["hair"]
        if "shoes" in low or "kutu" in low:
            return SITE["shoes"]
        if "acs" in low or "ao_head" in low or "ao_face" in low or "ao_neck" in low \
                or "ao_waist" in low or "mask" in low:
            return SITE["acc"]
        if "jm_body" in low:
            return SITE["body"]
        if "jm_head" in low or "face" in low:
            return SITE["head"]
        if any(w in low for w in CLOTH_WORDS) or low.startswith("co_"):
            return SITE["cloth"]
    segs = os.path.dirname(os.path.abspath(bundle)).replace("\\", "/").split("/")
    for s in reversed(segs):
        if s.lower() in SITE:
            return SITE[s.lower()]
    for m in meshes or []:
        low = str(m or "").lower()
        if "hair" in low:
            return SITE["hair"]
        if "acs" in low:
            return SITE["acc"]
    return None


def load_snapshot(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
    return path


def site_of_snapshot(path):
    """快照属于哪一类部位：`source.site` -> `source.category` -> prefab / 包名。"""
    src = (load_snapshot(path).get("source") or {})
    if src.get("site") in SITE:
        return SITE[src["site"]]
    cat = str(src.get("category") or "")
    for t in SITES:
        if t["category"] == cat:
            return t
    for prefix, sid in (("bo_head", "body"), ("co_top", "cloth"), ("co_shoes", "shoes"),
                        ("ao_", "acc"), ("bo_hair", "hair")):
        if cat.startswith(prefix):
            return SITE[sid]
    got = site_of_bundle(src.get("bundle") or "", src.get("prefab"),
                         [n.get("sharedMesh") for n in (src.get("meshHint") or [])])
    if got:
        return got
    raise InputError("认不出 %s 属于哪类部位（source.category=%r、prefab=%r）；用 --site 强制"
                     % (path, cat, src.get("prefab")))


# --------------------------------------------------------------------------- 快照读取
class Part(object):
    __slots__ = ("name", "nodePath", "verts", "tris", "slots", "tint", "uv", "spans", "role",
                 "frame", "texPath", "texImg", "shapes", "boneNames")

    def __init__(self, name, node_path, verts, tris, slots, tint, uv, spans, role, frame=None,
                 shapes=None, boneNames=None):
        self.name = name
        self.nodePath = node_path
        self.verts = verts
        self.tris = tris
        self.slots = slots
        self.tint = tint
        self.uv = uv
        self.spans = spans
        self.role = role
        self.frame = frame
        self.texPath = None
        self.texImg = None
        self.shapes = shapes or []
        self.boneNames = boneNames or []

    def tri_range(self, slot):
        if self.spans and slot < len(self.spans):
            a, n = self.spans[slot]
            return a, a + n
        return (0, len(self.tris)) if slot == 0 else (0, 0)


def _mat(rows):
    return None if not rows else np.asarray(rows, dtype=np.float64).reshape(4, 4)


def _mat16(m):
    return [float(m[i, j]) for i in range(4) for j in range(4)]


def _pp(ref):
    return int((ref or {}).get("m_PathID", 0) or 0)


def _flat(value):
    a = np.asarray(value or [], dtype=np.float64)
    return a.reshape(-1, 3) if a.ndim == 1 and a.size else a


def filled_verts(r):
    """全部顶点的位置（不是只有带权重的那些）；两者对不上就返回 None（宁可不出图）。"""
    world = r.get("skinnedVerticesWorld")
    if not world and not r.get("allVerticesWorld"):
        return None
    n = r.get("allVertexCount") or r.get("bakeMeshVertexCount") or r.get("vertexCount")
    if not n:
        return np.asarray(world, dtype=np.float64) if world is not None else None
    n = int(n)
    if n == len(world or []):
        return np.asarray(world, dtype=np.float64)
    ok = r.get("allVerticesWorld")
    if not ok or len(ok) != n:
        return None
    return np.asarray(ok, dtype=np.float64)


def node_geom(r, frame=None):
    """渲染器块 -> (verts, tris, uv0, triSlots)；取不到的给 None（不猜）。"""
    verts = None
    if r.get("allVerticesWorld"):
        verts = filled_verts(r)
    elif r.get("skinnedVerticesWorld"):
        verts = np.asarray(r["skinnedVerticesWorld"], dtype=np.float64)
    elif r.get("verticesLocal"):
        local = np.asarray(r["verticesLocal"], dtype=np.float64)
        m = _mat(r.get("localToWorld"))
        verts = local if m is None else (local @ m[:3, :3].T + m[:3, 3])
    if verts is not None and verts.size and frame is not None:
        verts = verts @ frame[:3, :3].T + frame[:3, 3]
    tris = r.get("triangles")
    tris = None if not tris else np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    uv = r.get("uv0")
    uv = None if not uv else np.asarray(uv, dtype=np.float64).reshape(-1, 2)
    if uv is None and r.get("uv0Ref"):
        uv = np.asarray(r["uv0Ref"], dtype=np.float64).reshape(-1, 2)   # 参考色：形状对、颜色是整图分布
    if uv is not None and verts is not None and len(uv) != len(verts):
        uv = None                          # uv 与顶点不同源时宁可不贴图
    spans = None
    if r.get("triSlots") and tris is not None:
        spans = [(int(s[1]), int(s[2])) for s in r["triSlots"] if int(s[2]) > 0]
        if sum(cnt for _a, cnt in spans) != len(tris):
            spans = None
    return verts, tris, uv, spans


def _hidden_reason(n, r):
    """游戏为什么不画这个件：GO 关着，或 Renderer 关着（快照缺字段时当可见）。"""
    if n.get("activeSelf") is False:
        return "activeSelf=False"
    if n.get("activeInHierarchy") is False:
        return "activeInHierarchy=False"
    if r.get("enabled") is False:
        return "renderer.enabled=False"
    return None


class Snapshot(object):
    """一份出图快照（JSON + 同目录的贴图像素）。"""

    def __init__(self, path, data=None):
        self.path = os.path.abspath(path)
        self.dir = os.path.dirname(self.path)
        self.data = data if data is not None else load_snapshot(path)
        self.skipped = set()
        self._tex = {}
        self.materials = {}
        self.material_color = {}
        self.material_float = {}
        self.material_shader = {}
        self.hidden = []
        for m in self.data.get("materials") or []:
            name = m.get("name")
            props = m.get("properties") or {}
            self.material_shader[name] = m.get("shaderName")
            self.material_color[name] = props.get("colors") or {}
            self.material_float[name] = props.get("floats") or {}
            tex = {}
            for prop, desc in ((m.get("properties") or {}).get("texenv") or {}).items():
                tex[prop] = desc if isinstance(desc, dict) else (
                    {"texture": desc, "uri": None} if desc else None)
            self.materials[m.get("name")] = tex
        self.textures = self.data.get("materialsWithTextures") or {}

    def tex_path(self, uri):
        return os.path.normpath(os.path.join(self.dir, uri)) if uri else None

    def texture(self, path):
        if path not in self._tex:
            from PIL import Image
            try:
                self._tex[path] = Image.open(path).convert("RGBA")
            except (OSError, ValueError):
                self._tex[path] = None
        return self._tex[path]

    def nodes(self, prefab=None, meshes=None):
        """快照里带渲染器、且有三角形的节点（`prefab` / `meshes` 为过滤器）。"""
        for n in self.data.get("nodes") or []:
            r = n.get("renderer") or n.get("meshRenderer")
            if not r or not r.get("triangles"):
                continue
            path = n.get("path") or ""
            if prefab and path != prefab and not path.startswith(prefab + "/"):
                continue
            if meshes and r.get("sharedMesh") not in meshes:
                continue
            yield n, r

    def parts(self, prefab=None, meshes=None, role="sample", tint=None, base=None):
        out = []
        for n, r in self.nodes(prefab, meshes):
            why = _hidden_reason(n, r)
            if why:
                key = (n.get("path") or "", role)
                if key not in {(h["path"], h["role"]) for h in self.hidden}:
                    self.hidden.append({"path": n.get("path") or "",
                                        "mesh": r.get("sharedMesh"), "role": role, "why": why})
                    print("  HIDE     %-28s 包内 %s，游戏不画"
                          % (os.path.basename(str(r.get("sharedMesh") or n.get("path") or "")),
                             why))
                continue
            frame, note = None, None
            if base:
                own = {}
                for p, m in zip(r.get("bonePaths") or [], r.get("boneLocalToWorld") or []):
                    if m:
                        own[p.rsplit("/", 1)[-1]] = np.asarray(m, dtype=np.float64).reshape(4, 4)
                node = _mat(n.get("localToWorld"))
                if node is not None:
                    own.setdefault("__node__", node)
                frame, note = frame_of(own, base, (r.get("sharedMesh") or ""))
                if frame is None and (r.get("skinnedVerticesWorld") or r.get("allVerticesWorld")):
                    frame, note = np.eye(4), {"framed": True, "frame": "identity"}
                if not (note or {}).get("framed"):
                    print("  UNFRAMED %-28s %s"
                          % (os.path.basename(n.get("path") or ""), (note or {}).get("reason")))
            verts, tris, uv, spans = node_geom(r, frame)
            if verts is None or tris is None or len(tris) == 0:
                continue
            if len(tris) < 3 or float(np.abs(verts.max(0) - verts.min(0)).max()) < 1e-6:
                key = r.get("sharedMesh") or n.get("path") or ""
                if key not in self.skipped:
                    self.skipped.add(key)
                    print("  SKIP     %-28s 退化件（%d 个三角形、包围盒 %.1e m），不参与出图"
                          % (os.path.basename(str(key)), len(tris),
                             float(np.abs(verts.max(0) - verts.min(0)).max())))
                continue
            slots = []
            for mname in r.get("sharedMaterialNames") or []:
                props = {}
                for prop, desc in (self.materials.get(mname) or {}).items():
                    if (desc or {}).get("uri"):
                        props[prop] = self.tex_path(desc["uri"])
                if not props:
                    for prop, p in (self.textures or {}).get(mname, {}).items():
                        props[prop] = p
                slots.append((mname, props))
            out.append(Part(r.get("sharedMesh") or n.get("path"), n.get("path") or "", verts,
                            tris, slots, tint or SAMPLE, uv, spans, role, note,
                            shapes=r.get("shapes"), boneNames=r.get("boneNames")))
        return out


def pick_texture(props):
    """材质槽里取哪张贴图（与各线 shader 的主色槽口径一致）；法线图不当颜色用。"""
    for key in ("_Main_texture", "_Create_main_texture", "_Create_jm_main_skin_head",
                "_Main_color_mask", "_Hair_color_mask", "_Detail_mask_02", "_Detail_mask_01",
                "_BaseMap", "_Mat_cap_01", "_Matcap_mask", "_md_02", "_md_01"):
        if props.get(key):
            return key, props[key]
    for key in sorted(props):
        if props[key] and "_normal" not in key.lower():
            return key, props[key]
    return None, None


# --------------------------------------------------------------------------- 骨架摆放
def rigid_fit(own, base, keys):
    """配对骨的平移量用闭式解（Kabsch）拟合刚性摆放，避免本包局部旋转把框带歪。"""
    P = np.asarray([own[k][:3, 3] for k in keys], dtype=np.float64)
    Q = np.asarray([base[k][:3, 3] for k in keys], dtype=np.float64)
    pc, qc = P.mean(0), Q.mean(0)
    U, _S, Vt = np.linalg.svd((P - pc).T.dot(Q - qc))
    d = np.sign(np.linalg.det(Vt.T.dot(U.T)))
    R = Vt.T.dot(np.diag([1.0, 1.0, d])).dot(U.T)
    t = qc - R.dot(pc)
    M = np.eye(4)
    M[:3, :3], M[:3, 3] = R, t
    return M, {"framed": True, "how": "刚性拟合（H_base · H_given⁻¹，同名骨）",
               "bones": int(len(P)), "spread": float(np.abs(Q - (P.dot(R.T) + t)).max())}


def frame_of(own, base, mesh=""):
    """本件 -> 角色空间的摆放矩阵：同名骨骼刚性拟合 > 容器节点 > 借素体头骨。"""
    keys = [k for k in own if k in base and k != "__node__"]
    if len(keys) >= 3:
        return rigid_fit(own, base, keys)
    for tail in ("n_c", "N_move", "n_head", "N_head"):
        if tail in base and tail in own:
            M = base[tail].copy()
            return M, {"framed": True, "bone": tail, "how": "容器节点世界矩阵", "bones": 0,
                       "spread": 0.0}
    if "cf_j_head" in base:
        M = base["cf_j_head"].copy()
        return M, {"framed": True, "how": "素体头骨（cf_j_head）世界矩阵", "bone": "cf_j_head",
                   "bones": len(keys), "spread": 0.0}
    return None, {"framed": False, "reason": "本包与骨架参照没有同名骨骼，且没有 cf_j_head 锚点",
                  "ownBones": list(own)[:6]}


def bone_paths(snap_data):
    """骨架快照 -> {节点尾名: 世界矩阵}。"""
    out = {}
    for n in snap_data.get("nodes") or []:
        if not n.get("localToWorld"):
            continue
        tail = (n.get("path") or "").rsplit("/", 1)[-1]
        out.setdefault(tail, np.asarray(n["localToWorld"], dtype=np.float64).reshape(4, 4))
    return out


def load_frames(site, bones_dir=None, game=None, build=False, write_dir=None):
    """角色空间骨架参照表（`frame_of` 的 base）+ 来源说明。

    素体骨架 `bones_body.json` 是唯一参照（`cf_j_head` 锚点 + 同名骨骼）；缺了就按列表行现解码
    （只有 bundle 输入允许，`NO_BUNDLE` 下抛 `BundleForbidden`）。服装/素体的顶点本来就在角色空间，
    返回 `None` 表示不换算。
    """
    if site["anchor"] == "none":
        return None, {"framed": True, "frame": "identity", "used": None,
                      "reason": "%s 的顶点在角色空间，不换算" % site["id"]}
    path = os.path.join(bones_dir or REFERENCE_DIR, "bones_body.json")
    if os.path.isfile(path):
        return bone_paths(load_snapshot(path)), {"framed": True, "frame": "per-part",
                                                 "used": os.path.relpath(path, ROOT)}
    if NO_BUNDLE[0] or not build:
        return None, {"framed": False, "used": None,
                      "reason": "缺 %s（骨架参照；bundle 输入会自动解码，或 --build-bones 现算）"
                                % path}
    from preview_decode import export_bundle                       # noqa: E402
    from tools.hcr import lists as lists_mod, samples as samples_mod
    game = game or DEFAULT_GAME
    try:
        db = lists_mod.ListDB(game).load_all()
        info = samples_mod.resolve(game, db, {"id": "bo_head", "category": "bo_head", "row": 0})
        export_bundle(info["bundle"], path, SITE["body"], prefab=SITE["body"]["prefab"],
                      game=game)
    except (SystemExit, Exception) as e:            # noqa: BLE001 - 建不出来就如实说
        return None, {"framed": False, "used": None, "reason": "现场解码骨架失败：%s" % e}
    return bone_paths(load_snapshot(path)), {"framed": True, "frame": "per-part",
                                            "used": os.path.relpath(path, ROOT), "built": True}
