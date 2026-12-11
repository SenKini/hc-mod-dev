# -*- coding: utf-8 -*-
"""旧路径层：`--fit <json|npz>` + `--body <npz>` 走同一颗光栅（`preview_render.compose`）。

几何来自 `tools/hcmesh.py`（fit npz / fit json / source export + 对齐），带符号距离用
`hcmesh.SurfaceQuery.signed_parity` 的**真实 3D 距离**（负 = 陷进体内），所以 heat 图与
`pen verts / max / median` 读数与旧预览器同一口径。

fit 输入里没有 uv0 时，`texture` 模式如实抛 `Unruleable`（不造 UV、不出占位色图）。
"""
import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import hcmesh as hm                                            # noqa: E402
from preview_snapshot import BODY, InputError, Part, SAMPLE     # noqa: E402
from preview_snapshot import site_of_bundle, site_from_text    # noqa: E402
import preview_render as pr                                    # noqa: E402

# (yaw, pitch[, center 高度, 距离])：沿用旧 previewer 的机位；waist/neck 是近景。
FIT_VIEWS = {
    # 左右以**角色**为准：+x 是角色右手（仓库口径，见 docs/parts/22 §1），机位在 −x 才叫 `left`
    "front": (0, 6, None, None), "back": (180, 6, None, None),
    "side": (270, 6, None, None), "side2": (90, 6, None, None),
    "left": (270, 6, None, None), "right": (90, 6, None, None),
    "three": (35, 12, None, None), "threeb": (145, 12, None, None),
    "top": (0, 70, None, None), "bottom": (0, -70, None, None), "low": (0, -35, None, None),
    # 正对鞋底（-89° 避开俯仰 90° 时上方向退化）：中心压到鞋底带 5 cm，距离 0.62 m
    "sole": (0, -89, 0.05, 0.62),
    "waist": (0, -12, 0.95, 1.1), "waistb": (180, -12, 0.95, 1.1),
    "waistl": (270, -12, 0.95, 1.1), "neck": (0, -6, 1.34, 0.8), "neckb": (180, -6, 1.34, 0.8),
    "hem": (0, -20, 0.78, 1.1),
    # 足部近景（脚 + 鞋的相对位置）：中心取脚踝带 8 cm，距离 0.8 m，3/4 侧视看得到鞋底倾角
    "feet": (65, 6, 0.08, 0.8), "feetl": (270, 6, 0.08, 0.8), "feetb": (245, 6, 0.08, 0.8),
}
FIT_DEFAULT = {"center": (0.0, 1.02, 0.0), "dist": 2.6, "fov": 30.0, "size": 1024}
PALETTE = ((217, 64, 77), (64, 115, 217), (77, 191, 102), (230, 191, 51), (166, 89, 204),
           (51, 191, 204), (242, 140, 64))


class Store(object):
    """按绝对路径开贴图（fit 输入的 atlas）。"""

    def __init__(self):
        self._cache = {}

    def texture(self, path):
        if path not in self._cache:
            try:
                self._cache[path] = Image.open(path).convert("RGBA")
            except (OSError, ValueError):
                self._cache[path] = None
        return self._cache[path]


class OrbitCamera(object):
    """`hcmesh.orbit_view` 的适配器：接口与 `preview_render.Camera` 一致。"""

    source = "orbit"
    # 屏幕 x 已翻正（见 `project`），缠绕方向随之取反：`preview_render.raster` 按这个标志选剔除符号
    mirror = True

    def __init__(self, view, center=None, dist=None, fov=None, W=None, H=None):
        if view not in FIT_VIEWS:
            raise SystemExit("未知视角 %s（可选 %s）" % (view, ",".join(sorted(FIT_VIEWS))))
        yaw, pitch, h, d = FIT_VIEWS[view]
        self.view = view
        self.yaw, self.pitch = float(yaw), float(pitch)
        c = np.asarray(center if center is not None else FIT_DEFAULT["center"], np.float64)
        self.center = c.copy()
        if h is not None:
            self.center = np.array([float(c[0]), h, float(c[2])])
        self.dist = float(d or dist or FIT_DEFAULT["dist"])
        self.fov = float(fov or FIT_DEFAULT["fov"])
        self.W, self.H = int(W or FIT_DEFAULT["size"]), int(H or FIT_DEFAULT["size"])
        self.R, self.eye = hm.orbit_view(self.yaw, self.pitch, self.center, self.dist)

    def project(self, verts, ss=1.0):
        """投影并**翻屏幕 x**：`hcmesh.look_at` 是右手系（右 = forward × up），Unity 是左手系
        （右 = up × forward），不翻的话出图相对实机左右镜像——鞋侧裂口会落到相反的一侧。
        `preview_render.Camera` 走的是同一口径（`sx = W/2 − f·x/z`）。
        """
        xs, ys, zs, _vis = hm.project(np.asarray(verts, np.float64).reshape(-1, 3), self.R,
                                      self.eye, self.fov, self.W, self.H)
        return (self.W - xs) * ss, ys * ss, zs

    def describe(self):
        return {"source": self.source, "view": self.view_name(), "type": "orbit (yaw,pitch,dist,fov)",
                "yawDeg": self.yaw, "pitchDeg": self.pitch, "center": [float(v) for v in self.center],
                "distance": self.dist, "fovDeg": self.fov, "size": [self.W, self.H]}

    def view_name(self):
        return getattr(self, "view", None) or "orbit"


def _align_of(a):
    if getattr(a, "align", None):
        al = json.load(open(a.align, encoding="utf-8"))
        return (float(al["s"]), float(al["tx"]), float(al["ty"]), float(al["tz"]))
    return (float(a.s), float(a.tx), float(a.ty), float(a.tz))


def load_fit(path, a):
    """fit npz / fit json（角色空间）/ source export json（Blender 空间 + 对齐）-> 几何与 uv。"""
    if not os.path.isfile(path):
        raise InputError("fit 文件不存在：%s" % path)
    uv = None
    weights = None
    cull = None
    if path.lower().endswith(".npz"):
        d = np.load(path, allow_pickle=True)
        V = np.asarray(d["positions"], dtype=np.float64)
        T = np.asarray(d["triangles"], dtype=np.int64).reshape(-1, 3)
        tri_mat = (np.asarray(d["tri_mat"], dtype=np.int64) if "tri_mat" in d
                   else np.zeros(len(T), np.int64))
        mats = [str(m) for m in d["mats"]] if "mats" in d else ["mat%d" % i
                                                                for i in sorted(set(tri_mat))]
        if "uv0" in d:
            uv = np.asarray(d["uv0"], dtype=np.float64).reshape(-1, 2)
    elif path.lower().endswith(".json"):
        d = json.load(open(path, encoding="utf-8"))
        if not d.get("positions"):
            raise InputError("%s 不是 fit json（没有 positions）；source export 请配合 --align"
                             % path)
        V = np.asarray(d["positions"], dtype=np.float64)
        T = np.asarray(d["triangles"], dtype=np.int64).reshape(-1, 3)
        tri_mat = np.asarray(d.get("tri_mat") or np.zeros(len(T)), dtype=np.int64)
        mats = [str(m) for m in (d.get("mats") or ["mat0"])]
        if d.get("uv0"):
            uv = np.asarray(d["uv0"], dtype=np.float64).reshape(-1, 2)
        weights = d.get("weights4")
        if (d.get("material") or {}).get("cull") is not None:
            cull = float(d["material"]["cull"])
    else:
        g = hm.load_src(path)
        V = g["V"]
        s, tx, ty, tz = _align_of(a)
        V = np.stack([V[:, 0], V[:, 2], -V[:, 1]], axis=1) * s + np.array([tx, ty, tz])
        T = np.asarray(g["T"], dtype=np.int64).reshape(-1, 3)
        tri_mat = np.asarray(g["tri_mat"], dtype=np.int64)
        mats = list(g["mats"])
        uv = np.asarray(g["uv0"], dtype=np.float64).reshape(-1, 2) if g.get("uv0") is not None \
            else None
        weights = None
    uv = None if uv is None or len(uv) != len(V) else uv
    return {"V": V, "T": T, "tri_mat": tri_mat, "mats": mats, "uv": uv, "weights4": weights,
            "cull": cull, "path": os.path.abspath(path)}


def load_body(path, pose=None, fit=None, skel=None):
    """素体 npz -> 顶点/三角形（`--pose` 时按同一骨架蒙皮，件与体同一位形）。"""
    if not os.path.isfile(path):
        raise InputError("body 文件不存在：%s" % path)
    b = hm.load_npz(path)
    out = {"rest": np.asarray(b["V"], np.float64), "V": np.asarray(b["V"], np.float64),
           "T": np.asarray(b["T"], np.int64).reshape(-1, 3), "posed": None}
    if not pose:
        return out
    try:
        import cloth_pose as cp
    except ImportError as e:
        raise InputError("--pose 需要 tools/cloth_pose.py（%s）" % e)
    skel = skel or next((p for p in (os.path.join(ROOT, "work", "geom", "body_skel.json"),
                                     os.path.join(ROOT, "work", "verify", "body_skel.json"))
                         if os.path.isfile(p)), None)
    if not skel or not os.path.isfile(skel):
        raise InputError("骨架 json 不存在（--skel 指定；默认找 work/geom、work/verify 的 "
                         "body_skel.json）")
    d = json.load(open(skel, encoding="utf-8"))
    sk = cp.Skeleton(skel, prefer_pids=d["bone_pid"])
    sk.set_anchors(d["bone_pid"])
    if pose not in cp.POSE_PRESETS:
        raise InputError("未知姿态 %r（可选 %s）" % (pose, ",".join(sorted(cp.POSE_PRESETS))))
    sk.set_pose(cp.POSE_PRESETS[pose])
    out["V"] = sk.skin_indexed(out["V"], b["W"], b["I"], d["bones"])
    out["posed"] = pose
    return out


def fit_parts(fit, body, tex=None, tint=None):
    """件 + 参照素体 -> 渲染件（按材质槽切三角形区间）。"""
    order = np.argsort(fit["tri_mat"], kind="stable")
    tris = fit["T"][order]
    tm = fit["tri_mat"][order]
    spans, slots, pos = [], [], 0
    for mid in sorted(set(tm.tolist())):
        n = int((tm == mid).sum())
        spans.append((pos, n))
        name = fit["mats"][mid] if mid < len(fit["mats"]) else "mat%d" % mid
        props = {"_Main_texture": os.path.abspath(tex)} if tex else {}
        slots.append((name, props))
        pos += n
    sample = [Part(os.path.basename(fit["path"]), fit["path"], fit["V"], tris, slots,
                   tint or SAMPLE, fit["uv"], spans, "sample")]
    refs = [Part("body", "", body["V"], body["T"], [("body", {})], BODY, None,
                [(0, len(body["T"]))], "body")]
    return sample, refs


_PEN = {}


def pen_readings(fit, body):
    """件顶点到素体表面的真实带符号距离（米，负 = 陷进体内）+ 旧 pen 读数。

    与机位无关：同一 (fit, body) 只算一次（`SurfaceQuery` 建索引是主要耗时）。
    """
    key = (fit["path"], id(body["V"]), body.get("posed"))
    if key in _PEN:
        return _PEN[key]
    sq = hm.SurfaceQuery(body["V"], body["T"])
    sd, _cp, _nrm, _ti = sq.signed_parity(fit["V"])
    sd = np.asarray(sd, np.float64)
    pen = {"verts": int((sd < -0.001).sum()), "total": int(len(sd)),
           "maxMm": float(-sd.min() * 1000.0), "medianMm": float(np.median(sd) * 1000.0)}
    _PEN[key] = (sd, pen)
    return _PEN[key]


def render_fit(fit, body, view, mode, out_png=None, size=None,
               center=None, dist=None, fov=None, tex=None, flat_color=None, tint=None):
    """旧输入 + 一个机位 + 一种模式 -> PNG 与读数（贴图模式缺 uv0 时抛 `Unruleable`）。

    `game` 不在此列：没有 uv0 / 没有主色贴图时按平涂出图（合成口径照样是实机的单 z-buffer）。
    """
    W, H = pr.parse_size(size) or (FIT_DEFAULT["size"], FIT_DEFAULT["size"])
    if mode == "texture" and fit["uv"] is None:
        raise pr.Unruleable("fit 输入没有 uv0（%s 里没有该字段），贴图模式不造假 UV、不出占位色图"
                            % os.path.basename(fit["path"]))
    sample, refs = fit_parts(fit, body, tex, tint)
    cam = OrbitCamera(view, center, dist, fov, W, H)
    cam.view = view
    sd = pen = None
    if mode == "heat":
        sd, pen = pen_readings(fit, body)
    info = pr.compose(sample, refs, cam, mode, out_png, Store(), flat_color,
                      None, {0: sd} if sd is not None else None, cull=fit.get("cull"))
    info["view"] = view
    info["pen"] = pen
    info["cameraFile"] = None
    return info


def guess_site(path, override=None):
    if override:
        got = site_from_text(override)
        if got is None:
            raise InputError("未知部位 %r（可选 body,head,cloth,shoes,acc,hair）" % override)
        return got
    return site_of_bundle(path) or {"id": "fit", "part": "cloth", "label": "fit 输入"}
