# -*- coding: utf-8 -*-
"""真值渲染后端：供 `tools.hcr_iou.py` 在比对游戏截图时按快照出单件图与掩膜。

只保留出图所需的库函数——快照解析、几何补齐、真值相机、参照件遮挡、光栅与贴图采样；
没有命令行入口，也不做整目录导出。用户面入口是 `tools/hc_preview.py`。
"""
import json
import math
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))

ROOT = os.path.dirname(HERE)

for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_GAME = os.environ.get("HC_ROOT", r"D:\game_copy\HC")

BG = (255, 255, 255)

SAMPLE = (200, 40, 40)

REFERENCE_DEPTH_BIAS = 0.02

REFERENCE_DIR = os.path.join(ROOT, "work", "view", "snap")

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

FALLBACK = {
    "source": "fallback",
    "type": "perspective (focal px, camera on -Z axis)",
    "scale": 1300.0,
    "size": 1024,
    "height": {"body": 1.15, "cloth": 1.15, "shoes": 0.35, "head": 1.45, "acc": 1.45,
               "hair": 1.45},
    "views": {"front": 0.0, "three": 35.0, "left": 90.0, "back": 180.0, "right": 270.0,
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
    # 屏幕 x 已翻正（见 project），缠绕方向随之取反
    mirror = True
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
        # 屏幕 x 翻正到游戏口径（右手系 look_at → Unity 左手系），与 preview_render.Camera 一致
        sx = self.W * ss / 2.0 - self.f * p[:, 0] / denom * ss
        sy = -self.f * p[:, 1] / denom * ss + self.H * ss / 2.0
        return sx, sy, depth

    def describe(self):
        return {"source": FALLBACK["source"], "view": self.view, "type": FALLBACK["type"],
                "target": [float(v) for v in self.target], "focalPx": self.f,
                "cameraDistance": self.unit, "size": [self.W, self.H],
                "turnDeg": FALLBACK["views"][self.view] if self.view != "top" else "top"}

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

def bbox(mask):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]

def save(arr, path):
    """落盘。`project` 的 sy 是屏幕向下为正的像素行号，与 PNG 的行方向一致，因此不翻。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    Image.fromarray(arr).save(path)
    return path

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

def _res_index(env):
    """包内 `.resS` 流表（与 `tools.hcr.mesh._resS` 同一索引口径，内层文件可能是 reader 对象）。"""
    out = {}
    for _fname, bundle in env.files.items():
        for inner, obj in (bundle.files or {}).items():
            if str(inner).endswith(".resS"):
                out[str(inner)] = obj
    return out

def _mat16(m):
    return [float(m[i, j]) for i in range(4) for j in range(4)]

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
        sel = ((A > 0) if getattr(cam, "mirror", False) else (A < 0)) if cull_back \
            else np.ones(len(A), bool)
        _fill(X[sel], Y[sel], Z[sel], idb, zb, pi)
    return {"idbuf": idb, "zbuf": zb, "size": (W, H)}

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
