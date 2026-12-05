# -*- coding: utf-8 -*-
"""T05 预览器：只吃 `tools/hcr/` 的快照出图；预渲染阶段把包读成快照。

  # 1) 把包读成快照（调用 tools/hcr/ 的同一套解码，补齐出图要用的 index / uv / 贴图像素）
  python tools/hcr_view.py export --all-sites --out work/view/snap
  python tools/hcr_view.py export --category co_top --row 1 --out work/view/snap/cloth.json

  # 2) 出图（常规快照只读 JSON；内核快照没有三角形/顶点时按 `source.bundle` 离线补，不开游戏）
  python tools/hcr_view.py --snapshot <json> --views front,back,left,three --out <dir> \
        [--mode texture|flat|heat|nofill] [--cull back|off] [--xray] [--flat-color R,G,B] \
        [--flat-body-color R,G,B]
  python tools/hcr_view.py --scenes --out work/view                 # 六类部位各出一次
  python tools/hcr_view.py --scenes --sweep --out work/view         # + 四模式 × xray 对照

  # 3) 任意快照出单件（内核/真值快照缺三角形时按 source.bundle 补齐；可套真值相机与骨架）
  python tools/hcr_view.py --snapshot work/kernel/truth-22.json --views front --mode flat \
        --size 1920x1080 --camera work/probe/on/22.json --out work/iou
  python tools/hcr_view.py --snapshot work/kernel/truth-3.json --views front --mode flat \
        --size 1920x1080 [--bones-dir work/view/snap] [--site hair]

可控项：`--mode texture` 包内贴图按 UV 采样；`flat` 每件一色（`--flat-color` 改样本件、
`--flat-body-color` 改身体参照，两者独立）；`heat` 到素体/头
表面的带符号距离（负 = 陷进体内）；`nofill` 只画线框。`--cull back|off` 单面/双面；`--xray` 被遮挡件
半透明。几何取 `renderer.skinnedVerticesWorld` / `verticesLocal×localToWorld`，三角形
`renderer.triangles`（顶点数据 index 通道），UV `renderer.uv0`，贴图 `textures[].uri`
（快照阶段从包内 Texture2D 原样转储）。内核快照只有顶点没有三角形时，按 `source.bundle`
的 Mesh 补 index/UV（离线解码；仍缺就报 `UNRULEABLE`，不拿占位色或猜出来的索引顶替）。
"""
import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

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
XRAY_ALPHA = 0.35
HEAT_SCALE = 0.08                 # 热力图满量程：±8 cm
# 参照件遮挡：头/身参照件与样本件共用同一张深度缓冲，近的挡远的，合成顺序不再决定遮挡。
# 游戏里贴身处的头面会被 BodyMask 挖空（否则帽檐内侧、发根会从头皮里穿出来），这里用"参照件
# 沿视线后移"逼近同一效果：参照面贴到样本面不足这么多米时，让样本露出来。
REFERENCE_DEPTH_BIAS = 0.02
# 参照快照（body.json / head.json / bones_*.json）；`--bones` 没给时按这里取。
REFERENCE_DIR = os.path.join(ROOT, "work", "view", "snap")

# --------------------------------------------------------------------------- 六类部位
# `frame` 给"骨架局部件"（头/饰品/头发/鞋）：这些包的顶点是骨骼局部坐标（头骨原点在 y≈1.45 处，
# 脚骨在 y≈0.03），要沿用父骨骼/身体部件的世界矩阵摆回角色空间：
#   P_world = p_local · (H_base · H_given⁻¹)，H 为同名骨骼的世界矩阵（见 `frame_for`）。
#   素体/服装的顶点本来就在角色空间，直接画。
SITES = [
    {"part": "body", "id": "body", "category": "bo_head", "row": 0, "label": "素体",
     "prefab": "p_cf_jm_body_00", "meshes": ["o_body", "o_nail_foot"], "prefabFixed": True,
     "frame": None},
    {"part": "head", "id": "head", "category": "bo_head", "row": 0, "label": "头/脸",
     "prefab": "p_cf_jm_head_00", "prefabFixed": True,
     "meshes": ["cf_O_face", "cf_O_mayuge", "cf_O_eyelash_up", "cf_O_eyelid",
                "cf_O_hitomi_L", "cf_O_hitomi_R", "cf_O_tooth"], "frame": ("head",)},
    {"part": "cloth", "id": "cloth", "category": "co_top", "row": 1, "label": "服装",
     "frame": None},
    {"part": "shoes", "id": "shoes", "category": "co_shoes", "row": 1, "label": "鞋",
     "frame": ("body", "shoes")},
    {"part": "acc", "id": "acc", "category": "ao_head", "row": 5, "label": "饰品",
     "frame": ("head", "acc")},
    {"part": "hair", "id": "hair", "category": "bo_hair_f", "row": 1, "label": "头发",
     "frame": ("head", "hair")},
]
SITE = {s["id"]: s for s in SITES}

# 真值（work/probe 的 camera 段）未到时的固定机位：透视相机放在 unit 距离、朝 -Z 看，目标
# 水平居中（全视角）或按左右视图各自居中。屏幕 x = W/2 + x_cam·scale/(-z_cam)（y 同理、向下）。
# `scale` = focal（像素），`unit` = 相机到目标的距离，`height` = 目标的世界高度。
# 各部位相机目标高度：素体/服装/鞋按全身取 0.85；头/饰品/头发按其实际包围盒顶部再抬 0.02 m
FALLBACK = {
    "source": "fallback",
    "type": "perspective (focal px, camera on -Z axis)",
    "scale": 1300.0,
    "size": 1024,
    "height": {"body": 1.15, "cloth": 1.15, "shoes": 0.35, "head": 1.45, "acc": 1.45,
               "hair": 1.45},
    "views": {"front": 0.0, "three": 35.0, "left": -90.0, "back": 180.0, "right": -270.0,
              "top": None},
    # 侧视（left/right）把该侧半身放到画面中间；其余视角水平居中
    "lateralCenter": ["left", "right"],
    # 头/饰品/头发把样本件包围盒中心对到画面中心；其余按 height / fitCenter 表
    "fitTop": ["head", "acc", "hair"],
    "fitCenter": {"cloth": 1.15, "shoes": 0.35},
    # 相机离角色的距离（m）：小一点全身才装得进 1024 的画
    "unit": 1.6,
}


def rotation_for(view):
    if view not in FALLBACK["views"]:
        raise SystemExit("未知视角 %s（可选 %s）" % (view, ",".join(FALLBACK["views"])))
    if view == "top":
        return np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)
    a = math.radians(FALLBACK["views"][view])
    return np.array([[math.cos(a), 0.0, math.sin(a)],
                     [0.0, 1.0, 0.0],
                     [-math.sin(a), 0.0, math.cos(a)]])


class Camera(object):
    def __init__(self, view, height=0.85, lateral=0.0):
        self.view = view
        self.R = rotation_for(view)
        self.W = FALLBACK["size"]
        self.H = FALLBACK["size"]
        self.f = FALLBACK["scale"]
        self.unit = FALLBACK["unit"]
        self.target = np.array([lateral if view in FALLBACK["lateralCenter"] else 0.0,
                                float(height), 0.0])

    def project(self, verts, ss=1.0):
        p = (verts - self.target) @ self.R.T
        depth = self.unit - p[:, 2]
        denom = np.maximum(depth, 1e-4)
        sx = self.f * p[:, 0] / denom * ss + self.W * ss / 2.0
        sy = -self.f * p[:, 1] / denom * ss + self.H * ss / 2.0
        return sx, sy, depth

    def describe(self):
        return {"source": FALLBACK["source"], "view": self.view, "type": FALLBACK["type"],
                "target": [float(v) for v in self.target], "focalPx": self.f,
                "cameraDistance": self.unit, "size": [self.W, self.H],
                "turnDeg": FALLBACK["views"][self.view] if self.view != "top" else "top"}


# --------------------------------------------------------------------------- 快照
class Part(object):
    __slots__ = ("name", "nodePath", "verts", "tris", "slots", "tint", "uv", "spans", "role",
                 "frame", "texPath", "texImg")

    def __init__(self, name, node_path, verts, tris, slots, tint, uv, spans, role,
                 frame=None):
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

    def tri_range(self, slot):
        if self.spans and slot < len(self.spans):
            a, n = self.spans[slot]
            return a, a + n
        return (0, len(self.tris)) if slot == 0 else (0, 0)


def _mat(rows):
    return None if not rows else np.asarray(rows, dtype=np.float64).reshape(4, 4)


def static_instances(host, mesh_pid, meshes):
    """刚性件的网格在多个 GameObject 上实例化时，`tools.hcr` 只给共享数据（没有逐实例的
    `verticesLocal` / `localToWorld`）。这里从同一棵场景图取每个实例的世界矩阵与网格顶点：

      P_world = mesh.position · (meshWorld · meshBindpose) = mesh.position · I
    （本 game 的 `bindpose · meshWorld == I`，见 `tools/hcr/mesh.bindposes` 与 selftest
    `skinning.bindpose_x_rest`）。`bindpose · meshWorld` 的残差一并返回，> 1e-3 的实例直接不用。
    返回 [(worldMatrix4x4, vertsLocal, 残差)]。
    """
    out = []
    targets = [pid for pid, o in host.objs.items()
               if o.type.name == "SkinnedMeshRenderer"
               and _pp(o.read_typetree().get("m_Mesh")) == mesh_pid]
    for rend_pid in targets:
        tree = host.objs[rend_pid].read_typetree()
        node = host.graph.node_of_go(_pp(tree.get("m_GameObject")))
        mp = host.objs.get(mesh_pid)
        if node is None or mp is None:
            continue
        bind = None
        for s in meshes:
            if s.pid == mesh_pid:
                bind = s
        if bind is None or bind.positions is None:
            continue
        bp = _first_bindpose(host, mesh_pid)
        resid = float("nan")
        world = node.world
        if bp is not None:
            resid = float(np.abs(bp @ world - np.eye(4)).max())
            if resid > 1e-3:
                continue
        out.append((world, bind.positions, resid))
    return out


def _pp(ref):
    return int((ref or {}).get("m_PathID", 0) or 0)


def _first_bindpose(host, mesh_pid):
    for pid, o in host.objs.items():
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        if _pp(t.get("m_Mesh")) != mesh_pid:
            continue
        bp = t.get("m_BindPose") or []
        if len(bp) != 1:
            return None
        m = np.zeros((4, 4))
        for r in range(4):
            for c in range(4):
                m[r, c] = float(bp[0]["e%d%d" % (r, c)])
        return m
    return None


def filled_verts(r):
    """全部顶点的位置（不是只有带权重的那些）。

    `skinnedVerticesWorld` 里只留了"绑定后能动画"的顶点：头发是 3363/3325、脸是 3446/3264。
    三角形索引指向**全部**顶点，缺的那批位置在包内就是 (0,0,0)，`tools.hcr` 会丢掉，于是贴图
    与几何都错位。这里回到 `Mesh.m_VertexData` 的元数据取顶点数，用 `tools/hcr` 的
    `vertices()` 取全部位置（含索引流 + 外置 .resS）；两者对不上就返回 None，宁可不出图。
    """
    world = r.get("skinnedVerticesWorld")
    if not world and not r.get("allVerticesWorld"):
        return None
    vcount = r.get("allVertexCount") or r.get("bakeMeshVertexCount") or r.get("vertexCount")
    if not vcount:
        return None if world is None else np.asarray(world, dtype=np.float64)
    if int(vcount) == len(world or []):
        return np.asarray(world, dtype=np.float64)
    n = int(vcount)
    ok = r.get("allVerticesWorld")
    if not ok or len(ok) != n:
        return None
    return np.asarray(ok, dtype=np.float64)


def node_geom(r, frame=None):
    """节点 -> (verts, tris, uv0, triSlots)；取不到的给 None（不猜）。

    `frame` 是该部位"包内骨骼世界 → 角色空间"的矩阵（见 `frame_for`），对骨架局部件生效。
    """
    verts = None
    if r.get("allVerticesWorld"):
        verts = filled_verts(r)
    elif r.get("skinnedVerticesWorld"):
        verts = np.asarray(r["skinnedVerticesWorld"], dtype=np.float64)
    elif r.get("verticesLocal"):
        local = np.asarray(r["verticesLocal"], dtype=np.float64)
        m = _mat(r.get("localToWorld"))
        verts = local if m is None else (local @ m[:3, :3].T + m[:3, 3])
    if verts is not None and frame is not None:
        verts = verts @ frame[:3, :3].T + frame[:3, 3]
    tris = r.get("triangles")
    tris = None if not tris else np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    uv = r.get("uv0")
    uv = None if not uv else np.asarray(uv, dtype=np.float64).reshape(-1, 2)
    if uv is None and r.get("uv0Ref"):
        uv = np.asarray(r["uv0Ref"], dtype=np.float64).reshape(-1, 2)   # 参考色：形状对、颜色是整图分布
    if uv is not None and verts is not None and len(uv) != len(verts):
        uv = None          # uv 与顶点不同源时宁可不贴图
    spans = None
    if r.get("triSlots") and tris is not None:
        spans = [(int(s[1]), int(s[2])) for s in r["triSlots"] if int(s[2]) > 0]
        if sum(n for _a, n in spans) != len(tris):
            spans = None
    return verts, tris, uv, spans


class Snapshot(object):
    def __init__(self, path):
        self.path = os.path.abspath(path)
        with open(self.path, "r", encoding="utf-8") as f:
            self.data = json.load(f)
        self.path = os.path.abspath(path)
        self.dir = os.path.dirname(self.path)
        self.materials = {}
        for m in self.data.get("materials") or []:
            tex = {}
            for prop, desc in ((m.get("properties") or {}).get("texenv") or {}).items():
                if isinstance(desc, dict):
                    tex[prop] = desc
                elif desc:
                    tex[prop] = {"texture": desc, "uri": None}
            self.materials[m.get("name")] = tex
        self.textures = self.data.get("materialsWithTextures") or {}
        self._tex = {}

    def tex_path(self, uri):
        return os.path.normpath(os.path.join(self.dir, uri)) if uri else None

    def texture(self, path):
        if path not in self._tex:
            try:
                self._tex[path] = Image.open(path).convert("RGBA")
            except (OSError, ValueError):
                self._tex[path] = None
        return self._tex[path]

    def parts(self, prefab=None, meshes=None, role="sample", tint=None, base=None):
        """部位里的可渲染件。`base` = 角色空间骨架 {路径: 世界矩阵}；给了就按件求包裹矩阵。"""
        out = []
        for n in self.data.get("nodes") or []:
            r = n.get("renderer") or n.get("meshRenderer")
            if not r:
                continue
            raw = base or {}
            hit = [k for k in ("site", "base") if raw.get(k)]
            if hit:
                own_key = "site_" + self.data["source"].get("site", "")
                base = raw.get(own_key) or raw.get(hit[0] + "_" + own_key.split("_")[-1])
            else:
                base = None
            path = n.get("path") or ""
            if prefab and path != prefab and not path.startswith(prefab + "/"):
                continue
            if meshes and r.get("sharedMesh") not in meshes:
                continue
            if not r.get("triangles"):
                continue
            frame, note = None, None
            if base is not None:
                own = {p: np.asarray(m, dtype=np.float64).reshape(4, 4)
                       for p, m in zip(r.get("bonePaths") or [], r.get("boneLocalToWorld") or [])}
                frame, note = frame_of(r, own, base_with_anchor(base))
                if frame is None:
                    if r.get("skinnedVerticesWorld"):
                        frame, note = np.eye(4), {"framed": True, "frame": "identity"}
                    else:
                        note = note or {"framed": False, "reason": "没有顶点也不算包裹矩阵"}
                if not (note or {}).get("framed"):
                    print("  UNFRAMED %-28s %s" % (os.path.basename(path), note.get("reason")))
            verts, tris, uv, spans = node_geom(r, frame)
            if verts is None or tris is None or len(tris) == 0:
                continue
            slots = []
            for mname in r.get("sharedMaterialNames") or []:
                props = {}
                for prop, desc in (self.materials.get(mname) or {}).items():
                    if desc.get("uri"):
                        props[prop] = self.tex_path(desc["uri"])
                if not props:
                    # 核快照只带材质名与 texenv 里的贴图名：成图阶段按导出时落盘的 `<slug>.tex/` 取
                    for prop, p in (self.textures or {}).get(mname, {}).items():
                        props[prop] = p
                slots.append((mname, props))
            out.append(Part(r.get("sharedMesh") or path, path, verts, tris, slots,
                            tint or SAMPLE, uv, spans, role, note))
        return out


def pick_texture(props):
    """材质槽里拿哪张图，按 HC 各线 shader 的贴图槽优先级（与 `lif_main_*` 的实际用法对齐）：

      lif_main_cloth   主色 `_Main_color_mask`（颜色遮罩 RGB），其次 `_Detail_mask_02`
      lif_main_hair    色遮罩 `_Hair_color_mask`，其次高光
      lif_main_skin_*  主色 `_Create_main_texture`（无则 `_Create_jm_main_skin_head`），其次色遮罩
      lif_main_acs     主色 `_Main_texture` / `_Main_color_mask`，其次 matcap
      其余             主色 → 色遮罩 → matcap → 法线 → 第一张能开出来的

    法线图（`_Normal_map`）不参与：它以 (128,128,255) 为基准，直接当颜色用等于假色。

    没有材质（`oo_base` 的头/脸件在包内 sharedMaterial 为空，材质由 create 时按列表行注入）时返回
    `(None, None)`，成图退回 `page` 调的贴图清单，不走占位色。
    """
    for key in ("_Main_texture", "_Create_main_texture", "_Create_jm_main_skin_head",
                "_Main_color_mask", "_Hair_color_mask", "_Detail_mask_02", "_Detail_mask_01",
                "_BaseMap", "_Mat_cap_01", "_Matcap_mask", "_md_02", "_md_01"):
        if props.get(key):
            return key, props[key]
    for key in sorted(props):
        if props[key]:
            return key, props[key]
    return None, None


# --------------------------------------------------------------------------- 光栅
def _fill(X, Y, Z, idb, zb, pi):
    """扫描线填充；`Z` 是到相机的距离（透视除法的 `w`），逐像素取**最近**（最小）的一层。

    深度按透视正确插值：屏幕空间对 `1/Z` 线性、再把结果取倒数。直接把 `Z` 在屏幕空间线性插值
    会让大三角形（帽檐、裙摆）的深度面片歪向近端或远端，`Z` 跨顶点差得多时足以把遮挡判反。
    所有件（样本件 + 参照件）写同一对 `idb`/`zb`，因此谁先谁后不影响结果；`Z<=0`（跨过相机
    平面）的三角形整片丢弃，避免倒数把深度翻到负无穷。
    """
    H, W = zb.shape
    if len(X) == 0:
        return
    minx = np.clip(np.floor(X.min(1)), 0, W - 1).astype(np.int64)
    maxx = np.clip(np.ceil(X.max(1)), 0, W - 1).astype(np.int64)
    miny = np.clip(np.floor(Y.min(1)), 0, H - 1).astype(np.int64)
    maxy = np.clip(np.ceil(Y.max(1)), 0, H - 1).astype(np.int64)
    A = (X[:, 1] - X[:, 0]) * (Y[:, 2] - Y[:, 0]) - (Y[:, 1] - Y[:, 0]) * (X[:, 2] - X[:, 0])
    infront = (Z > 1e-6).all(axis=1)
    inv = 1.0 / np.where(Z <= 1e-6, 1e-6, Z)
    for i in range(len(X)):
        if abs(A[i]) < 1e-12 or not infront[i]:
            continue
        x0, x1, y0, y1 = int(minx[i]), int(maxx[i]), int(miny[i]), int(maxy[i])
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        ax, bx, cx = X[i]
        ay, by, cy = Y[i]
        d = A[i]
        w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / d
        w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / d
        w2 = 1.0 - w0 - w1
        inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not inside.any():
            continue
        z = 1.0 / (w0 * inv[i][0] + w1 * inv[i][1] + w2 * inv[i][2])
        sub = zb[y0:y1 + 1, x0:x1 + 1]
        better = inside & (z < sub)
        if not better.any():
            continue
        sub[better] = z[better]
        idb[y0:y1 + 1, x0:x1 + 1][better] = pi


def raster(parts, cam, cull_back=True, size=None):
    """`cull_back=True` 只吃背面（按 UV 缠绕定向后的正面），`False` 双面。逐像素取更近的面。"""
    W = size or cam.W
    idb = np.full((W, W), -1, np.int32)
    zb = np.full((W, W), np.inf, np.float64)
    ss = W / float(cam.W)
    for pi, part in enumerate(parts):
        sx, sy, sz = cam.project(part.verts, ss)
        tri = part.tris
        X, Y, Z = sx[tri], sy[tri], sz[tri]
        A = (X[:, 1] - X[:, 0]) * (Y[:, 2] - Y[:, 0]) - (Y[:, 1] - Y[:, 0]) * (X[:, 2] - X[:, 0])
        sel = (A < 0) if cull_back else np.ones(len(A), bool)
        _fill(X[sel], Y[sel], Z[sel], idb, zb, pi)
    return {"idbuf": idb, "zbuf": zb, "size": (W, W)}


def wireframe(parts, cam, W=None):
    W = W or cam.W
    img = Image.new("RGB", (W, W), BG)
    dr = ImageDraw.Draw(img)
    ss = W / float(cam.W)
    for part in parts:
        sx, sy, _sz = cam.project(part.verts, ss)
        col = (30, 90, 200) if part.role == "sample" else (170, 170, 170)
        for t in part.tris:
            dr.line([(sx[t[0]], sy[t[0]]), (sx[t[1]], sy[t[1]]), (sx[t[2]], sy[t[2]]),
                     (sx[t[0]], sy[t[0]])], fill=col)
    return np.asarray(img)


# --------------------------------------------------------------------------- 上色
def _sample(img, uv):
    """UV 采样：u 向右、v 向上（Unity 口径），贴图第 0 行是顶部，故 y 用 `1-v` 翻过来。"""
    w, h = img.size
    a = np.asarray(img, dtype=np.float64)
    x = np.clip(uv[:, 0] * w - 0.5, 0, w - 1)
    y = np.clip((1.0 - uv[:, 1]) * h - 0.5, 0, h - 1)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (x - x0)[:, None]
    fy = (y - y0)[:, None]
    return (a[y0, x0] * (1 - fx) * (1 - fy) + a[y0, x1] * fx * (1 - fy)
            + a[y1, x0] * (1 - fx) * fy + a[y1, x1] * fx * fy)


def parts_plain(part, smin=0.3):
    """这件有没有"能当贴图用"的 UV。HC 的素体/脸包里没有材质与贴图：主色来自 create 时注入的
    皮肤色板图（本机上这张 `cf_t_head` / `cf_body_00_t` 解出来只有色板格和一小块落影，
    大面积是纯白），按 UV 采到哪块格子都是白。判据：主色图里"有内容"（非白）的像素占比太低，
    或每个三角形都塌在一点上（UV 退化）。
    判成"没有 UV"的件，成图走 `color_main` 的主色图非白区平均色，侧记写 `uvSource: reference`。
    """
    if part.uv is None or len(part.uv) == 0 or part.tris is None or len(part.tris) == 0:
        return True
    uv = part.uv[part.tris]                      # (T, 3, 2)
    area = np.abs((uv[:, 1, 0] - uv[:, 0, 0]) * (uv[:, 2, 1] - uv[:, 0, 1])
                  - (uv[:, 1, 1] - uv[:, 0, 1]) * (uv[:, 2, 0] - uv[:, 0, 0])) / 2.0
    total = float(area.sum())
    if total < 1e-6 or float((area < smin * total / len(area)).mean()) > 0.5:
        return True
    if part.role == "sample" and part.texImg is not None:
        # 主色图几乎整张是白板 → 按 UV 采不到内容，平涂主色图非白区平均色
        return skin_fill_ratio(part) is not None
    return False


def skin_fill_ratio(part, white=240, blank=0.25):
    """主色图是不是"白板"：非白像素占比不到 `blank` 就当采不出内容，返回该占比；采得出来返回 None。"""
    tex = getattr(part, "texImg", None)
    if tex is None:
        return None
    a = np.asarray(tex.convert("RGB"))
    frac = float((a.min(2) < white).mean())
    return frac if frac < blank else None


def color_main(parts, snap, cam, rb, size=None):
    """没有贴图坐标的件：取该件主色图**非白区**的平均色平涂（整图平均会被大片白底冲淡）。
    形状准、颜色是主色图的代表色，侧记写明 `uvSource: reference`。"""
    W = size or cam.W
    img = np.full((W, W, 3), BG, np.uint8)
    flat = img.reshape(-1, 3)
    report = []
    for pi, part in enumerate(parts):
        props = part.slots[0][1] if part.slots else {}
        prop, tex_path = pick_texture(props)
        tex = snap.texture(tex_path) if tex_path else None
        m = rb["idbuf"] == pi
        rep = {"part": part.name, "visible": bool(m.any()), "pixels": int(m.sum()),
               "textures": [], "uvSource": "reference"}
        if tex is not None and m.any():
            a = np.asarray(tex.convert("RGB"), dtype=np.float64)
            ok = a.min(2) < 240                     # 只统计非白区，白底是空出来的
            col = a[ok].mean(0) if ok.any() else a.reshape(-1, 3).mean(0)
            flat[np.nonzero(m.reshape(-1))[0]] = np.clip(col, 0, 255).astype(np.uint8)
            rep["reference"] = {"property": prop, "file": os.path.basename(tex_path),
                                "meanRGB": [round(float(c), 1) for c in col]}
        elif m.any():
            col = SKIN if part.role == "body" else part.tint
            flat[np.nonzero(m.reshape(-1))[0]] = col
            rep["reference"] = None
        report.append(rep)
    return img, report


def covered(X, Y, idb, pi, W):
    """三角形覆盖、且 idbuf 归该件的像素：返回 (flatIdx, triLocalIdx, 重心)。"""
    H = idb.shape[0]
    fi, ti, wts = [], [], []
    for i in range(len(X)):
        ax, bx, cx = X[i]
        ay, by, cy = Y[i]
        d = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
        if abs(d) < 1e-12:
            continue
        x0 = max(int(math.floor(min(ax, bx, cx))) - 1, 0)
        x1 = min(int(math.ceil(max(ax, bx, cx))) + 1, W - 1)
        y0 = max(int(math.floor(min(ay, by, cy))) - 1, 0)
        y1 = min(int(math.ceil(max(ay, by, cy))) + 1, H - 1)
        if x1 < x0 or y1 < y0:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        w0 = ((bx - gx) * (cy - gy) - (by - gy) * (cx - gx)) / d
        w1 = ((cx - gx) * (ay - gy) - (cy - gy) * (ax - gx)) / d
        w2 = 1.0 - w0 - w1
        inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not inside.any():
            continue
        py, px = np.nonzero(inside)
        fx = x0 + px
        fy = y0 + py
        sel = idb[fy, fx] == pi
        if not sel.any():
            continue
        fi.append(fy[sel] * W + fx[sel])
        ti.append(np.full(int(sel.sum()), i, np.int64))
        wts.append(np.stack([w0[inside][sel], w1[inside][sel], w2[inside][sel]], 1))
    if not fi:
        return None, None, None
    return np.concatenate(fi), np.concatenate(ti), np.vstack(wts)


def color_texture(parts, snap, cam, rb, size=None):
    W = size or cam.W
    img = np.full((W, W, 3), BG, np.uint8)
    report = []
    ss = W / float(cam.W)
    for pi, part in enumerate(parts):
        m = rb["idbuf"] == pi
        rep = {"part": part.name, "visible": bool(m.any()), "pixels": int(m.sum()),
               "textures": []}
        report.append(rep)
        if not m.any():
            continue
        ys, xs = np.nonzero(m)
        flat_xy = ys * W + xs
        col = np.zeros((len(flat_xy), 3))
        got = np.zeros(len(flat_xy), bool)
        sx, sy, _sz = cam.project(part.verts, ss)
        X, Y = sx[part.tris], sy[part.tris]
        for slot in range(max(1, len(part.slots))):
            props = part.slots[slot][1] if slot < len(part.slots) else {}
            prop, tex_path = pick_texture(props)
            if not tex_path or part.uv is None:
                continue
            tex = snap.texture(tex_path)
            if tex is None:
                continue
            a, b = part.tri_range(slot)
            if b <= a:
                continue
            fi, ti, wt = covered(X[a:b], Y[a:b], rb["idbuf"], pi, W)
            if fi is None:
                continue
            flat_img = img.reshape(-1, 3)
            uv = part.uv[part.tris[ti + a]]
            uu = np.clip(wt[:, 0:1] * uv[:, 0] + wt[:, 1:2] * uv[:, 1] + wt[:, 2:3] * uv[:, 2],
                         0, 1)
            rgb = _sample(tex, uu)[:, :3]
            at = np.searchsorted(flat_xy, fi)
            at = np.clip(at, 0, len(flat_xy) - 1)
            keep = flat_xy[at] == fi                 # 只在属于本件的像素上落色
            at, fi, rgb = at[keep], fi[keep], rgb[keep]
            flat_img[fi] = np.clip(rgb, 0, 255).astype(np.uint8)
            col[at] = rgb
            got[at] = True
            rep["textures"].append({"slot": slot, "property": prop,
                                    "file": os.path.basename(tex_path), "pixels": int(len(fi))})
        if not got.all():
            miss = flat_xy[~got]
            img.reshape(-1, 3)[miss] = SKIN if part.role == "body" else part.tint
            rep["untinted"] = int(len(miss))
    return img, report


def color_flat(parts, rb, colors):
    W = rb["size"][0]
    img = np.full((W, W, 3), BG, np.uint8)
    for pi in range(len(parts)):
        img[rb["idbuf"] == pi] = colors[pi % len(colors)]
    return img


def _nearest(qy, qx, bys, bxs):
    """每个查询像素到素体像素集的最近距离（像素，精确值）。

    正反两遍扫：第一遍按行推"同列最近行"、按列推"同行最近列"的曼哈顿最近；5 px 内命中
    （穿透/露毛都在 5 px 内）的查询点直接取欧氏距离，剩下的都按满量程 5 px 记。
    素体与样本像素都是几十万，任何"逐对求距离"的做法都跑不动，这里逐行逐列各一遍。
    """
    H = int(max(qy.max(), bys.max())) + 8
    W = int(max(qx.max(), bxs.max())) + 8
    mask = np.zeros((H, W), bool)
    mask[bys + 4, bxs + 4] = True
    yy = np.arange(H)[:, None].astype(np.int32)
    xx = np.arange(W)[None, :].astype(np.int32)
    ys = np.where(mask, yy, 10 ** 6)
    up = np.minimum.accumulate(ys)
    dn = np.minimum.accumulate(ys[::-1])[::-1]
    rowdist = np.minimum(np.abs(yy - up), np.abs(dn - yy))
    xs = np.where(mask, xx, 10 ** 6)
    lf = np.minimum.accumulate(xs, axis=1)
    rt = np.minimum.accumulate(xs[:, ::-1], axis=1)[:, ::-1]
    coldist = np.minimum(np.abs(xx - lf), np.abs(rt - xx))
    # |dy|+|dx| ≤ 5 才可能欧氏 ≤ 5；行列各推一遍即可定界
    near = (rowdist + coldist) <= 5
    dmin = np.full(len(qy), 5.0)
    for i in np.nonzero(near[qy + 4, qx + 4])[0]:
        y, x = int(qy[i]) + 4, int(qx[i]) + 4
        win = mask[y - 5:y + 6, x - 5:x + 6]
        if win.any():
            dy, dx = np.nonzero(win)
            dmin[i] = np.sqrt(((dy - 5.0) ** 2 + (dx - 5.0) ** 2).min())
    return dmin


def heat(parts, body_rb, rb, cam, W):
    """到素体/头表面的带符号距离：屏幕最近邻距离 × 深度符号。负 = 陷进体内。

    符号：样本像素在深度上比同像素的素体更远、且该像素本身落在素体轮廓内 → 陷进体内（负）；
    样本包住素体（该像素上看不到素体）时为外露。
    """
    idb = body_rb["idbuf"]
    bys, bxs = np.nonzero(idb >= 0)
    if len(bxs) == 0:
        raise SystemExit("heat: 该机位看不见素体，出不了到身体的带符号距离")
    qy, qx = np.nonzero(rb["idbuf"] >= 0)
    if len(qy) == 0:
        raise SystemExit("heat: 该机位看不见样本件")
    img = np.full((W, W, 3), BG, np.uint8)
    img[qy, qx] = (215, 215, 215)
    dmin = _nearest(qy, qx, bys, bxs)
    px_per_m = cam.f * W / float(cam.W * cam.unit)
    dist_m = dmin / px_per_m
    inside = idb[qy, qx] >= 0
    sz = rb["zbuf"][qy, qx]
    sign = np.where(inside & (sz > body_rb["zbuf"][qy, qx]), -1.0, 1.0)
    sd = dist_m * sign
    img[qy, qx] = heat_lut(sd / HEAT_SCALE)
    return img, sd


def color_xray(sample, body, rb, W, patch=None):
    """按像素合成：样本件不透明；素体/头半透明地压在上面，被遮住处留一层可见的底。

    每个像素只有最靠前那层可见；样本像素本会盖住后面的素体，要把它改成"半透明地压"，
    于是对该像素按 (远, 近) 顺序叠：先素体一层（alpha `XRAY_ALPHA`），再样本一层（不透明）。
    `patch` 是同一像素的样本色（贴图/纯色模式算出来的），给了就按它上色；没有就用 `SAMPLE`。
    """
    body_n = len(sample)
    ids = rb["idbuf"]
    ys, xs = np.nonzero(ids >= 0)
    flat = np.tile(np.array(BG, np.float64), (W * W, 1))
    for t in np.argsort(-rb["zbuf"][ys, xs], kind="stable"):      # 远 -> 近
        y, x = ys[t], xs[t]
        p = y * W + x
        if ids[y, x] < body_n:                                    # 样本件：不透明
            flat[p] = (np.asarray(patch, np.float64).reshape(-1, 3)[p] if patch is not None
                       else np.array(SAMPLE, np.float64))
        else:                                                     # 素体/头：半透明压上去
            flat[p] = flat[p] * (1 - XRAY_ALPHA) + np.array(SKIN, np.float64) * XRAY_ALPHA
    return np.clip(flat, 0, 255).astype(np.uint8).reshape(W, W, 3)


def heat_lut(t):
    stops = np.array([[0.10, 0.15, 0.65], [0.15, 0.60, 0.95], [0.96, 0.96, 0.92],
                      [0.98, 0.75, 0.10], [0.85, 0.08, 0.08]])
    pos = np.array([0.0, 0.30, 0.50, 0.75, 1.0])
    tt = (np.clip(t, -1.0, 1.0) + 1.0) / 2.0
    out = np.zeros((len(tt), 3))
    for k in range(len(pos) - 1):
        a, b = pos[k], pos[k + 1]
        sel = (tt >= a) & (tt <= b)
        if sel.any():
            f = ((tt[sel] - a) / (b - a))[:, None]
            out[sel] = stops[k] * (1 - f) + stops[k + 1] * f
    out[tt > pos[-1]] = stops[-1]
    out[tt < pos[0]] = stops[0]
    return (np.clip(out, 0, 1) * 255).astype(np.uint8)


# --------------------------------------------------------------------------- 单次出图
# --------------------------------------------------------------------------- 单次出图
def bbox(mask):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def iou(a, b):
    u = np.logical_or(a, b).sum()
    return None if u == 0 else float(np.logical_and(a, b).sum()) / float(u)


def save(arr, path):
    """落盘。`project` 的 sy 是屏幕向下为正的像素行号，与 PNG 的行方向一致，因此不翻。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    Image.fromarray(arr).save(path)
    return path


def sheet(paths, labels, out, cols=None, pad=6, title=20):
    imgs = [Image.open(p).convert("RGB") for p in paths]
    cols = cols or len(imgs)
    rows = (len(imgs) + cols - 1) // cols
    w, h = imgs[0].size
    W = cols * w + (cols + 1) * pad
    H = rows * (h + title) + (rows + 1) * pad
    img = Image.new("RGB", (W, H), (248, 248, 248))
    dr = ImageDraw.Draw(img)
    for i, (im, lab) in enumerate(zip(imgs, labels)):
        r, c = divmod(i, cols)
        x = pad + c * (w + pad)
        y = pad + r * (h + title + pad)
        dr.text((x + 4, y + 4), lab, fill=(0, 0, 0))
        img.paste(im, (x, y + title))
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    img.save(out)
    return out


# --------------------------------------------------------------------------- 单次出图
def parse_color(s):
    if not s:
        return None
    v = [int(x) for x in s.split(",") if x.strip() != ""]
    if len(v) != 3:
        raise SystemExit("--flat-color 要三个通道，例如 200,40,40")
    return [max(0, min(255, x)) for x in v]


def body_refs(snap, site, frames=None):
    """heat / xray 的参照件。素体自己就是身体（拿同一份快照里的素体件当参照），其余五类参照
    同一份快照目录下的 `<snap>/body.json`（参照件只指素体：`heat` 量到身体的距离，`xray` 叠身体）。

    素体快照里的 `skinnedVerticesWorld` 已是角色空间；骨架按 `load_frames` 给的 `base_body` 校正，
    没有那份快照就返回空（`heat` 会如实报 UNRULEABLE）。
    """
    if site["id"] == "body":
        return [p for p in snap.parts(prefab=site.get("prefab"), meshes=site.get("meshes"),
                                      role="body",
                                      base=(frames or {}).get("site_body"))]
    path = os.path.join(os.path.dirname(snap.path), "body.json")
    if not os.path.isfile(path):
        return []
    osnap = Snapshot(path)
    t = SITE["body"]
    return osnap.parts(prefab=t.get("prefab"), meshes=t.get("meshes"), role="body",
                       base=(frames or {}).get("base_body"))


def aim(site, parts):
    """相机目标高度。`fitTop` 的部位（头/饰品/头发）取样本件包围盒**中心**：头/脸连同脖子都在这
    同一根坐标里，取顶部会把脸怼出画外；`fitCenter` 的按表固定；其余用 `height` 表里的值。"""
    h = FALLBACK["height"][site["part"]]
    if site["id"] in FALLBACK["fitCenter"]:
        h = FALLBACK["fitCenter"][site["id"]]
    if site["id"] in FALLBACK["fitTop"] and parts:
        allv = np.concatenate([p.verts for p in parts])
        h = float(allv[:, 1].max() + allv[:, 1].min()) / 2.0
    return max(0.05, h)


def _lateral(site, view, parts=None):
    """侧视时把该侧半身放到画面中间：取样本件在相机横向上的中心（限定在 ±0.4 m 内）。"""
    if view not in FALLBACK["lateralCenter"] or not parts:
        return 0.0
    R = rotation_for(view)
    xs = np.concatenate([((p.verts) @ R.T)[:, 0] for p in parts])
    c = float(np.median(xs))
    return max(-0.4, min(0.4, c)) if abs(c) > 0.05 else 0.0


def bone_snapshot(category, row, meshes, game, prefab=None):
    """按需取一份"骨架"快照（节点世界矩阵 + 渲染件），导出阶段落盘，渲染阶段只读 JSON。

    发/饰品包的 `skinnedVerticesWorld` 是包裹骨骼的局部坐标，要摆回角色空间得用同一套
    `tools/hcr/snapshot.build` 导出的骨架世界矩阵。走列表行的包（发/饰品/鞋/服装）用它们自己的
    行，`oo_base` 的素体/头用固定 prefab——与 `export_site` 完全同一条路径。
    """
    from tools.hcr import snapshot as snap_mod
    from tools.hcr import lists, samples
    db = lists.ListDB(game).load_all()
    info = samples.resolve(game, db, {"id": category, "category": category, "row": row})
    if prefab is not None:
        info["prefab"] = prefab
    s = snap_mod.build(info["bundle"], info["prefab"], game)
    s["source"].update({"kind": "bones", "bundleRel": info["bundleRel"],
                        "prefab": info["prefab"], "category": category, "row": row})
    keep = []
    for n in s.get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer")
        if r and meshes and r.get("sharedMesh") not in meshes:
            continue
        keep.append(n)
    s["nodes"] = keep
    return s


def render_view(snap, site, view, mode, cull, xray, out_png, flat_color=None, size=None,
                frames=None, flat_body_color=None):
    """一件、一个机位、一种模式：出 PNG 并返回读数（像素包围盒 / 贴图归属 / 距离统计）。"""
    sample = snap.parts(prefab=site.get("prefab"), meshes=site.get("meshes"), role="sample",
                        tint=SAMPLE, base=(frames or {}).get("site_" + site["id"]))
    body = body_refs(snap, site, frames)
    if site["id"] == "body":
        sample = [p for p in sample if p.role == "sample"]
    if site["id"] != "body":
        # 本包没有运行时骨架的部位（头/脸）：顶点是头骨局部坐标，挂到素体头骨下
        for p in sample:
            if (p.frame or {}).get("how", "").startswith("素体头骨"):
                p.verts = p.verts + HEAD_OFFSET
    for p in sample + body:
        # 皮肤色板图的判据要看主色图本身：这里按已选好的贴图属性提前取一次（只读快照里的 PNG）
        prop, path = pick_texture(p.slots[0][1]) if p.slots else (None, None)
        if path:
            p.texPath = path
            p.texImg = snap.texture(path)
    if not sample:
        raise SystemExit("%s 在快照里没有可渲染件（缺 triangles 或顶点）" % site["id"])
    cam = Camera(view, aim(site, sample), _lateral(site, view, sample))
    allp = sample + body
    rb = raster(allp, cam, cull_back=(cull == "back"), size=size)
    n = rb["size"][0]
    smask = np.isin(rb["idbuf"], np.arange(len(sample)))
    info = {"view": view, "mode": mode, "cull": cull, "xray": bool(xray), "size": n,
            "camera": cam.describe(), "meshes": [p.name for p in sample],
            "bodyRefs": [p.name for p in body]}
    if mode == "texture":
        img, rep = color_texture(allp, snap, cam, rb, size=n)
        info["textures"] = [r for r in rep if r["part"] in info["meshes"]]
        plain = [parts_plain(p) for p in sample]
        if any(plain):
            # `color_main` 收的是"整份样本表"，判成白板的件才落色，其余像素保持 UV 采样结果
            img2, rep2 = color_main(sample, snap, cam, rb, size=n)
            keep = np.isin(rb["idbuf"], [i for i in range(len(sample)) if plain[i]])
            if img2.dtype != np.uint8:
                img2 = np.clip(img2, 0, 255).astype(np.uint8)
            img[keep] = img2[keep]
            info["uvSource"] = {r["part"]: r.get("uvSource", "texture") for r in rep
                                if r["part"] in info["meshes"]}
            info["referenceFill"] = rep2
    elif mode == "flat":
        colors = [list(SAMPLE) for _ in range(max(1, len(allp)))]
        if flat_color:
            colors[0] = list(flat_color)
        if len(colors) > 1:
            colors[1] = list(flat_body_color) if flat_body_color else list(BODY)
        img = color_flat(allp, rb, colors)
        info["flatColors"] = {"sample": colors[0],
                              "body": colors[1] if len(colors) > 1 else None}
    elif mode == "nofill":
        img = wireframe(sample, cam, n)
        info["wireframeTriangles"] = int(sum(len(p.tris) for p in sample))
        info["bodyRefs"] = []
    elif mode == "heat":
        body_rb = raster(body, cam, cull_back=False, size=n)
        img, sd = heat(sample, body_rb, rb, cam, n)
        if sd is not None:
            info["signedDistanceM"] = {
                "min": float(sd.min()), "p05": float(np.percentile(sd, 5)),
                "median": float(np.median(sd)), "p95": float(np.percentile(sd, 95)),
                "max": float(sd.max()), "insidePixels": int((sd < 0).sum()),
                "samplePixels": int(len(sd)), "fullScaleM": HEAT_SCALE}
    else:
        raise SystemExit("未知模式 %s" % mode)
    if xray:
        img = color_xray(sample, body, rb, n,
                         img if mode in ("texture", "flat") else None)
        info["xray"] = True
    save(img, out_png)
    info["path"] = out_png
    info["bbox"] = bbox(smask)
    info["pixels"] = int(smask.sum())
    info["_mask"] = smask
    return info


def stamp(info, site, view, snap_path=None):
    """图面标注：快照路径、机位来源、部位、像素包围盒（验收要求每张图自带这四项）。"""
    snap = snap_path or ""
    try:
        snap = os.path.relpath(snap, ROOT)
    except ValueError:
        pass
    bb = info.get("bbox") or [0, 0, 0, 0]
    return "%s | cam=%s | %s %s | bbox=%d,%d-%d,%d" % (
        snap, info["camera"]["source"], site["id"], view, bb[0], bb[1], bb[2], bb[3])


def sidecar(info, snap_path, site, extra=None):
    d = {"snapshot": os.path.abspath(snap_path), "png": os.path.abspath(info["path"]),
         "cameraSource": info["camera"]["source"], "camera": info["camera"],
         "site": site["id"], "part": site["part"], "view": info["view"], "mode": info["mode"],
         "cull": info["cull"], "xray": info["xray"], "meshes": info["meshes"],
         "bodyRefs": info["bodyRefs"], "bbox": info["bbox"], "pixels": info["pixels"],
         "size": info["size"]}
    for key in ("textures", "flatColors", "signedDistanceM", "wireframeTriangles",
                "uvSource", "referenceFill"):
        if key in info:
            d[key] = info[key]
    if extra:
        d.update(extra)
    return d


def write_json(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
    return path


# --------------------------------------------------------------------------- 快照导出
def _dump_texture(obj, out_dir, slug):
    """贴图像素原样落盘（PNG，无损、不重采样）；解不出来的返回 ok=False 且不写文件。"""
    import io
    img = obj.read()
    pic = img.image
    if not isinstance(pic, Image.Image):
        return None, False
    os.makedirs(out_dir, exist_ok=True)
    buf = io.BytesIO()
    pic.convert("RGBA").save(buf, format="PNG")
    name = slug + ".png"
    with open(os.path.join(out_dir, name), "wb") as f:
        f.write(buf.getvalue())
    return name, True


def _mesh_channels(env, tree, host):
    """同一套 geom_dump 通道表读全部顶点位置（通道 0）与 uv0（通道 4）；三角形来自 `m_IndexBuffer`。
    只有 `export` 子命令会走到这里（它本来就要打开包），出图路径不 import 它。

    `m_IndexBuffer` 是 u16 下标流（本 game 的 `m_IndexFormat` 全为 0），`m_SubMeshes[].firstByte`
    是字节偏移、`indexCount` 是下标个数。读出后按顶点数上限校验，越界整份判为不可用（不猜）。
    顶点流在 `.resS` 里的网格走 `tools.hcr.mesh` 的切流逻辑；切不出来就如实返回原因。
    """
    import geom_dump
    from tools.hcr import mesh as hcr_mesh
    tris, spans, why = index_tris(tree, int(tree["m_VertexData"]["m_VertexCount"]))
    vd = tree["m_VertexData"]
    n = int(vd["m_VertexCount"])
    data = bytes(vd["m_DataSize"])
    pos = None
    uv = None
    try:
        if not data:
            data = hcr_mesh._external_buffer(env, tree, _res_index(env))
        ch = geom_dump.norm_channels(vd["m_Channels"], len(data), n)
        offs, strides, _t = geom_dump.layout(ch, n)
        pos = geom_dump.chan_val(ch, 0, offs, strides, data, n)
        raw = geom_dump.chan_val(ch, 4, offs, strides, data, n)
        uv = None
        if raw is not None and np.isfinite(raw).all():
            if float(raw.max()) <= 1.0001:          # 已经是归一化浮点（部分网格直接存 float uv）
                uv = np.round(raw, 6)
            else:
                fmt = vd["m_Channels"][4].get("format")
                uv = np.round(raw / 65535.0 if fmt == 0 else raw, 6)   # format 0 = 归一化 u16
    except (KeyError, ValueError, hcr_mesh.MeshError) as e:
        return None, None, tris, spans, "uv0 读不出：%s（三角形仍可用）" % (e,)
    return pos, uv, tris, spans, why


def _res_index(env):
    """包内 `.resS` 流表（与 `tools.hcr.mesh._resS` 同一索引口径，内层文件可能是 reader 对象）。"""
    out = {}
    for _fname, bundle in env.files.items():
        for inner, obj in (bundle.files or {}).items():
            if str(inner).endswith(".resS"):
                out[str(inner)] = obj
    return out


def index_tris(tree, nverts):
    """`m_IndexBuffer` -> (tris[N,3], triSlots, 不可用原因)。"""
    raw = tree.get("m_IndexBuffer")
    if not raw:
        return None, [], "m_IndexBuffer 为空"
    width = 2 if int(tree.get("m_IndexFormat") or 0) == 0 else 4
    dt = "<u2" if width == 2 else "<u4"
    idx = np.frombuffer(bytes(raw), dtype=dt)
    if idx.size % 3:
        return None, [], "m_IndexBuffer 长度 %d 不是 3 的倍数" % idx.size
    tris = idx.reshape(-1, 3).astype(np.int64)
    if len(tris) and int(tris.max()) >= nverts:
        return None, [], "m_IndexBuffer 下标越界（max %d >= 顶点数 %d）" % (int(tris.max()), nverts)
    subs = tree.get("m_SubMeshes") or []
    spans = [[i, int(s.get("firstByte", 0)) // width // 3, int(s.get("indexCount", 0)) // 3]
             for i, s in enumerate(subs)]
    if subs and sum(s[2] for s in spans) != len(tris):
        return None, [], "子网格 indexCount 合计 %d != 三角形数 %d" % (
            sum(s[2] for s in spans), len(tris))
    return tris, (spans or [[0, 0, len(tris)]]), None


def material_fallback(list_row, game, bundle_rel, tex_index, snap_dir, snap_json):
    """列表行 `MatAB` + `MatData` 指向的材质包里解析出贴图槽（包内 sharedMaterial 为空时用）。

    `oo_base` 的头/脸件在包内没有材质（材质由 create 时按列表行注入），列表 `bo_head[0]` 的
    `MatAB=chara/mm_base.unity3d` / `MatData=cf_m_head_00` 指的是 `lif_main_skin_head`。这里只读
    材质包自己的 `Material` + `Texture2D`（`Texture2D.image` 直接落 PNG），与
    `tools.hcr.material.material_info` 同一口径；返回的 `props` 是 `{属性名: 贴图 uri}`，
    uri 指向本快照目录下的贴图文件。
    """
    rel = list_row.get("MatAB") or list_row.get(38) or list_row.get("38")
    name = list_row.get("MatData") or list_row.get(39) or list_row.get("39")
    if not rel or not name or rel == "0" or name == "0":
        return None
    path = os.path.join(game, rel if rel.startswith("abdata") else os.path.join("abdata", rel))
    if not os.path.isfile(path):
        return None
    tex = {t.get("name"): t for t in (tex_index or []) if t.get("uri")}
    from tools.hcr import material as mat_mod, snapshot as snap_mod
    host = snap_mod.Bundle(path)
    layer = os.path.join(os.path.dirname(os.path.abspath(snap_json)), "matsrc")
    for o in host.env.objects:
        if o.type.name != "Texture2D":
            continue
        name_t = o.read_typetree().get("m_Name")
        if name_t in tex:
            continue
        fname, ok = _dump_texture(o, layer, str(name_t))
        if ok:
            tex[name_t] = {"name": name_t,
                           "uri": os.path.relpath(os.path.join(layer, fname),
                                                  os.path.dirname(os.path.abspath(snap_json)))}
    for o in host.env.objects:
        if o.type.name != "Material":
            continue
        t = o.read_typetree()
        if t.get("m_Name") != name:
            continue
        info = mat_mod.material_info(t, host.objs, host.containers)
        props = {}
        used = {}
        for prop, d in info["textures"].items():
            tn = d.get("texture")
            if not tn or str(tn).startswith("<"):
                continue
            props[prop] = tex[tn]["uri"] if tn in tex else None
            used[prop] = {"texture": tn, "uri": props[prop]}
        props = {k: v for k, v in props.items() if v}
        used = {k: v for k, v in used.items() if v["uri"]}
        return {"material": name, "shader": info["shader"], "source": rel,
                "props": props, "textures": used, "main": _main_texture_name(info)}
    return None


def _main_texture_name(info):
    """列表行里这件自己的主色图名（`listRow` 的 `MainTex` / 第 6 列）。"""
    lr = info.get("listRow") or {}
    for key in ("MainTex", "6", 6):
        v = lr.get(key) or lr.get(str(key))
        if v and v != "0":
            return v
    return None


def export_site(game, category, row, out_path, site_id=None, prefab=None):
    """调用 `tools/hcr/` 的同一套解码把包读成快照，再补出图字段（index / uv / 贴图像素）。

    `prefab` 只给 oo_base 的素体/头两个部位（这两类是固定件，不是列表条目）；其余一律走列表行。
    """
    from tools.hcr import lists, samples, snapshot as snap_mod
    db = lists.ListDB(game).load_all()
    info = samples.resolve(game, db, {"id": site_id or category, "category": category,
                                      "row": row})
    bundle = info["bundle"]
    if prefab is not None:
        info["prefab"] = prefab
    s = snap_mod.build(bundle, info["prefab"], game)
    s["source"].update({"sample": info["id"], "category": info["category"], "row": info["row"],
                        "bundleRel": info["bundleRel"],
                        "listRow": dict(info["rowData"].values.items())})
    if site_id:
        s["source"]["site"] = site_id
    out_dir = os.path.splitext(os.path.abspath(out_path))[0] + ".tex"
    host = snap_mod.Bundle(bundle)
    env, objs = host.env, host.objs

    tex_id = {}
    for o in env.objects:
        if o.type.name == "Texture2D":
            tex_id.setdefault(o.read_typetree().get("m_Name"), o.path_id)
    dumped = {}
    for t in s.get("textures") or []:
        pid = tex_id.get(t.get("name"))
        if pid is None:
            t["uri"] = None
            t["decoded"] = False
            continue
        if pid not in dumped:
            dumped[pid] = _dump_texture(objs[pid], out_dir, "%s._%s" % (t.get("name"), pid))
        name, ok = dumped[pid]
        t["decoded"] = ok
        t["uri"] = (os.path.relpath(os.path.join(out_dir, name),
                                    os.path.dirname(os.path.abspath(out_path))) if ok else None)
        t["source"] = "bundle Texture2D image -> PNG (RGBA, no resample)"
        if not ok:
            t["decodeError"] = "Image.read().image 不是 PIL 图像（该格式 UnityPy 解不出）"

    by_key = {(t.get("materialName"), t.get("property")): t for t in s.get("textures") or []}
    tex_uri = {}
    for t in s.get("textures") or []:
        if t.get("uri"):
            tex_uri.setdefault(t.get("name"), t.get("uri"))
    for m in s.get("materials") or []:
        tex = (m.get("properties") or {}).get("texenv") or {}
        for prop, v in list(tex.items()):
            if isinstance(v, str) and v:
                t = by_key.get((m.get("name"), prop)) or {}
                tex[prop] = {"texture": v, "uri": t.get("uri")}
            elif not v:
                tex[prop] = None

    # 包内 sharedMaterial 为空（头/脸这类 create 时注入材质的件）：按列表行 MatAB/MatData 补解析
    injected = material_fallback(dict(info["rowData"].values.items()), game, info["bundleRel"],
                                 s["textures"], out_dir, out_path)
    main_name = None
    if injected:
        main_name = injected["main"]
    s["source"]["materialInjection"] = None
    if injected:
        def _abs(rel):
            return os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(out_path)), rel))
        for prop, desc in injected["textures"].items():
            name = os.path.basename(desc["uri"])
            s["textures"].append({
                "materialName": injected["material"], "property": prop,
                "name": os.path.splitext(name)[0], "uri": desc["uri"], "decoded": True,
                "source": "bundle Texture2D image -> PNG (RGBA, no resample) via MatAB",
                "fromMaterialAB": injected["source"]})
            by_key[(injected["material"], prop)] = s["textures"][-1]
    if injected:
        uris = injected["props"]
        s["source"]["materialInjection"] = {"material": injected["material"],
                                           "shader": injected["shader"],
                                           "from": injected["source"],
                                           "listRow": {"MatAB": "chara/mm_base.unity3d",
                                                       "MatData": injected["material"]},
                                           "properties": sorted(uris)}
        s["materials"].append({
            "name": injected["material"], "shaderName": injected["shader"],
            "renderQueue": None, "enabledKeywords": [], "shaderKeywords": [],
            "propertySourceIsOffline": True,
            "properties": {"floats": {}, "texenv": {
                (k if k != main_name else "_Main_texture"): {
                    "texture": os.path.basename(v), "uri": v}
                for k, v in uris.items()}}})
        s["materials"].append({
            "name": injected["material"], "shaderName": injected["shader"],
            "renderQueue": None, "enabledKeywords": [], "shaderKeywords": [],
            "propertySourceIsOffline": True,
            "properties": {"floats": {}, "texenv": {k: {"texture": os.path.basename(v),
                                                        "uri": v}
                                                    for k, v in injected["props"].items()}}})
        for n in s.get("nodes") or []:
            r = n.get("renderer") or n.get("meshRenderer")
            if r and r.get("sharedMaterialNames") and r["sharedMaterialNames"][0] is None:
                r["sharedMaterialNames"] = [injected["material"] for _ in r["sharedMaterialNames"]]
                r["materialInjected"] = True

    mesh_name = {}
    mesh_all = {}
    for o in env.objects:
        if o.type.name == "Mesh":
            mesh_name.setdefault(o.read_typetree().get("m_Name"), o.path_id)
            mesh_all.setdefault(o.read_typetree().get("m_Name"), []).append(o.path_id)
    cache = {}
    st = {"meshes": 0, "indexed": 0, "uv": 0, "verts": 0, "unindexed": [], "why": {}}
    for n in s.get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer")
        if not r:
            continue
        mid = mesh_name.get(r.get("sharedMesh")) or _meshfilter_mesh(env, objs, host, n)
        if mid is not None:
            r["sharedMesh"] = objs[mid].read_typetree().get("m_Name")
        if mid is None:
            r["triangles"], r["uv0"], r["triSlots"] = None, None, []
            st["unindexed"].append(r.get("sharedMesh"))
            st["why"][r.get("sharedMesh")] = "包内没有这个 Mesh"
            continue
        if mid not in cache:
            cache[mid] = _mesh_channels(env, objs[mid].read_typetree(), env)
        pos, uv0, tris, spans, why = cache[mid]
        # 同名多段流的网格（素体/脸的顶点分两段存）：uv 全 0 说明解错段，换下一个同名对象
        for alt in mesh_all.get(r.get("sharedMesh")) or []:
            if alt == mid or uv0 is not None:
                continue
            if alt not in cache:
                cache[alt] = _mesh_channels(env, objs[alt].read_typetree(), env)
            p2, u2, t2, sp2, w2 = cache[alt]
            if u2 is not None and len(u2) == len(uv0 or []) and t2 is not None:
                uv0, tris, spans, why, pos = u2, t2, sp2, w2, p2 or pos
                st["why"].pop(r.get("sharedMesh"), None)
        if uv0 is not None and (not np.isfinite(uv0).all()
                                or float(np.abs(uv0 - uv0[0]).max()) < 1e-6):
            uv0 = None
            st["why"][r.get("sharedMesh")] = "uv0 全 0（同名网格分段，解出的这一段没有贴图坐标）"
        duv = None
        if uv0 is not None and uv0.size:
            umin = np.minimum(np.percentile(uv0, 1, axis=0), uv0[0])
            uspan = float(np.max(np.percentile(uv0, 99, axis=0) - umin))
            if uspan < 0.02:
                duv = np.asarray(uv0, dtype=np.float64)   # 参考色：把整张贴图铺上去只用于认形状
                uv0 = None
                st["why"][r.get("sharedMesh")] = "uv0 是色块坐标（分布 %g），贴图按参考色铺" % uspan
        r["triangles"] = None if tris is None else tris.tolist()
        r["uv0"] = None if uv0 is None else np.round(uv0, 6).tolist()
        if duv is not None:
            r["uv0Ref"] = np.round(duv, 6).tolist()
        r["triSlots"] = spans
        r["allVerticesWorld"] = None if pos is None else np.round(pos, 6).tolist()
        r["allVertexCount"] = int(len(pos)) if pos is not None else None
        st["meshes"] += 1
        st["indexed"] += int(tris is not None)
        st["uv"] += int(uv0 is not None)
        st["verts"] += int(pos is not None)
        if tris is None:
            st["unindexed"].append(r.get("sharedMesh"))
            st["why"][r.get("sharedMesh")] = why
        if not r.get("verticesLocal") and not r.get("skinnedVerticesWorld"):
            inst = static_instances(host, mid, all_meshes_of(env))
            if len(inst) == 1:
                world, verts, resid = inst[0]
                r["verticesLocal"] = np.round(verts, 6).tolist()
                r["localToWorld"] = _mat16(world)
                r["instanceSource"] = "static instance: mesh.position * I (bindpose*meshWorld resid %.2e)" % resid
            else:
                st["why"][r.get("sharedMesh")] = "%d 个实例共享同一网格且共享数据里没有顶点，无法归到本节点" % len(inst)
    write_json(s, out_path)
    return s, st


def _mat16(m):
    return [float(m[i, j]) for i in range(4) for j in range(4)]


def all_meshes_of(env):
    """包内全部 MeshData（走 `tools.hcr.mesh.mesh_index` 的同一套解码）。"""
    from tools.hcr import mesh as hcr_mesh
    _o, meshes = hcr_mesh.mesh_index(env)
    return meshes


def _meshfilter_mesh(env, objs, host, node):
    """刚性件（MeshRenderer）的网格在 MeshFilter 上：按节点 Transform 找回，返回 Mesh 的 path_id。

    `tools/hcr` 的 `renderer.sharedMesh` 对这类件是 `null`（`MeshRenderer` 自己不带 `m_Mesh`），
    快照的 `meshFilter.sharedMesh` 记了网格名；这里用同一个 MeshFilter 读 `m_Mesh` 引用，避免重名歧义。
    """
    from tools.hcr import scene as scene_mod
    _mf, gen = None, (node.get("meshFilter") or {})
    want = gen.get("sharedMesh")
    if not want:
        return None
    leaf = (node.get("path") or "").rsplit("/", 1)[-1]
    for pid, o in objs.items():
        if o.type.name != "GameObject" or host.graph.go_name.get(pid) != leaf:
            continue
        for cid in host.graph.go_components.get(pid, []):
            co = objs.get(cid)
            if co is None or co.type.name != "MeshFilter":
                continue
            mp = scene_mod.ppid(co.read_typetree().get("m_Mesh"))
            mo = objs.get(mp)
            if mo is not None and mo.type.name == "Mesh":
                if mo.read_typetree().get("m_Name") == want:
                    return mp
    return None


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    targets = ([(s["id"], s["category"], s["row"]) for s in SITES] if a.all_sites
               else [(a.id or a.category, a.category, a.row)])
    for sid, cat, row in targets:
        out = os.path.join(a.out, sid + ".json")
        s, st = export_site(a.game, cat, row, out, site_id=sid,
                            prefab=[x for x in SITES if x["id"] == sid][0].get("prefab"))
        n_skin = sum(1 for n in s["nodes"] if (n.get("renderer") or {}).get("skinnedVerticesWorld"))
        n_rigid = sum(1 for n in s["nodes"] if (n.get("meshRenderer") or {}).get("verticesLocal"))
        ntex = sum(1 for t in s.get("textures") or [] if t.get("uri"))
        print("%-6s %-14s %-26s %-24s mesh=%-3d(idx=%d uv=%d verts=%d) skin=%-2d rigid=%-2d tex=%d%s"
              % (sid, cat, s["source"].get("bundleRel"), s["source"]["prefab"], st["meshes"],
                 st["indexed"], st["uv"], st["verts"], n_skin, n_rigid, ntex,
                 ("  NO-TRIS=" + ",".join(sorted(set(str(k) for k in st["unindexed"])))) 
                 if any(st["unindexed"]) else ""))
        if any(st["unindexed"]):
            print("       原因 " + "; ".join(sorted(set("%s: %s" % (k, v)
                                                     for k, v in st["why"].items()))))
    if getattr(a, "bones", False):
        for t in SITES:
            if not t.get("frame"):
                continue
            p = os.path.join(a.out, "bones_%s.json" % t["id"])
            b = bone_snapshot(t["category"], t["row"], t.get("meshes"), a.game, t.get("prefab"))
            write_json(b, p)
            print("%-6s bones=%d -> %s" % (t["id"], len(b["nodes"]), os.path.relpath(p, ROOT)))
    return 0


# --------------------------------------------------------------------------- 单件 / 真值机位
def parse_size(text):
    """`--size 1920x1080` / `--size 512` -> (W, H)；None 原样返回。"""
    if text is None or isinstance(text, (tuple, list)):
        return text
    t = str(text).strip().lower().replace("×", "x").replace("*", "x")
    if "x" in t:
        w, h = t.split("x", 1)
        return (int(w), int(h))
    n = int(t)
    return (n, n)


def _matrix(values):
    if not isinstance(values, (list, tuple)) or len(values) != 16:
        return None
    try:
        m = np.asarray(values, dtype=np.float64).reshape(4, 4)
    except (TypeError, ValueError):
        return None
    return m if np.all(np.isfinite(m)) else None


def pixel_rect(doc, canvas_w, canvas_h):
    """Unity `pixelRect` 是左下角原点，返回左上角原点的 (x, y, w, h) 或 (None, 原因)。"""
    cam = doc.get("camera") or {}
    for holder, name in ((cam, "camera.pixelRect"), (doc, "pixelRect")):
        v = holder.get("pixelRect")
        if isinstance(v, (list, tuple)) and len(v) == 4:
            try:
                x, y, w, h = [float(t) for t in v]
            except (TypeError, ValueError):
                continue
            if not np.all(np.isfinite([x, y, w, h])) or w <= 0 or h <= 0:
                return None, "%s 不是有效的 4 个数（%r）" % (name, v)
            top = canvas_h - (y + h)
            if x < 0 or top < 0 or x + w > canvas_w + 0.5 or top + h > canvas_h + 0.5:
                return None, ("%s=[%g,%g,%g,%g] 超出截图 %dx%d（Unity 左下角原点，已换到左上）"
                              % (name, x, y, w, h, canvas_w, canvas_h))
            return (x, top, w, h), None
    render = doc.get("render") or {}
    sw, sh = render.get("screenWidth"), render.get("screenHeight")
    vr = cam.get("viewportRect")
    if isinstance(vr, (list, tuple)) and len(vr) == 4 and sw and sh:
        if int(sw) == canvas_w and int(sh) == canvas_h:
            vx, vy, vw, vh = [float(t) for t in vr]
            return (vx * sw, (1.0 - vy - vh) * sh, vw * sw, vh * sh), None
    return None, ("真值 JSON 没有可用的 pixelRect（camera.pixelRect / pixelRect / "
                  "viewportRect×render.screenWidth/Height 都没有）")


class TruthCamera(object):
    """真值相机：`clip = P·V·[x,y,z,1]`，`ndc=clip.xy/clip.w`，
    屏幕 `x = px+(0.5+0.5·ndc.x)·pw`、`y = py+(0.5-0.5·ndc.y)·ph`（PNG 行向下的左上原点）。"""

    source = "truth"

    def __init__(self, V, P, rect, canvas, view="front"):
        self.V, self.P = V, P
        self.px, self.py, self.pw, self.ph = rect
        self.W, self.H = int(canvas[0]), int(canvas[1])
        self.view = view

    def clip(self, verts):
        v = np.asarray(verts, dtype=np.float64)
        hom = np.concatenate([v, np.ones((len(v), 1))], axis=1)
        return (hom @ self.V.T) @ self.P.T

    def to_screen(self, c):
        w = c[:, 3]
        ndc = c[:, :2] / np.where(np.abs(w) < 1e-9, 1e-9, w)[:, None]
        sx = self.px + (0.5 + 0.5 * ndc[:, 0]) * self.pw
        sy = self.py + (0.5 - 0.5 * ndc[:, 1]) * self.ph
        return sx, sy, w

    def project(self, verts, ss=1.0):
        sx, sy, w = self.to_screen(self.clip(verts))
        return sx * ss, sy * ss, w

    def describe(self):
        return {"source": self.source, "view": self.view,
                "pixelRect": [self.px, self.py, self.pw, self.ph],
                "canvas": [self.W, self.H],
                "worldToCameraMatrix": self.V.reshape(-1).tolist(),
                "projectionMatrix": self.P.reshape(-1).tolist()}


def truth_camera(doc, canvas, view="front"):
    cam = doc.get("camera")
    if not isinstance(cam, dict):
        return None, "没有 `camera` 段"
    V = _matrix(cam.get("worldToCameraMatrix"))
    P = _matrix(cam.get("projectionMatrix"))
    if V is None:
        return None, "`camera.worldToCameraMatrix` 缺失或不是 16 个数"
    if P is None:
        return None, "`camera.projectionMatrix` 缺失或不是 16 个数"
    if abs(float(np.linalg.det(V))) < 1e-12:
        return None, "`camera.worldToCameraMatrix` 奇异（det≈0）"
    if abs(float(np.linalg.det(P[:3, :3]))) < 1e-12:
        return None, "`camera.projectionMatrix` 奇异（det≈0）"
    rect, why = pixel_rect(doc, int(canvas[0]), int(canvas[1]))
    if rect is None:
        return None, why
    return TruthCamera(V, P, rect, canvas, view), None


# --------------------------------------------------------------------------- 任意快照的几何补齐
_BUNDLE_CACHE = {}


def bundle_geometry(bundle):
    """`source.bundle` -> ({网格名: 类型树}, {网格名: 局部顶点})。只在快照缺三角形时打开包。"""
    if not bundle:
        return {}, {}
    if bundle in _BUNDLE_CACHE:
        return _BUNDLE_CACHE[bundle]
    from UnityPy import Environment
    from UnityPy.enums import ClassIDType
    from tools.hcr import mesh as hcr_mesh
    env = Environment()
    env.load_file(bundle)
    trees = {}
    for o in env.objects:
        if o.type == ClassIDType.Mesh:
            t = o.read_typetree()
            trees.setdefault(t.get("m_Name"), t)
    positions = {}
    try:
        _objs, meshes = hcr_mesh.mesh_index(env)
    except Exception:
        meshes = []
    for m in meshes:
        if m.positions is not None:
            positions.setdefault(m.name, m.positions)
    _BUNDLE_CACHE[bundle] = (trees, positions)
    return _BUNDLE_CACHE[bundle]


def index_tris(tree):
    """`m_IndexBuffer` -> (T,3)；越界或长度不整除返回 None。"""
    raw = tree.get("m_IndexBuffer")
    if not raw:
        return None
    width = 2 if int(tree.get("m_IndexFormat") or 0) == 0 else 4
    idx = np.frombuffer(bytes(raw), dtype="<u2" if width == 2 else "<u4")
    if idx.size == 0 or idx.size % 3:
        return None
    tris = idx.reshape(-1, 3).astype(np.int64)
    nverts = int(tree["m_VertexData"]["m_VertexCount"])
    return None if int(tris.max()) >= nverts else tris


def _mesh_name(node, r):
    return r.get("sharedMesh") or ((node.get("meshFilter") or {}).get("sharedMesh"))


def _flat(value):
    a = np.asarray(value or [], dtype=np.float64)
    return a.reshape(-1, 3) if a.ndim == 1 and a.size else a


def ensure_geometry(snap, runtime=None):
    """补齐快照里出图要用的三角形/顶点；`runtime`（探针 on/<id>.json）按网格名覆盖成运行时世界几何。

    内核快照的 `skinnedVerticesWorld` 已经是角色空间；探针快照里它是**扁平数组**（每 3 个数一个
    顶点），这里统一成 (N,3)。刚性 `MeshRenderer` 的顶点不在快照里，按 `source.bundle` 的网格
    顶点 × 节点 `localToWorld` 补。返回补了什么/缺什么。
    """
    src = snap.data.get("source") or {}
    bundle = src.get("bundle")
    trees, positions = bundle_geometry(bundle) if bundle else ({}, {})
    runtime_by_name = {}
    for n in (runtime or {}).get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer")
        if not r:
            continue
        name = _mesh_name(n, r)
        if name:
            runtime_by_name.setdefault(name, []).append((n, r))
    report = {"bundle": bundle, "runtime": bool(runtime), "meshes": [], "missing": []}
    for n in snap.data.get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer")
        if not r:
            continue
        name = _mesh_name(n, r)
        used_runtime = None
        if name in runtime_by_name:
            cands = runtime_by_name[name]
            tail = (n.get("path") or "").rsplit("/", 1)[-1]
            node, rr = next((c for c in cands
                             if (c[0].get("path") or "").rsplit("/", 1)[-1] == tail), cands[0])
            used_runtime = node.get("path")
            sw = _flat(rr.get("skinnedVerticesWorld"))
            if sw.size:
                r["skinnedVerticesWorld"] = sw.tolist()
                r["verticesLocal"] = None
            else:
                m = _mat(node.get("localToWorld"))
                if m is not None:
                    r["localToWorld"] = _mat16(m)
                if not r.get("verticesLocal") and positions.get(name) is not None:
                    r["verticesLocal"] = np.round(positions[name], 6).tolist()
        if not (r.get("skinnedVerticesWorld") or r.get("allVerticesWorld")
                or r.get("verticesLocal")) and positions.get(name) is not None:
            r["verticesLocal"] = np.round(positions[name], 6).tolist()
            m = _mat(n.get("localToWorld"))
            if m is not None:
                r["localToWorld"] = _mat16(m)
        tree = trees.get(name)
        if tree is not None and not r.get("triangles"):
            tris = index_tris(tree)
            if tris is not None:
                r["triangles"] = tris.reshape(-1).tolist()
                r["triSlots"] = [[0, 0, len(tris)]]
        ok = bool(r.get("triangles")) and bool(
            r.get("skinnedVerticesWorld") or r.get("verticesLocal") or r.get("allVerticesWorld"))
        report["meshes"].append({"mesh": name, "runtime": used_runtime,
                                 "triangles": len(r.get("triangles") or []) // 3, "ok": ok})
        if not ok:
            report["missing"].append(name or n.get("path"))
    return report


def frame_skeleton(site, bones_dir):
    """部位 -> 角色空间骨架（`frame_of` 的参照）。

    acc/hair 以素体骨架的 `cf_j_head` 为锚（与 `load_frames` 的同一条配对/回退路径）；
    cloth/shoes/body/head 用素体骨架。骨架快照由 `export --bones` 落在 `snap/bones_*.json`。
    """
    if not bones_dir:
        return None, {"used": None, "reason": "没给骨架目录（--bones）"}
    body = os.path.join(bones_dir, "bones_body.json")
    if not os.path.isfile(body):
        return None, {"used": None, "reason": "缺 %s（先跑 export --bones）" % body}
    base = bone_paths(json.load(open(body, encoding="utf-8")))
    note = {"used": os.path.relpath(body, ROOT), "bones": len(base),
            "site": site["id"], "anchor": "cf_j_head"}
    if site["id"] in ("acc", "hair"):
        hp = os.path.join(bones_dir, "bones_head.json")
        if os.path.isfile(hp):
            anchor = head_anchor(bone_paths(json.load(open(hp, encoding="utf-8"))))
            if anchor is not None:
                base["__head_anchor__"] = anchor
                note["headAnchor"] = os.path.relpath(hp, ROOT)
    return base, note


def apply_frames(snap, site, base):
    """把快照里的骨架局部顶点换到角色空间；逐件记 `frame_of` 的命中方式。"""
    hits = []
    for n in snap.data.get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer")
        if not r or not r.get("skinnedVerticesWorld"):
            continue
        own = {p: np.asarray(m, dtype=np.float64).reshape(4, 4)
               for p, m in zip(r.get("bonePaths") or [], r.get("boneLocalToWorld") or [])}
        M, note = frame_of(r, own, base)
        mesh = r.get("sharedMesh")
        if M is not None:
            v = _flat(r["skinnedVerticesWorld"])
            r["skinnedVerticesWorld"] = (v @ M[:3, :3].T + M[:3, 3]).tolist()
            r["verticesLocal"] = None
        hits.append({"mesh": mesh, "framed": bool((note or {}).get("framed")),
                     "how": (note or {}).get("how"), "bones": (note or {}).get("bones"),
                     "spread": (note or {}).get("spread"),
                     "reason": (note or {}).get("reason")})
    return hits


def raster_rect(parts, cam, cull_back=True):
    """矩形画布光栅：`cam` 是 `TruthCamera`（clip/to_screen）或 fallback `Camera`（project）。"""
    W, H = cam.W, cam.H
    idb = np.full((H, W), -1, np.int32)
    zb = np.full((H, W), np.inf, np.float64)
    for pi, part in enumerate(parts):
        if hasattr(cam, "clip"):
            sx, sy, sz = cam.to_screen(cam.clip(part.verts))
        else:
            sx, sy, sz = cam.project(part.verts, 1.0)
        tri = part.tris
        X, Y, Z = sx[tri], sy[tri], sz[tri]
        A = (X[:, 1] - X[:, 0]) * (Y[:, 2] - Y[:, 0]) - (Y[:, 1] - Y[:, 0]) * (X[:, 2] - X[:, 0])
        sel = (A < 0) if cull_back else np.ones(len(A), bool)
        _fill(X[sel], Y[sel], Z[sel], idb, zb, pi)
    return {"idbuf": idb, "zbuf": zb, "size": (W, H)}


# ---------------------------------------------------------------- 参照件遮挡
def _depth_axis(cam):
    """相机的视线方向（世界坐标单位向量，指向画面更远处）：参照件沿它后移就离相机更远。"""
    if hasattr(cam, "V"):
        return -np.asarray(cam.V, np.float64)[:3, :3][2]
    return -np.asarray(cam.R, np.float64)[2]


def pull_back(parts, cam, dist=REFERENCE_DEPTH_BIAS):
    """复制一份参照件、沿视线方向后退 `dist` 米（见 `REFERENCE_DEPTH_BIAS`）。"""
    if not parts or dist == 0.0:
        return list(parts)
    axis = _depth_axis(cam) * float(dist)
    out = []
    for p in parts:
        q = Part(p.name, p.nodePath, np.asarray(p.verts, np.float64) + axis, p.tris,
                 p.slots, p.tint, p.uv, p.spans, p.role, p.frame)
        out.append(q)
    return out


def _tail_matrix(table, tail):
    for path, M in table.items():
        if path.rsplit("/", 1)[-1] == tail:
            return M
    return None


def runtime_head_frame(runtime, snap, bones_dir):
    """游戏帧下的头部参照框（头骨坐标 -> 世界）。返回 (4x4, 命中方式)；拿不到给 (None, 原因)。

    优先级是"证据由强到弱"：样本件的骨矩阵里直接有头骨就用头骨；服装类骨矩阵里有
    `cf_s_headlink`/`cf_s_neck`，用它在静置骨架上的差量换算出头骨；饰品/头发的骨矩阵里没有头骨，
    用它们自己的挂点（`a_n_head(top)` / `ct_hairB|F` 链）反推：运行时节点世界 × 静置垫片的逆。
    """
    game, rest = {}, {}
    for n in (runtime or {}).get("nodes") or []:
        r = n.get("renderer") or n.get("meshRenderer") or {}
        bp = r.get("bonePaths") or []
        if bp:
            mats = np.asarray(r.get("boneLocalToWorld") or [], np.float64).reshape(-1, 4, 4)
            for p, M in zip(bp, mats):
                game[p.rsplit("/", 1)[-1]] = M
    for n in snap.data.get("nodes") or []:
        m = _mat(n.get("localToWorld"))
        if m is not None:
            rest.setdefault((n.get("path") or "").rsplit("/", 1)[-1], m)
    if game:
        if "cf_j_head" in game:
            return game["cf_j_head"], "骨矩阵 cf_j_head"
        bbase, _ = _bones(bones_dir, "bones_body.json")
        if bbase:
            for tail in ("cf_s_headlink", "cf_s_neck"):
                if tail in game and _tail_matrix(bbase, tail) is not None \
                        and _tail_matrix(bbase, "cf_j_head") is not None:
                    return (game[tail] @ np.linalg.inv(_tail_matrix(bbase, tail))
                            @ _tail_matrix(bbase, "cf_j_head")), "骨矩阵 %s 换算头骨" % tail
    hbase, _ = _bones(bones_dir, "bones_head.json")
    item = [(n, _mat(n.get("localToWorld"))) for n in (runtime or {}).get("nodes") or []
            if ((n.get("renderer") or {}).get("sharedMesh") or
                (n.get("meshRenderer") or {}).get("sharedMesh"))
            and n.get("localToWorld")]
    if item:
        name = _mesh_name(item[0][0], (item[0][0].get("renderer")
                                       or item[0][0].get("meshRenderer") or {}))
        placed = None
        for n in snap.data.get("nodes") or []:
            r = n.get("renderer") or n.get("meshRenderer") or {}
            if n.get("localToWorld") and _mesh_name(n, r) == name:
                placed = np.asarray(n["localToWorld"], np.float64).reshape(4, 4)
                break
        if placed is not None:
            for tail in ("a_n_headtop", "a_n_head"):
                anchor = _tail_matrix(hbase, tail) if hbase else None
                if anchor is not None and tail in str(item[0][0].get("path") or ""):
                    return item[0][1] @ np.linalg.inv(placed) @ np.linalg.inv(anchor), \
                        "挂点 %s" % tail
    for tail in ("cf_J_hairB_top", "cf_J_hairF_top"):
        if tail in game and tail in rest and hbase:
            face = _tail_matrix(hbase, "cf_J_FaceUp_ty")
            if face is not None:
                return (game[tail] @ np.linalg.inv(rest[tail]) @ np.linalg.inv(face)), \
                    "发根 %s + 头顶链" % tail
    return None, "骨矩阵与挂点都没命中"


def _bones(bones_dir, name):
    path = os.path.join(bones_dir or REFERENCE_DIR, name)
    if not os.path.isfile(path):
        return None, path
    return bone_paths(json.load(open(path, encoding="utf-8"))), path


def reference_occluders(site, snap, runtime, bones_dir):
    """单件真值出图的参照件（同一张深度缓冲里的遮挡体）。返回 (parts, 读数)。

    只并入**头面**参照：饰品/头发挂在头上，帽檐内侧、发根、脖颈这些地方游戏里被头挡住，离线不
    挡就会多出整片像素。素体参照不进这条路径——样本件是游戏帧位形，素体快照只有静置 T-pose，
    手臂会横插到胸/脸前面（实测 22 掉到 0.16），只有和样本同帧时才并入（`--scenes` 出图那条路
    的素体参照就是同帧）。服装/鞋靠近素体，遮挡来自素体而非头，所以也不并头面参照。
    """
    if site["id"] not in ("acc", "hair"):
        return [], {"used": False, "reason": "该部位遮挡来自素体，素体不在同帧位形"}
    if runtime is None:
        return [], {"used": False, "reason": "没有运行时快照，头部参照无法定位"}
    hpath = os.path.join(bones_dir or REFERENCE_DIR, "head.json")
    if not os.path.isfile(hpath):
        return [], {"used": False, "reason": "缺 %s" % hpath}
    H, how = runtime_head_frame(runtime, snap, bones_dir)
    if H is None:
        return [], {"used": False, "reason": how}
    hs = Snapshot(hpath)
    t = SITE["head"]
    parts = hs.parts(prefab=t.get("prefab"), meshes=t.get("meshes"), role="body")
    if not parts:
        return [], {"used": False, "reason": "头快照里没有可渲染件"}
    out = []
    for p in parts:
        v = (np.asarray(p.verts, np.float64) + HEAD_OFFSET) @ H[:3, :3].T + H[:3, 3]
        out.append(Part(p.name, p.nodePath, v, p.tris, p.slots, p.tint, p.uv, p.spans, "body",
                        p.frame))
    return out, {"used": True, "frame": how, "meshes": [p.name for p in parts],
                 "depthBiasM": REFERENCE_DEPTH_BIAS,
                 "headPos": [round(float(x), 4) for x in H[:3, 3]]}


def _hidden_meshes(runtime):
    """运行时 `childRenderers` 里 `isVisible=false` 的网格名（游戏没画，离线也不该算进轮廓）。"""
    out = set()
    for n in (runtime or {}).get("nodes") or []:
        for c in n.get("childRenderers") or []:
            if c.get("isVisible") is False and c.get("path"):
                out.add(c["path"].rsplit("/", 1)[-1])
    return out


def render_item(snapshot_path, site=None, camera=None, size=None, mode="flat", cull="back",
                runtime=None, bones_dir=None, game=DEFAULT_GAME, out_png=None, view="front"):
    """按任意快照出**单件**图；返回读数与掩膜（`_mask`）。

    - `runtime`：探针 on/<id>.json，给运行时 `skinnedVerticesWorld`（角色空间）与刚性件
      `localToWorld`，按网格名覆盖快照几何；
    - `camera`：真值 `TruthCamera`；不给就用 fallback 机位（`size` 支持 1920x1080）；
    - `bones_dir`：`snap/bones_*.json` 所在目录；acc/hair 用素体骨架的 `cf_j_head` 锚点换算，
      逐件把 `frame_of` 命中方式写进 `frames`；有 `runtime` 时顶点已是角色空间，不再套骨架。
      不给时按 `REFERENCE_DIR`，参照快照（`head.json`）也从这里取。
    - 遮挡：饰品的头面参照按运行时骨矩阵摆进同一帧，和样本件共用一张深度缓冲（见
      `reference_occluders`）；`occlusion` 记命中方式与深度容差，`hiddenMeshes` 记被
      `isVisible=false` 剔掉的网格。
    """
    snap = Snapshot(snapshot_path)
    if site is None:
        site = site_of_snapshot(snapshot_path)
    if mode != "flat":
        raise SystemExit("单件出图目前只支持 --mode flat（%s）" % mode)
    geo = ensure_geometry(snap, runtime)
    if runtime is not None:
        frames = {"skeleton": {"used": None,
                               "reason": "几何来自运行时快照（skinnedVerticesWorld 已角色空间），未套骨架"},
                  "parts": []}
    else:
        frames = None
        if bones_dir:
            base, fb = frame_skeleton(site, bones_dir)
            if base is not None:
                frames = {"skeleton": fb, "parts": apply_frames(snap, site, base)}
            else:
                frames = {"skeleton": fb, "parts": []}
    src = snap.data.get("source") or {}
    parts = snap.parts(prefab=src.get("prefab"), role="sample", tint=SAMPLE)
    if not parts:
        parts = snap.parts(role="sample", tint=SAMPLE)
    if not parts:
        raise SystemExit("%s 在快照里没有可渲染件（缺 triangles 或顶点）" % site["id"])
    W, H = parse_size(size) or (FALLBACK["size"], FALLBACK["size"])
    hidden = _hidden_meshes(runtime)
    if hidden:
        parts = [p for p in parts if p.name.rsplit("/", 1)[-1] not in hidden]
        if not parts:
            raise SystemExit("%s 的网格在运行时全部不可见（isVisible=false）" % site["id"])
    if camera is None:
        camera = Camera(view, aim(site, parts), _lateral(site, view, parts))
        camera.W, camera.H = W, H
    else:
        camera.W, camera.H = W, H
    occ, occ_info = reference_occluders(site, snap, runtime, bones_dir)
    if occ:
        occ_info["names"] = [p.name for p in occ]
    rb = raster_rect(parts + pull_back(occ, camera), camera, cull_back=(cull == "back"))
    mask = np.isin(rb["idbuf"], np.arange(len(parts)))
    img = np.full((H, W, 3), BG, np.uint8)
    img[mask] = SAMPLE
    info = {"snapshot": os.path.abspath(snapshot_path), "site": site["id"],
            "part": site["part"], "view": view, "mode": mode, "cull": cull,
            "xray": False, "size": [W, H], "camera": camera.describe(),
            "meshes": [p.name for p in parts], "bodyRefs": [p.name for p in occ],
            "occlusion": occ_info, "hiddenMeshes": sorted(hidden),
            "pixels": int(mask.sum()),
            "bbox": bbox(mask), "geometry": geo, "frames": frames, "flatColors":
            {"sample": list(SAMPLE)}}
    if out_png:
        save(img, out_png)
        info["path"] = out_png
    info["_mask"] = mask
    return info


# --------------------------------------------------------------------------- 主流程
def site_of_snapshot(path):
    """快照属于哪一类部位。认 `source.site` / `source.category`；内核快照没有这两项时按
    prefab 名认（`p_cf_top_*`/`*_top` -> cloth、`p_acs_*`/`*acc*` -> acc、`hair` -> hair…）。"""
    src = (Snapshot(path).data.get("source") or {})
    if src.get("site") in SITE:
        return SITE[src["site"]]
    cat = src.get("category") or ""
    for t in SITES:
        if t["category"] == cat:
            return t
    for name in ("bo_head", "co_top", "co_shoes", "ao_head", "bo_hair", "ao_"):
        if str(cat).startswith(name):
            return SITE[{"bo_head": "body", "co_top": "cloth", "co_shoes": "shoes",
                         "ao_head": "acc", "bo_hair": "hair", "ao_": "acc"}[name]]
    label = ("%s %s" % (src.get("prefab") or "", src.get("bundle") or "")).lower()
    rules = (("hair", "hair"), ("hair_", "hair"), ("shoes", "shoes"), ("shoe", "shoes"),
             ("acs", "acc"), ("acc", "acc"), ("top", "cloth"), ("cloth", "cloth"),
             ("bot", "cloth"), ("skirt", "cloth"), ("body", "body"), ("head", "head"))
    for key, sid in rules:
        if key in label:
            return SITE[sid]
    if src.get("prefab"):
        for t in SITES:
            if t.get("prefab") and t["prefab"] in str(src["prefab"]):
                return t
    raise SystemExit("认不出 %s 属于哪类部位（source.category=%r、prefab=%r）"
                     % (path, cat, src.get("prefab")))


def resolve_snap(a, sid):
    """单件模式的快照：`--snapshot` 给的全用，否则取 `<out>/snap/<site>.json`。"""
    if a.snapshot:
        return [p for p in a.snapshot]
    p = os.path.join(a.out, "snap", sid + ".json")
    if not os.path.isfile(p):
        raise SystemExit("找不到 %s；先跑 `hcr_view.py export --all-sites --out %s/snap`"
                         % (p, a.out))
    return [p]


def head_anchor(head_base):
    """角色空间里的"头顶"锚点：`cf_J_FaceUp_tz`（面部朝上的基准骨），没有就用 `cf_j_head`。

    头/脸的网格在 `oo_base` 里没有运行时骨架（`p_cf_jm_head_00` 下所有节点都在原点，顶点只是
    头骨局部坐标），要摆到素体的头上就得借素体骨架里 `cf_j_head` 这类真实的头骨世界矩阵。
    """
    for path, H in (head_base or {}).items():
        if path.rsplit("/", 1)[-1].startswith("cf_J_FaceUp"):
            return H
    for path, H in (head_base or {}).items():
        if path.rsplit("/", 1)[-1] in ("cf_j_head", "cf_J_Head", "cf_J_haed"):
            return H
    for path, H in (head_base or {}).items():
        if "N_cf_haed" in path:
            return H
    return None


def base_with_anchor(base):
    """骨架表去掉标记键（`__head_anchor__` 是饰品用的锚点，不参与按父节点名比对）。"""
    return {k: v for k, v in (base or {}).items() if not k.startswith("__")}


# 头像网格相对 `cf_j_head` 骨节点的平移（头骨局部原点 → 头的实际位置，单位 m）
HEAD_OFFSET = np.array([0.0, -0.037, 0.083])


def pair_frames(own, base):
    """把本包的骨骼与参照骨架按**尾名**配成对：`[(own_path, base_path), ...]`，长的尾名优先。

    头/脸包的骨骼挂在 `p_cf_jm_head_00/cf_J_N_FaceRoot/...` 下，素体骨架挂在
    `p_cf_jm_body_00/cf_j_root/.../cf_j_head/cf_J_N_FaceRoot/...` 下，只有去掉根前缀的尾名对得上。
    """
    def tail(p):
        parts = p.split("/")
        return "/".join(parts[1:]) if len(parts) > 1 else p

    bmap = {}
    for path in base:
        bmap.setdefault(tail(path), path)
    pairs = []
    for path in own:
        bp = bmap.get(tail(path))
        if bp is not None:
            pairs.append((path, bp))
    return pairs


def rigid_fit(own, base, pairs):
    """`H_base · H_given⁻¹` 的刚性拟合：所有配对骨的平移量用旋转 + 平移闭式解（Kabsch）。

    直接拿一对矩阵相乘会把本包骨骼相对参照骨的局部旋转也带进来（脸骨图里有形变骨），
    解出来的框会歪；这里只拟合平移量，姿态取闭式解出的旋转，框就和素体头骨对齐。
    """
    P, Q = [], []
    for op, bp in pairs:
        H, B = own[op], base[bp]
        if H.shape != (4, 4) or B.shape != (4, 4):
            continue
        P.append(H[:3, 3])
        Q.append(B[:3, 3])
    if len(P) < 3:
        return None, {"framed": False, "reason": "配对骨骼不足 3 根，定不出刚性摆放"}
    P = np.asarray(P)
    Q = np.asarray(Q)
    pc, qc = P.mean(0), Q.mean(0)
    Hm = (P - pc).T.dot(Q - qc)
    U, _S, Vt = np.linalg.svd(Hm)
    d = np.sign(np.linalg.det(Vt.T.dot(U.T)))
    R = Vt.T.dot(np.diag([1.0, 1.0, d])).dot(U.T)
    t = qc - R.dot(pc)
    M = np.eye(4)
    M[:3, :3] = R
    M[:3, 3] = t
    res = np.abs(Q - (P.dot(R.T) + t)).max()
    return M, {"framed": True, "how": "刚性拟合（H_base · H_given⁻¹，旋转一致骨）",
               "bones": int(len(P)), "spread": float(res)}


def frame_of(r, own, base):
    """本包里的包装节点 -> 角色空间矩阵。

    1. 按尾名配对后做刚性拟合（头/脸/鞋这类包内骨骼与素体同名不同根）；
    2. 配不上对的（帽子这类无骨骼刚性件）：用容器节点世界矩阵；
    3. 一根都对不上的预置体：借素体头骨（`cf_j_head`）的世界矩阵，顶点即头骨局部坐标。

    解不出就返回 `None` + 原因（调用方标 `framed=false`）。
    """
    pairs = pair_frames(own, base)
    if pairs:
        M, note = rigid_fit(own, base, pairs)
        if M is not None:
            return M, note
    for path, H in base.items():
        if path.rsplit("/", 1)[-1] in ("n_c", "N_move", "n_head", "N_head"):
            return H.copy(), {"framed": True, "bone": path, "baseBone": path,
                              "how": "容器节点世界矩阵", "bones": 0, "spread": 0.0}
    for path, H in base.items():
        if path.rsplit("/", 1)[-1] == "cf_j_head":
            R = H[:3, :3].copy()
            t = H[:3, 3] - R.dot(HEAD_OFFSET)
            M = np.eye(4)
            M[:3, :3] = R
            M[:3, 3] = t
            return M, {"framed": True, "how": "素体头骨（cf_j_head）· 头骨局部原点偏移",
                       "bone": path, "bones": 0, "spread": 0.0}
    return None, {"framed": False, "reason": "本包与骨架包没有同名骨骼",
                  "ownBones": [n.rsplit("/", 1)[-1] for n in list(own)[:6]]}


def bone_paths(snap):
    """骨骼包快照 -> {节点路径: 世界矩阵}。"""
    return {n["path"]: np.asarray(n["localToWorld"], dtype=np.float64).reshape(4, 4)
            for n in snap.get("nodes") or [] if n.get("localToWorld")}


def load_frames(a, site):
    """该部位需要的骨架 -> ({部位 id: 角色空间骨架 {节点路径: 世界矩阵}}, 本部位说明)。

    有 `frame` 的部位（发/饰品）顶点是包裹骨骼局部坐标，需要素体骨架做换算；素体/头/服装/鞋
    的顶点本来就在角色空间，`base=None` 表示不做换算。缺快照就返回 `framed=false`。
    """
    need = set()
    snaps, notes = {}, {}
    na = []

    def _need(sid):
        if sid not in need:
            need.add(sid)
            na.append(sid)

    _need(site["id"])
    _need("head" if site["id"] == "body" else "body")
    for sid in na:
        p = os.path.join(a.out, "snap", "bones_%s.json" % sid)
        if not os.path.isfile(p):
            if not a.build_bones:
                notes[sid] = {"framed": False, "reason": "缺 %s（先跑 export --bones）"
                              % os.path.relpath(p, ROOT)}
                continue
            t = SITE[sid]
            s = bone_snapshot(t["category"], t["row"], t.get("meshes"), a.game, t.get("prefab"))
            write_json(s, p)
        snaps[sid] = Snapshot(p).data
    base = {"base_" + sid: None for sid in need}
    own = site["id"]
    other = (SITE["head"] if own == "body" else SITE["body"])["id"]
    if other in snaps:
        lab = "base_" if site["id"] == "body" else "site_"
        base[lab + other] = bone_paths(snaps[other])
    base["site_" + own] = bone_paths(snaps[own]) if own in snaps else None
    if own not in need or own not in snaps:
        return base, {"framed": True, "frame": "identity"}
    base[own] = bone_paths(snaps[own])
    if site["id"] == "acc":
        hp = os.path.join(a.out, "snap", "bones_head.json")
        if not os.path.isfile(hp) and a.build_bones:
            t = SITE["head"]
            write_json(bone_snapshot(t["category"], t["row"], t.get("meshes"), a.game,
                                     t.get("prefab")), hp)
        sid_snap = Snapshot(hp).data if os.path.isfile(hp) else None
        anchor = head_anchor(bone_paths(sid_snap) if sid_snap else None)
        if anchor is not None:
            base[own]["__head_anchor__"] = anchor
    return base, {"framed": True, "frame": "per-part",
                  "boneSnapshot": "snap/bones_%s.json" % own,
                  "boneSnapshotDir": os.path.join(a.out, "snap")}


def render_site(a, site, snap_path):
    snap = Snapshot(snap_path)
    frames, note = load_frames(a, site)
    if not note.get("framed", True):
        print("  UNFRAMED %s: %s —— 按包内局部坐标出图，位置不作数"
              % (site["id"], note.get("reason")))
    out_dir = os.path.join(a.out, site["id"])
    modes = ["texture", "flat", "heat", "nofill"] if (a.scenes and a.sweep) else [a.mode]
    views = [v for v in a.views.split(",") if v]
    extra_views = {"xray": (a.views, a.xray)}
    recs = []
    runs = [(v, m, a.xray) for v in views for m in modes]
    if a.scenes and a.sweep:
        runs += [(v, m, True) for v in views for m in modes if m != "nofill"]
    for view, mode, xray in runs:
        base = "%s_%s_%s%s" % (site["id"], mode, view, "_xray" if xray else "")
        png = os.path.join(out_dir, base + ".png")
        tag = "%s %s %s%s" % (site["id"], view, mode, " +xray" if xray else "")
        try:
            info = render_view(snap, site, view, mode, a.cull, xray, png,
                               flat_color=parse_color(a.flat_color), size=a.size,
                               frames=frames, flat_body_color=parse_color(a.flat_body_color))
        except SystemExit as e:
            print("  UNRULEABLE %-34s %s" % (tag, e))
            recs.append({"site": site["id"], "part": site["part"], "view": view,
                         "mode": mode, "xray": xray, "status": "UNRULEABLE",
                         "reason": str(e)})
            continue
        rec = sidecar(info, snap_path, site, {
            "status": "OK", "framed": bool(note.get("framed", True)),
            "frame": {k: v for k, v in note.items()},
            "renderCommand": {"snapshot": os.path.abspath(snap_path), "views": view,
                              "mode": mode, "cull": a.cull, "xray": xray,
                              "flatColor": parse_color(a.flat_color)}})
        write_json(rec, os.path.join(out_dir, base + ".json"))
        if mode == "texture" and not xray:
            label = stamp(info, site, view, snap_path)
            img = Image.open(png).convert("RGB")
            ImageDraw.Draw(img).text((6, 6), label, fill=(0, 0, 0))
            img.save(png)
            info["label"] = label
        recs.append({"site": site["id"], "part": site["part"], "view": view, "mode": mode,
                     "xray": xray, "status": "OK", "png": png, "bbox": info["bbox"],
                     "pixels": info["pixels"], "size": info["size"]})
        print("  %-40s bbox=%s px=%d" % (os.path.basename(png), info["bbox"], info["pixels"]))
    return recs


def make_sheets(a, site, recs, snap_path):
    """对照图：同一件的四模式 × 多视角，拼成一张。"""
    snap = Snapshot(snap_path)
    views = [v for v in a.views.split(",") if v]
    if a.scenes and a.sweep:
        for xray in (False, True):
            paths, labels = [], []
            for mode in ("texture", "flat", "heat", "nofill"):
                for view in views:
                    if mode == "nofill" and xray:
                        continue
                    p = os.path.join(a.out, site["id"], "%s_%s_%s%s.png"
                                     % (site["id"], mode, view, "_xray" if xray else ""))
                    if os.path.isfile(p):
                        paths.append(p)
                        labels.append("%s %s%s" % (mode, view, " xray" if xray else ""))
            if paths:
                out = os.path.join(a.out, "compare", "%s_modes%s.png"
                                   % (site["id"], "_xray" if xray else ""))
                sheet(paths, labels, out, cols=len(views))
                print("  sheet", os.path.relpath(out, a.out))
        paths, labels = [], []
        for mode in ("texture", "flat", "heat"):
            for x in (False, True):
                p = os.path.join(a.out, site["id"], "%s_%s_%s%s.png"
                                 % (site["id"], mode, "front", "_xray" if x else ""))
                if os.path.isfile(p):
                    paths.append(p)
                    labels.append("%s front%s" % (mode, " xray" if x else ""))
        if paths:
            out = os.path.join(a.out, "compare", "%s_control.png" % site["id"])
            sheet(paths, labels, out, cols=2)
            print("  sheet", os.path.relpath(out, a.out))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hcr_view", description="T05 快照预览器")
    sub = ap.add_subparsers(dest="cmd")
    e = sub.add_parser("export", help="把包读成快照（调用 tools/hcr 同一套解码）")
    e.add_argument("--all-sites", action="store_true")
    e.add_argument("--category")
    e.add_argument("--row", type=int, default=0)
    e.add_argument("--id", default=None)
    e.add_argument("--game", default=DEFAULT_GAME)
    e.add_argument("--out", required=True)
    e.add_argument("--bones", action="store_true")
    e.set_defaults(func=cmd_export)

    ap.add_argument("--snapshot", action="append", default=[])
    ap.add_argument("--views", default="front,back,left,three")
    ap.add_argument("--out", default=os.path.join(ROOT, "work", "view"))
    ap.add_argument("--mode", default="texture", choices=("texture", "flat", "heat", "nofill"))
    ap.add_argument("--cull", default="back", choices=("back", "off"))
    ap.add_argument("--xray", action="store_true")
    ap.add_argument("--flat-color", default=None)
    ap.add_argument("--flat-body-color", default=None)
    ap.add_argument("--scenes", action="store_true")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--build-bones", action="store_true")
    ap.add_argument("--game", default=DEFAULT_GAME)
    ap.add_argument("--size", default=None,
                    help="画布：`1920x1080` 或正方形边长（默认按模式/快照）")
    ap.add_argument("--camera", default=None,
                    help="真值 JSON（含 camera.worldToCameraMatrix/projectionMatrix/pixelRect）")
    ap.add_argument("--bones-dir", default=None,
                    help="骨架快照目录（默认 <out>/snap，读 bones_body.json / bones_head.json）")
    ap.add_argument("--site", default=None, choices=sorted(SITE),
                    help="强制部位（认不出快照来源时用）")
    a = ap.parse_args(argv)
    if a.cmd == "export":
        return a.func(a)
    if not a.scenes and not a.snapshot:
        raise SystemExit("要么 --snapshot <json>，要么 --scenes（六类部位）")
    size = parse_size(a.size)
    if not a.scenes:
        # 任意快照单件出图：内核/真值快照没有 source.site，或缺三角形，走 ensure_geometry 补齐。
        sn = Snapshot(a.snapshot[0])
        src = sn.data.get("source") or {}
        if a.site or a.camera or not src.get("site"):
            site = SITE[a.site] if a.site else site_of_snapshot(a.snapshot[0])
            camera, cam_note = None, None
            if a.camera:
                doc = json.load(open(a.camera, encoding="utf-8"))
                canvas = size
                if canvas is None:
                    shot = doc.get("screenshotPath")
                    if shot and os.path.isfile(shot):
                        canvas = Image.open(shot).size
                canvas = canvas or (1920, 1080)
                camera, why = truth_camera(doc, canvas)
                if camera is None:
                    raise SystemExit("相机算不出：%s" % why)
                cam_note = os.path.abspath(a.camera)
            bones_dir = a.bones_dir or os.path.join(ROOT, "work", "view", "snap")
            for view in [v for v in a.views.split(",") if v]:
                stem = os.path.splitext(os.path.basename(a.snapshot[0]))[0]
                png = os.path.join(a.out, site["id"],
                                   "%s_%s_%s.png" % (stem, view, a.mode))
                info = render_item(a.snapshot[0], site=site, camera=camera, size=size,
                                   mode=a.mode, cull=a.cull, bones_dir=bones_dir, game=a.game,
                                   out_png=png, view=view)
                rec = sidecar(info, a.snapshot[0], site, {
                    "status": "OK", "cameraFile": cam_note,
                    "geometry": info["geometry"], "frames": info["frames"]})
                write_json(rec, os.path.splitext(png)[0] + ".json")
                sk = (info["frames"] or {}).get("skeleton") or {}
                print("%-36s %s bbox=%s px=%d skeleton=%s frames=%s"
                      % (os.path.relpath(png, ROOT), info["camera"]["source"], info["bbox"],
                         info["pixels"], sk.get("used"),
                         [(h["mesh"], h["framed"], h.get("how") or h.get("reason"))
                          for h in (info["frames"] or {}).get("parts") or []]))
            return 0
    sites = SITES if a.scenes else [site_of_snapshot(p) for p in a.snapshot[:1]]
    if size is not None and size[0] != size[1]:
        raise SystemExit("--scenes / 视图导出只支持正方形 --size；非方画布走 --camera 单件出图")
    a.size = size[0] if size else None
    if a.build_bones:
        # 出图前把所有骨架备齐：素体/头互相当参照，服装/鞋也拿素体骨架校正
        for sid in ("body", "head"):
            snap_path = os.path.join(a.out, "snap", sid + ".json")
            if os.path.isfile(snap_path):
                load_frames(a, {**SITE[sid], "id": "body" if sid == "head" else "head"})
    all_recs = []
    for site in sites:
        for snap_path in resolve_snap(a, site["id"]):
            site_of = dict(site)
            print("== %s %s" % (site["id"], os.path.relpath(snap_path, ROOT)))
            recs = render_site(a, site_of, snap_path)
            if a.scenes and a.sweep:
                make_sheets(a, site_of, recs, snap_path)
            all_recs.extend(recs)
    ok = sum(1 for r in recs if r["status"] == "OK")
    bad = [r for r in all_recs if r["status"] != "OK"]
    write_json({"runs": all_recs, "ok": ok, "unruleable": bad},
               os.path.join(a.out, "index.json" if a.scenes else "run.json"))
    missing = sorted({s["id"] for s in SITES} - {r["site"] for r in all_recs
                                                 if r["status"] == "OK"})
    if a.scenes:
        print("OK %d 次出图；未出图的部位: %s" % (ok, ",".join(missing) or "无"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())