# -*- coding: utf-8 -*-
"""出图层：快照 + 机位 + 模式 -> PNG 与读数（`hc_preview render` 的后半段）。

只读快照 JSON 与快照同目录的贴图像素；几何来自 `preview_snapshot`，本模块不再碰包。
画布支持正方形（fallback 机位）与矩形（真值机位）。

两种合成口径：

* `texture` / `flat` / `heat`（旧口径）：样本件双面、**BodyMask** 合成——衣物盖住的像素不画素体，
  只保证"外轮廓对"，看不到鞋口内衬/鞋内底面，也看不到素体挡在衣物前面。
* `game`（游戏口径）：样本件与参照件进**同一个 z-buffer**、样本件按材质 `_Cull`（默认背面剔除）
  单面渲染，素体与衣物按真实深度互相遮挡。游戏里能看到的"脚陷进鞋口"只有在 `game` 口径下才可见。

`--mode heat` 给到素体表面的带符号距离（负 = 陷进体内）。
"""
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

from preview_snapshot import (BG, BODY, HEAT_SCALE, InputError,  # noqa: E402
                             REFERENCE_DIR, SAMPLE, SKIN, SITE, Snapshot,
                             pick_texture)


def parse_color(text):
    """`r,g,b` -> [r,g,b]；空 -> None；格式不对 -> 输入错误（退出码 3）。"""
    if not text:
        return None
    try:
        v = [int(float(x)) for x in str(text).split(",") if x.strip() != ""]
    except ValueError:
        raise InputError("颜色要三个数字，例如 200,40,40（收到 %r）" % text)
    if len(v) != 3:
        raise InputError("颜色要三个通道，例如 200,40,40（收到 %r）" % text)
    return [max(0, min(255, x)) for x in v]


class Unruleable(RuntimeError):
    """这一件/这一次出不了图（缺 UV、缺贴图、看不见参照面）：记 UNRULEABLE，不落占位色图。"""


# --------------------------------------------------------------------------- 机位
# 真值相机未到时的固定机位：正交投影，机位在 `unit` 距离、沿 -Z 看向目标；
# 屏幕 x = W/2 − f·x_cam/unit，y = H/2 − f·y_cam/unit。
FALLBACK = {
    "source": "fallback",
    "scale": 1300.0,
    "size": 1024,
    "unit": 1.6,
    "height": {"body": 1.15, "cloth": 1.15, "shoes": 0.35, "head": 1.45, "acc": 1.45,
               "hair": 1.45},
    "views": {"front": 0.0, "three": 35.0, "left": 90.0, "back": 180.0, "right": 270.0,
              "top": None},
    # 近景：相机目标取样本件在该高度带内的中点，机位距离按 `unit` 收紧
    "closeups": {"waist": {"turn": 0.0, "height": 0.95, "band": 0.14, "unit": 0.62},
                 "waistb": {"turn": 180.0, "height": 0.95, "band": 0.14, "unit": 0.62},
                 "waistl": {"turn": 90.0, "height": 0.95, "band": 0.14, "unit": 0.62},
                 "neck": {"turn": 0.0, "height": 1.34, "band": 0.10, "unit": 0.50},
                 "neckb": {"turn": 180.0, "height": 1.34, "band": 0.10, "unit": 0.50},
                 "hem": {"turn": 0.0, "height": 0.78, "band": 0.12, "unit": 0.62},
                 "legs": {"turn": 0.0, "height": 0.42, "band": 0.42, "unit": 1.35},
                 "legsb": {"turn": 180.0, "height": 0.42, "band": 0.42, "unit": 1.35},
                 "legsl": {"turn": 90.0, "height": 0.42, "band": 0.42, "unit": 1.35},
                 "feet": {"turn": 0.0, "height": 0.18, "band": 0.20, "unit": 0.80}},
    "lateralCenter": ["left", "right"],
    # 头/脸/发饰按头的尺度取景，否则 1024 画布里只有 ~160 px，看不清五官
    "unitById": {"head": 0.55},
    "fitTop": ["head", "acc", "hair"],
    "fitCenter": {"cloth": 1.15, "shoes": 0.35},
}
VIEWS = sorted(list(FALLBACK["views"]) + list(FALLBACK["closeups"]))


def parse_size(text):
    """`1920x1080` / `512` -> (W, H)；None 原样返回；不合法 -> 输入错误（退出码 3）。"""
    if text is None or isinstance(text, (tuple, list)):
        return tuple(text) if text else None
    t = str(text).strip().lower().replace("×", "x").replace("*", "x")
    try:
        wh = t.split("x", 1) if "x" in t else [t, t]
        out = tuple(int(v) for v in wh)
    except ValueError:
        raise InputError("尺寸要 WxH 或一个边长，例如 1920x1080 / 1024（收到 %r）" % text)
    if len(out) != 2 or min(out) < 16:
        raise InputError("尺寸要两个不小于 16 的数，例如 1920x1080（收到 %r）" % text)
    return out


def closeup(view):
    return FALLBACK["closeups"].get(view)


def rotation_for(view):
    """机位朝向（绕 Y 转 `turn`，`top` 俯视）。"""
    if view == "top":
        return np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)
    if view in FALLBACK["views"]:
        turn = FALLBACK["views"][view]
    elif closeup(view):
        turn = closeup(view)["turn"]
    else:
        raise SystemExit("未知视角 %s（可选 %s）" % (view, ",".join(VIEWS)))
    a = math.radians(turn)
    return np.array([[math.cos(a), 0.0, math.sin(a)],
                     [0.0, 1.0, 0.0],
                     [-math.sin(a), 0.0, math.cos(a)]])


class Camera(object):
    """固定机位（fallback）：目标水平居中/按左右视图居中/近景取高度带中点。"""

    source = "fallback"

    def __init__(self, view, W=None, H=None, target=None, unit=None):
        self.view = view
        self.R = rotation_for(view)
        self.W = int(W or FALLBACK["size"])
        self.H = int(H or FALLBACK["size"])
        self.f = FALLBACK["scale"] * min(self.W, self.H) / float(FALLBACK["size"])
        self.unit = float(unit or FALLBACK["unit"])
        self.mirror = view != "top"
        self.target = np.asarray(target or [0.0, 0.85, 0.0], dtype=np.float64).reshape(3)

    def project(self, verts, ss=1.0):
        p = (np.asarray(verts, dtype=np.float64) - self.target) @ self.R.T
        depth = self.unit - p[:, 2]
        s = -1.0 if self.mirror else 1.0
        sx = s * self.f * p[:, 0] / self.unit * ss + self.W * ss / 2.0
        sy = -self.f * p[:, 1] / self.unit * ss + self.H * ss / 2.0
        return sx, sy, depth

    def describe(self):
        if self.view == "top":
            turn = "top"
        elif self.view in FALLBACK["views"]:
            turn = FALLBACK["views"][self.view]
        else:
            turn = closeup(self.view)["turn"]
        d = {"source": self.source, "view": self.view, "type": "orthographic",
             "target": [float(v) for v in self.target], "focalPx": self.f,
             "cameraDistance": self.unit, "size": [self.W, self.H], "turnDeg": turn}
        if closeup(self.view):
            d["closeup"] = self.view
        return d


def _matrix(values):
    if not isinstance(values, (list, tuple)) or len(values) != 16:
        return None
    try:
        m = np.asarray(values, dtype=np.float64).reshape(4, 4)
    except (TypeError, ValueError):
        return None
    return m if np.all(np.isfinite(m)) else None


def pixel_rect(doc, canvas_w, canvas_h):
    """Unity `pixelRect`（左下角原点）-> 左上角原点的 (x, y, w, h) 或 (None, 原因)。"""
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
            return (x, canvas_h - (y + h), w, h), None
    render = doc.get("render") or {}
    sw, sh = render.get("screenWidth"), render.get("screenHeight")
    vr = cam.get("viewportRect")
    if isinstance(vr, (list, tuple)) and len(vr) == 4 and sw and sh:
        vx, vy, vw, vh = [float(t) for t in vr]
        return (vx * sw, (1.0 - vy - vh) * sh, vw * sw, vh * sh), None
    return None, ("真值 JSON 没有可用的 pixelRect（camera.pixelRect / pixelRect / "
                  "viewportRect×render.screenWidth/Height 都没有）")


class TruthCamera(object):
    """真值相机：`clip = P·V·[x,y,z,1]`，`ndc = clip.xy/clip.w`，屏幕坐标按 pixelRect 落位。"""

    source = "truth"

    def __init__(self, V, P, rect, canvas, view="front"):
        self.V, self.P = V, P
        self.px, self.py, self.pw, self.ph = [float(t) for t in rect]
        self.W, self.H = int(canvas[0]), int(canvas[1])
        self.view = view

    def clip(self, verts):
        v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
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
        return {"source": self.source, "view": self.view, "type": "truth (worldToCamera·projection)",
                "pixelRect": [self.px, self.py, self.pw, self.ph], "canvas": [self.W, self.H],
                "worldToCameraMatrix": self.V.reshape(-1).tolist(),
                "projectionMatrix": self.P.reshape(-1).tolist()}


def truth_camera(doc, canvas, view="front"):
    cam = doc.get("camera")
    if not isinstance(cam, dict):
        return None, "真值 JSON 没有 `camera` 段"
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


def aim(site, parts, view=None):
    """相机目标：近景按高度带内的样本中点；`fitTop` 部位按包围盒中心；其余按高度表。"""
    cu = closeup(view) if view else None
    if cu and parts:
        allv = np.concatenate([p.verts for p in parts])
        band = np.abs(allv[:, 1] - cu["height"]) <= cu["band"]
        sel = allv[band] if band.sum() >= 20 else allv
        t = np.median(sel, axis=0)
        return [float(t[0]), float(cu["height"]), float(t[2])], cu["unit"]
    h = FALLBACK["height"][site["part"]]
    if site["id"] in FALLBACK["fitCenter"]:
        h = FALLBACK["fitCenter"][site["id"]]
    if site["id"] == "cloth" and parts:
        allv = np.concatenate([p.verts for p in parts])
        lo, hi = float(allv[:, 1].min()), float(allv[:, 1].max())
        # 袜子/裤袜只占下半身：按自身包围盒中心取景，避免全身机位把脚切掉
        if lo < 0.15 and hi < 1.1:
            h = (lo + hi) / 2.0
    if site["id"] in FALLBACK["fitTop"] and parts:
        allv = np.concatenate([p.verts for p in parts])
        h = float(allv[:, 1].max() + allv[:, 1].min()) / 2.0
    unit = FALLBACK.get("unitById", {}).get(site["id"])
    return [0.0, max(0.05, h), 0.0], unit


def lateral(site, view, parts=None):
    """侧视把该侧半身放到画面中间（限定 ±0.4 m）。"""
    if view not in FALLBACK["lateralCenter"] or not parts:
        return 0.0
    R = rotation_for(view)
    xs = np.concatenate([((p.verts) @ R.T)[:, 0] for p in parts])
    c = float(np.median(xs))
    return max(-0.4, min(0.4, c)) if abs(c) > 0.05 else 0.0


# --------------------------------------------------------------------------- 光栅
def _fill(X, Y, Z, idb, zb, pi, tid=None, tribuf=None):
    """扫描线填充，逐像素取最近一层；深度按 `1/Z` 屏幕线性再取倒数（透视正确插值）。

    `tid`/`tribuf` 记录胜出的三角形下标：同一件的不同材质槽在屏幕上重叠时（头/脸的多材质件），
    只按件号认领像素会把落选的槽也画上去，颜色按槽序互相覆盖成噪点。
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
        if tribuf is not None and tid is not None:
            tribuf[y0:y1 + 1, x0:x1 + 1][better] = tid[i]


def raster(parts, cam, cull_back=True, id0=0):
    """`cull_back=True` 只留正面（按屏幕缠绕方向），`False` 双面；画布取 `cam.W × cam.H`。"""
    W, H = cam.W, cam.H
    idb = np.full((H, W), -1, np.int32)
    zb = np.full((H, W), np.inf, np.float64)
    tribuf = np.full((H, W), -1, np.int32)
    for pi, part in enumerate(parts):
        sx, sy, sz = cam.project(part.verts)
        tri = part.tris
        X, Y, Z = sx[tri], sy[tri], sz[tri]
        A = (X[:, 1] - X[:, 0]) * (Y[:, 2] - Y[:, 0]) - (Y[:, 1] - Y[:, 0]) * (X[:, 2] - X[:, 0])
        if cull_back:
            # fallback 机位把屏幕 x 翻正到游戏朝向，缠绕方向随之取反
            sel = (A > 0) if getattr(cam, "mirror", False) else (A < 0)
        else:
            sel = np.ones(len(A), bool)
        _fill(X[sel], Y[sel], Z[sel], idb, zb, pi + id0, np.nonzero(sel)[0], tribuf)
    return {"idbuf": idb, "tribuf": tribuf, "zbuf": zb, "size": (W, H)}


def covered(X, Y, idb, pi, W, H, tribuf=None, tri0=0):
    """三角形覆盖、且 `idbuf` / `tribuf` 归该件的该三角形：返回 (flatIdx, triLocalIdx, 重心)。"""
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
        fx, fy = x0 + px, y0 + py
        sel = idb[fy, fx] == pi
        if tribuf is not None:
            sel &= tribuf[fy, fx] == (tri0 + i)
        if not sel.any():
            continue
        fi.append(fy[sel] * W + fx[sel])
        ti.append(np.full(int(sel.sum()), i, np.int64))
        wts.append(np.stack([w0[inside][sel], w1[inside][sel], w2[inside][sel]], 1))
    if not fi:
        return None, None, None
    return np.concatenate(fi), np.concatenate(ti), np.vstack(wts)


def _sample(img, uv):
    """UV 双线性采样：u 向右、v 向上（Unity 口径），贴图第 0 行是顶部，故 y 用 `1-v`。"""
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


def _to_linear(rgb):
    """sRGB 0-255 -> 线性 0-1。颜色槽是线性值，游戏在线性空间相乘。"""
    x = np.clip(np.asarray(rgb, dtype=np.float64) / 255.0, 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def _to_srgb(lin):
    x = np.clip(lin, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92,
                    1.055 * np.power(x, 1.0 / 2.4) - 0.055) * 255.0


def color_slot_tint(colors, mask_g=None):
    """游戏主色 shader 的乘性因子：`lerp(_Main_color_01, _Main_color_02, mask.g)`。

    贴图只是底图，最终色 = 贴图 × 颜色槽（见 docs/parts/27-挂点-饰品与配饰.md §8）。mod 建包时不把颜色
    槽置白，游戏就会二次上色 —— 预览器必须照乘，否则"预览好看、进游戏发暗/染色"。没有
    `_Main_color_01` 的材质（原版 `lif_main_skin_head` / `lif_main_eye` / `lif_main_eyebrow`
    等）不走这条链，返回 `None`。
    """
    if not colors:
        return None
    c1 = colors.get("_Main_color_01")
    if not c1:
        return None
    c1 = np.clip(np.asarray(c1[:3], dtype=np.float64), 0.0, 1.0)
    c2 = colors.get("_Main_color_02")
    c2 = np.clip(np.asarray(c2[:3], dtype=np.float64), 0.0, 1.0) if c2 else c1
    if mask_g is None:
        return c1
    return c1 + (c2 - c1) * np.asarray(mask_g, dtype=np.float64)[:, None]


def apply_color_slots(rgb, colors, mask_g=None):
    """把贴图色压成游戏里的颜色（sRGB 0-255 进、出；材质没有颜色槽时原样返回）。"""
    tint = color_slot_tint(colors, mask_g)
    if tint is None:
        return rgb
    return _to_srgb(_to_linear(rgb) * tint)


def mask_green(snap, path, uv):
    """`_Main_color_mask` 的绿通道 0-1：绿=颜色 02 的权重，黑/红喂 0 走颜色 01。"""
    img = snap.texture(path) if path else None
    if img is None:
        return None
    return np.clip(_sample(img, uv)[:, 1] / 255.0, 0.0, 1.0)


def skin_fill_ratio(part, white=240, blank=0.25):
    """主色图是不是白板（非白像素占比 < blank）：是则按 UV 采不出内容，返回占比；否则 None。"""
    tex = getattr(part, "texImg", None)
    if tex is None:
        return None
    a = np.asarray(tex.convert("RGB"))
    frac = float((a.min(2) < white).mean())
    return frac if frac < blank else None


def uv_degenerate(part, zero=1e-16, frac=0.95):
    """UV 是否退化（三角形在 UV 里塌成点）。

    只认「整体塌陷」：`zero` 面积以下算零面积三角形，零面积占比超过 `frac` 才算退化。
    头/脸的高模三角面大小差几个数量级（发际线到眼周），按均值比例判会把正常网格误判。
    """
    if part.uv is None or len(part.uv) == 0 or part.tris is None or len(part.tris) == 0:
        return True
    uv = part.uv[part.tris]
    area = np.abs((uv[:, 1, 0] - uv[:, 0, 0]) * (uv[:, 2, 1] - uv[:, 0, 1])
                  - (uv[:, 1, 1] - uv[:, 0, 1]) * (uv[:, 2, 0] - uv[:, 0, 0])) / 2.0
    total = float(area.sum())
    return total < 1e-9 or float((area < zero).mean()) > frac


def main_tint(parts, snap, cam, rb):
    """把主色图近白板的件平涂成主色图**非白区**平均色（形状准、颜色是主色图代表色）。"""
    W, H = rb["size"]
    img = np.full((H, W, 3), BG, np.uint8)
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
            ok = a.min(2) < 240
            col = a[ok].mean(0) if ok.any() else a.reshape(-1, 3).mean(0)
            flat[np.nonzero(m.reshape(-1))[0]] = np.clip(col, 0, 255).astype(np.uint8)
            rep["reference"] = {"property": prop, "file": os.path.basename(tex_path),
                                "meanRGB": [round(float(c), 1) for c in col]}
        elif m.any():
            flat[np.nonzero(m.reshape(-1))[0]] = SKIN if part.role == "body" else part.tint
            rep["reference"] = None
        report.append(rep)
    return img, report


def color_texture(parts, snap, cam, rb, sample_n, tint=False):
    """逐像素按 UV 采样上色。样本件缺 UV 或缺贴图 -> `Unruleable`（不用占位色顶替）。

    `tint=True` 再乘游戏颜色槽（`game` 模式）；`texture` 模式保持贴图原样。
    """
    W, H = rb["size"]
    img = np.full((H, W, 3), BG, np.uint8)
    report = []
    for pi, part in enumerate(parts):
        m = rb["idbuf"] == pi
        rep = {"part": part.name, "visible": bool(m.any()), "pixels": int(m.sum()),
               "textures": [], "uvSource": "texture"}
        report.append(rep)
        if not m.any():
            continue
        ys, xs = np.nonzero(m)
        flat_xy = ys * W + xs
        if part.role == "body":
            img.reshape(-1, 3)[flat_xy] = SKIN
            continue
        col = np.zeros((len(flat_xy), 3))
        got = np.zeros(len(flat_xy), bool)
        if part.uv is None or len(part.uv) == 0:
            if pi < sample_n:
                raise Unruleable("件 %s 没有 uv0（快照里缺贴图坐标），贴图模式不出占位色图"
                                 % part.name)
            img.reshape(-1, 3)[flat_xy] = SKIN
            continue
        if uv_degenerate(part):
            if pi < sample_n:
                raise Unruleable("件 %s 的 uv0 全部退化（三角形在 UV 里塌成点），采不出贴图"
                                 % part.name)
        sx, sy, _sz = cam.project(part.verts)
        X, Y = sx[part.tris], sy[part.tris]
        for slot in range(max(1, len(part.slots))):
            props = part.slots[slot][1] if slot < len(part.slots) else {}
            prop, tex_path = pick_texture(props)
            if not tex_path:
                continue
            tex = snap.texture(tex_path)
            if tex is None:
                if pi < sample_n:
                    raise Unruleable("件 %s 的贴图读不出来：%s"
                                     % (part.name, os.path.basename(tex_path)))
                continue
            a, b = part.tri_range(slot)
            if b <= a:
                continue
            fi, ti, wt = covered(X[a:b], Y[a:b], rb["idbuf"], pi, W, H, rb["tribuf"], a)
            if fi is None:
                continue
            uv = part.uv[part.tris[ti + a]]
            uu = np.clip(wt[:, 0:1] * uv[:, 0] + wt[:, 1:2] * uv[:, 1] + wt[:, 2:3] * uv[:, 2],
                         0, 1)
            rgb = _sample(tex, uu)[:, :3]
            if tint:
                mname = part.slots[slot][0]
                rgb = apply_color_slots(rgb, snap.material_color.get(mname), mask_green(
                    snap, props.get("_Main_color_mask"), uu))
            at = np.clip(np.searchsorted(flat_xy, fi), 0, len(flat_xy) - 1)
            keep = flat_xy[at] == fi
            at = at[keep]
            img.reshape(-1, 3)[fi[keep]] = np.clip(rgb[keep], 0, 255).astype(np.uint8)
            col[at] = rgb[keep]
            got[at] = True
            rep["textures"].append({"slot": slot, "property": prop,
                                    "file": os.path.basename(tex_path),
                                    "pixels": int(keep.sum())})
        if not got.all():
            if pi < sample_n and not rep["textures"]:
                raise Unruleable("件 %s 的材质槽里没有可读的主色贴图（%s）"
                                 % (part.name, ",".join(sorted((part.slots[0][1] if part.slots
                                                                else {}) or {"-": 1}))))
            miss = flat_xy[~got]
            img.reshape(-1, 3)[miss] = SKIN if part.role == "body" else part.tint
            rep["untinted"] = int(len(miss))
    return img, report


def color_flat(parts, rb, colors):
    W, H = rb["size"]
    img = np.full((H, W, 3), BG, np.uint8)
    for pi in range(len(parts)):
        img[rb["idbuf"] == pi] = colors[pi % len(colors)]
    return img


def wireframe(parts, cam):
    W, H = cam.W, cam.H
    img = Image.new("RGB", (W, H), BG)
    dr = ImageDraw.Draw(img)
    for part in parts:
        sx, sy, _sz = cam.project(part.verts)
        col = (30, 90, 200) if part.role == "sample" else (170, 170, 170)
        for t in part.tris:
            dr.line([(sx[t[0]], sy[t[0]]), (sx[t[1]], sy[t[1]]), (sx[t[2]], sy[t[2]]),
                     (sx[t[0]], sy[t[0]])], fill=col)
    return np.asarray(img)


def surface_sd(sample, refs):
    """样本件每个顶点到参照面（素体）的**真实 3D** 带符号距离（米，负 = 陷进体内）。

    与旧预览器的 `pen verts` 同一口径（`hcmesh.SurfaceQuery.signed_parity`），
    所以快照输入与 fit 输入的 heat 读数是同一个意思。
    """
    import hcmesh as hm
    V, T, off = [], [], 0
    for p in refs:
        if p.verts is None or len(p.verts) == 0 or p.tris is None or len(p.tris) == 0:
            continue
        V.append(np.asarray(p.verts, np.float64))
        T.append(np.asarray(p.tris, np.int64) + off)
        off += len(p.verts)
    if not V:
        raise Unruleable("heat: 没有参照面（缺 body.json 参照快照），量不到到身体的距离")
    sq = hm.SurfaceQuery(np.concatenate(V), np.concatenate(T))
    out = {}
    for i, p in enumerate(sample):
        sd, _cp, _nrm, _ti = sq.signed_parity(np.asarray(p.verts, np.float64))
        out[i] = np.asarray(sd, np.float64)
    return out


def surface_sd_cached(sample, refs, key):
    """同一件到参照面的距离与机位无关：按 (快照, 部位) 只算一次（`SurfaceQuery` 是主要耗时）。"""
    if key not in _SD:
        _SD[key] = surface_sd(sample, refs)
    return _SD[key]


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


def heat_surface(parts, camera, rb, sd_vertex, body_color=None):
    """参照件按皮肤色画底 + 样本件按**真实 3D 有符号距离**上色（逐顶点距离重心插值）。

    `sd_vertex[pi]` 是该件每个顶点到参照面（素体）的带符号距离（米，负 = 陷进体内）。
    参照件与样本件走同一个 z 缓冲：每个像素只归一个件，遮挡关系与 texture/flat 一致；
    距离统计只取样本件像素，所以 `signedDistanceM` 与 `pen` 读数不受画底影响。
    """
    W, H = rb["size"]
    img = np.full((H, W, 3), BG, np.uint8)
    buf = np.full((H, W), np.nan)
    skin = np.asarray(body_color or SKIN, np.uint8)
    for pi, part in enumerate(parts):
        sx, sy, _z = camera.project(part.verts)
        X, Y = sx[part.tris], sy[part.tris]
        fi, ti, wt = covered(X, Y, rb["idbuf"], pi, W, H, rb["tribuf"], 0)
        if fi is None:
            continue
        if part.role != "sample":
            img.reshape(-1, 3)[fi] = skin
            continue
        sd = sd_vertex.get(pi)
        if sd is None:
            continue
        val = (wt * np.asarray(sd, np.float64)[part.tris[ti]]).sum(1)
        flat = buf.reshape(-1)
        flat[fi] = val
        img.reshape(-1, 3)[fi] = heat_lut(np.clip(val / HEAT_SCALE, -1.0, 1.0))
    sd = buf[np.isfinite(buf)]
    if sd.size == 0:
        raise Unruleable("heat: 没有可上色的样本件像素")
    return img, sd


# --------------------------------------------------------------------------- 参照件
_REFS = {}
_SD = {}


def body_refs(snap, site, base, refs_dir=None):
    """texture / flat / heat 的参照件：素体用同一份快照里的素体网格，其余用参照目录下的 `body.json`。

    同一份 `body.json` 只解析一次（素体快照 6 MB，逐视角重解太慢）。
    """
    t = SITE["body"]
    if site["id"] == "body":
        return snap.parts(prefab=site.get("prefab"), meshes=site.get("meshes"), role="body")
    for d in [os.path.dirname(snap.path), refs_dir, REFERENCE_DIR]:
        if not d:
            continue
        path = os.path.join(d, "body.json")
        if os.path.isfile(path):
            key = (path, id(base))
            if key not in _REFS:
                _REFS[key] = Snapshot(path).parts(prefab=t.get("prefab"), meshes=t["meshes"],
                                                  role="body", base=base)
            return list(_REFS[key])
    return []


# --------------------------------------------------------------------------- 出图
def bbox(mask):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def save(arr, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    Image.fromarray(arr).save(path)
    return path


def compose(sample, refs, camera, mode, out_png=None, store=None,
            flat_color=None, flat_body_color=None, sd_vertex=None, cull=None):
    """内核：样本件 + 参照件 + 一个机位 + 一种模式 -> PNG 与读数。出不了图抛 `Unruleable`。

    `heat` 必须给 `sd_vertex`（`{件序号: 每顶点到参照面的带符号距离(米)}`，由 `surface_sd`
    用真实 3D 表面查询算出）；参照件在 texture / flat / heat 里都同图画出（素体在 texture
    里平涂皮肤色，flat/heat 按各自色）。

    `game` 与 `texture` 出同样的贴图，但合成口径换成游戏：样本件**按材质 `_Cull`** 单面/双面
    （`cull` 给材质 `_Cull`，`None` 视作 2 = 背面剔除）、与参照件共用一个 z-buffer、
    没有 BodyMask。
    """
    if mode not in ("texture", "flat", "heat", "nofill", "game"):
        raise SystemExit("未知模式 %s" % mode)
    W, H = camera.W, camera.H
    for p in sample + refs:
        prop, path = pick_texture(p.slots[0][1]) if p.slots else (None, None)
        if path and store is not None:
            p.texPath, p.texImg = path, store.texture(path)
    allp = sample + refs
    n_sample = len(sample)
    if mode == "game":
        # 游戏口径：单次光栅，衣物按材质 _Cull（0 = 双面，其余 = 背面剔除），
        # 素体与衣物按真实深度互相遮挡。
        cull_back = True if cull is None else float(cull) > 0.5
        rb = raster(allp, camera, cull_back=cull_back)
    else:
        rb = raster(sample, camera, cull_back=False)
        if refs:
            # BodyMask：衣物盖住的像素不画素体，避免皮肤从薄带/接缝里穿出来
            rr = raster(refs, camera, cull_back=True, id0=n_sample)
            cover = rb["idbuf"] >= 0
            rb = {"idbuf": np.where(cover, rb["idbuf"], rr["idbuf"]),
                  "tribuf": np.where(cover, rb["tribuf"], rr["tribuf"]),
                  "zbuf": np.where(cover, rb["zbuf"], rr["zbuf"]),
                  "size": (W, H)}
    ids = rb["idbuf"]
    smask = np.isin(ids, np.arange(n_sample))
    counts = np.bincount(ids[ids >= 0], minlength=len(allp))
    info = {"mode": mode, "size": [W, H],
            "camera": camera.describe(), "cameraSource": camera.source,
            "meshes": [p.name for p in sample],
            "bodyRefs": [{"part": p.name, "pixels": int(counts[i]), "visible": bool(counts[i])}
                         for i, p in enumerate(allp) if p.role != "sample"],
            "frames": [p.frame for p in sample if p.frame]}
    info["hidden"] = [h for h in getattr(store, "hidden", []) if h.get("role") == "sample"]
    if mode in ("texture", "game"):
        img, rep = color_texture(allp, store, camera, rb, n_sample, tint=(mode == "game"))
        info["colorSource"] = "texture+colorSlot" if mode == "game" else "texture"
        info["textures"] = [r for r in rep if r["part"] in {p.name for p in sample}]
        plain = [(uv_degenerate(p) if r.get("uvSource") == "texture" else True)
                 or skin_fill_ratio(p) is not None for p, r in zip(allp, rep)]
        if any(plain[:n_sample]):
            img2, rep2 = main_tint(allp, store, camera, rb)
            keep = np.isin(ids, [i for i in range(len(allp)) if plain[i]])
            img[keep] = img2[keep]
            info["referenceFill"] = [r for r in rep2 if r["part"] in {p.name for p in sample}]
    elif mode == "flat":
        colors = [list(flat_color or SAMPLE), list(flat_body_color or BODY)]
        img = color_flat(allp, rb, colors)
        info["flatColors"] = {"sample": colors[0], "body": colors[1] if refs else None}
    elif mode == "nofill":
        img = wireframe(sample, camera)
        info["wireframeTriangles"] = int(sum(len(p.tris) for p in sample))
    else:
        if not sd_vertex:
            raise Unruleable("heat: 算不出到参照面的带符号距离（样本件顶点或参照件缺失）")
        img, sd = heat_surface(allp, camera, rb,
                               {i: sd_vertex[i] for i in range(n_sample) if i in sd_vertex},
                               flat_body_color)
        info["signedDistanceM"] = {
            "min": float(sd.min()), "p05": float(np.percentile(sd, 5)),
            "median": float(np.median(sd)), "p95": float(np.percentile(sd, 95)),
            "max": float(sd.max()), "insidePixels": int((sd < 0).sum()),
            "samplePixels": int(len(sd)), "fullScaleM": HEAT_SCALE, "basis": "surface"}
    if out_png:
        save(img, out_png)
        info["png"] = os.path.abspath(out_png)
    info["bbox"] = bbox(smask)
    info["pixels"] = int(smask.sum())
    info["_mask"] = smask
    return info


def render_view(snap, site, view, mode, out_png=None, size=None,
                flat_color=None, flat_body_color=None, base=None, refs_dir=None, camera=None,
                camera_source=None):
    """快照 + 部位 + 机位 -> `compose`。真值机位可直接传 `camera`（矩形画布）。"""
    if view not in VIEWS:
        raise SystemExit("未知视角 %s（可选 %s）" % (view, ",".join(VIEWS)))
    W, H = parse_size(size) or (FALLBACK["size"], FALLBACK["size"])
    prefab = site.get("prefab")
    src_prefab = (snap.data.get("source") or {}).get("prefab")
    if src_prefab:
        # 部位默认 prefab 只对原版成立；mod 包的根名不同，按快照自己的根过滤
        if not prefab or not any((n.get("path") or "").startswith(prefab + "/")
                                 or (n.get("path") or "") == prefab
                                 for n in snap.data.get("nodes") or []):
            prefab = src_prefab
    sample = snap.parts(prefab=prefab, meshes=site.get("meshes"), role="sample",
                        tint=SAMPLE, base=base)
    if not sample:
        sample = snap.parts(prefab=prefab, meshes=None, role="sample", tint=SAMPLE, base=base)
    if not sample:
        raise Unruleable("%s 在快照里没有可渲染件（缺 triangles 或顶点）" % site["id"])
    refs = [] if mode == "nofill" else body_refs(snap, site, base, refs_dir)
    if camera is None:
        target, unit = aim(site, sample, view)
        if unit is None:
            target[0] = lateral(site, view, sample)
        camera = Camera(view, W, H, target, unit)
        note = None
    else:
        camera.W, camera.H = W, H
        note = camera_source
    sd_vertex = surface_sd_cached(sample, refs, (snap.path, site["id"])) if mode == "heat" else None
    info = compose(sample, refs, camera, mode, out_png, snap, flat_color,
                   flat_body_color, sd_vertex)
    info["view"] = view
    info["cameraFile"] = note
    return info


def stamp(info, site, view, snap_path=None):
    """图面标注：快照路径、机位来源、部位、像素包围盒。"""
    snap = snap_path or ""
    try:
        snap = os.path.relpath(snap, ROOT)
    except ValueError:
        pass
    bb = info.get("bbox") or [0, 0, 0, 0]
    return "%s | cam=%s | %s %s | bbox=%d,%d-%d,%d" % (
        snap, info.get("cameraSource") or info["camera"]["source"], site["id"], view,
        bb[0], bb[1], bb[2], bb[3])


def sidecar(info, snap_path, site, extra=None):
    """每张 PNG 的同名 sidecar 字段（与 `preview.json` 的 runs 行同源）。"""
    d = {"snapshot": os.path.abspath(snap_path), "png": info.get("png"),
         "site": site["id"], "part": site["part"], "view": info["view"], "mode": info["mode"],
         "meshes": info["meshes"],
         "bodyRefs": info["bodyRefs"], "bbox": info["bbox"], "pixels": info["pixels"],
         "size": info["size"], "cameraSource": info.get("cameraSource")
         or info["camera"]["source"], "cameraFile": info.get("cameraFile"),
         "camera": info["camera"]}
    for key in ("textures", "flatColors", "signedDistanceM", "wireframeTriangles", "uvSource",
                "referenceFill", "frames"):
        if key in info:
            d[key] = info[key]
    if extra:
        d.update(extra)
    return {k: v for k, v in d.items() if k != "_mask"}


def run_record(info, site, status="OK", reason=None):
    """`preview.json` 的 runs 行。"""
    return {"status": status, "reason": reason, "png": info.get("png") if info else None,
            "site": site["id"], "view": (info or {}).get("view"),
            "mode": (info or {}).get("mode"),
            "bbox": (info or {}).get("bbox"),
            "pixels": (info or {}).get("pixels"), "size": (info or {}).get("size"),
            "cameraSource": (info or {}).get("cameraSource")
            or ((info or {}).get("camera") or {}).get("source"),
            "signedDistanceM": (info or {}).get("signedDistanceM"),
            "hidden": (info or {}).get("hidden"),
            "snapshot": (info or {}).get("snapshot")}


def write_json(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
    return path
