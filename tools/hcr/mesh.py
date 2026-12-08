# -*- coding: utf-8 -*-
"""网格解码：直接复用仓库已验证的 `tools/geom_dump.py`（通道维度按 offset 反推、多段流按 stream 分组）。

不另写一份通道反推——`geom_dump.norm_channels` / `layout` / `chan_val` 是本项目服装读数
（cloth_pose / cloth_check / 基线 s/A/t）共同依赖的实现，唯一口径。

外置顶点流（`m_StreamData.path` 指向 `.resS`）的网格，按 `offset/size` 从包内的 `.resS`
切出顶点缓冲再用同一套通道表解码；切不出来的一律抛 `MeshError`（不猜）。
"""
import os
import sys

import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import geom_dump  # noqa: E402


class MeshError(Exception):
    pass


class MeshData(object):
    __slots__ = ("name", "pid", "vcount", "positions", "normals", "uvs", "weights",
                 "boneidx", "strides", "layout", "external", "shapes")

    def __init__(self):
        self.name = None
        self.pid = 0
        self.vcount = 0
        self.positions = None
        self.normals = None
        self.uvs = []
        self.weights = None
        self.boneidx = None
        self.strides = {}
        self.layout = "declared"
        self.external = False
        self.shapes = []


def decode_shapes(tree):
    """`m_Shapes` -> [{name, frames:[{vertexCount, indices, deltas}]}]（表情通道名 + 各 frame 顶点位置增量）。

    Unity 序列化里 `m_Shapes.channels` 给通道名与它在 `m_Shapes.shapes` 里的帧区间
    （`frameIndex` / `frameCount`）；`shapes[*].firstVertex/vertexCount` 指向摊平的
    `vertices` 数组，每个顶点是「基网格顶点下标 `index` + 位置增量 `vertex`」。
    本 game 的 blendshape 只带位移（`hasNormals/hasTangents` 全 false），所以这里只取位置增量、
    不读法线切线。解不出（无 `m_Shapes`）返回 `[]`，不猜。
    """
    sh = tree.get("m_Shapes") or {}
    chans = sh.get("channels") or []
    frames = sh.get("shapes") or []
    verts = sh.get("vertices") or []
    out = []
    for c in chans:
        name = c.get("name")
        if not name:
            continue
        fi, fc = int(c.get("frameIndex") or 0), int(c.get("frameCount") or 0)
        fl = []
        for f in frames[fi:fi + fc]:
            fv, vc = int(f.get("firstVertex") or 0), int(f.get("vertexCount") or 0)
            idx, dlt = [], []
            for v in verts[fv:fv + vc]:
                p = v.get("vertex") or {}
                idx.append(int(v.get("index") or 0))
                dlt.append([round(float(p.get(k, 0.0)), 6) for k in ("x", "y", "z")])
            fl.append({"vertexCount": vc, "indices": idx, "deltas": dlt})
        out.append({"name": name, "frames": fl})
    return out


def _resS(env):
    """包内全部 `.resS` 流，按名字索引。"""
    out = {}
    for fname, bundle in env.files.items():
        for inner, obj in (bundle.files or {}).items():
            if str(inner).endswith(".resS"):
                out[str(inner)] = obj
    return out


def _external_buffer(env, tree, ress):
    sd = tree.get("m_StreamData") or {}
    path = sd.get("path") or ""
    if not path:
        return None
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    stream = ress.get(name)
    if stream is None:
        raise MeshError("外置顶点流 %s 不在本包内" % name)
    off, size = int(sd.get("offset") or 0), int(sd.get("size") or 0)
    data = stream.bytes
    if size <= 0 or off + size > len(data):
        raise MeshError("外置顶点流越界：offset %d size %d 流长 %d" % (off, size, len(data)))
    return data[off:off + size]


def mesh_index(env):
    """-> (objs, [MeshData...])，通道/布局口径全部来自 geom_dump。

    `geom_dump.mesh_index` 会跳过外置流网格，所以这里直接遍历 Mesh 对象，
    对每个网格走同一套 `norm_channels` / `layout` / `chan_val`。
    """
    objs = {o.path_id: o for o in env.objects}
    ress = _resS(env)
    out = []
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        tree = o.read_typetree()
        vd = tree["m_VertexData"]
        n = int(vd["m_VertexCount"])
        ch = vd["m_Channels"]
        data = bytes(vd["m_DataSize"])
        m = MeshData()
        m.name = tree.get("m_Name")
        m.pid = o.path_id
        m.vcount = n
        if not data:
            data = _external_buffer(env, tree, ress)
            if data is None:
                raise MeshError("%s 没有顶点数据（既无内联流也无 m_StreamData）" % m.name)
            m.external = True
        ch = geom_dump.norm_channels(ch, len(data), n)
        offs, strides, _total = geom_dump.layout(ch, n)
        if (offs[max(offs)] + strides[max(strides)] * n) > len(data):
            raise MeshError("%s 顶点流越界：需要 %d 实际 %d"
                            % (m.name, offs[max(offs)] + strides[max(strides)] * n, len(data)))
        m.strides = dict(strides)
        m.positions = geom_dump.chan_val(ch, 0, offs, strides, data, n)
        m.normals = geom_dump.chan_val(ch, 1, offs, strides, data, n)
        uv = geom_dump.chan_val(ch, 4, offs, strides, data, n)
        m.uvs = [] if uv is None else [uv / 65535.0]
        m.weights = geom_dump.chan_val(ch, 12, offs, strides, data, n)
        m.boneidx = geom_dump.chan_val(ch, 13, offs, strides, data, n)
        if m.boneidx is not None:
            m.boneidx = m.boneidx.astype(np.int64)
        m.shapes = decode_shapes(tree)
        out.append(m)
    return objs, out


def skin_ready(m):
    return m.positions is not None and m.weights is not None and m.boneidx is not None


def weight_ok(weights, lo=0.999, hi=1.001):
    s = weights.sum(axis=1)
    return float(((s >= lo) & (s <= hi)).mean())


def bindposes(tree, as_columns=False):
    """m_BindPose -> (n,4,4)，按 `eRC` 逐位读出（行主序，与 Unity Matrix4x4 一致）。

    本 game 的 bindpose 就是常规 inverse-bind 矩阵 `[Rᵀ | −Rᵀ·t]`：
    `boneWorld · bindpose == I`（见 selftest `skinning.bindpose_x_rest==I`）。
    `as_columns=True` 返回转置。
    """
    bp = tree.get("m_BindPose") or []
    out = np.zeros((len(bp), 4, 4), dtype=np.float64)
    for i, m in enumerate(bp):
        for r in range(4):
            for c in range(4):
                out[i, r, c] = float(m["e%d%d" % (r, c)])
    return out.transpose(0, 2, 1) if as_columns else out


def local_aabb(tree):
    b = tree.get("m_LocalAABB") or {}
    c = b.get("m_Center") or {}
    e = b.get("m_Extent") or {}
    return {
        "center": [float(c.get(k, 0.0)) for k in ("x", "y", "z")],
        "extent": [float(e.get(k, 0.0)) for k in ("x", "y", "z")],
    }