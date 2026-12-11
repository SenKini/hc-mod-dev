# -*- coding: utf-8 -*-
"""Read / write the cf_O_face Mesh inside the delivered head bundle.

Only the fields a geometry step needs are exposed: positions, normals, bone
weights, the index buffer (per-submesh triangle ranges) and the blendshape
frame deltas.  Everything else in the bundle is copied through UnityPy's
"original" packer, so a write that touches only pos + shapes leaves normals,
UVs, colours, tangents, weights, indices, AABBs and every other object
unchanged.

Vertex streams are stored as one concatenated blob (m_DataSize) split into
per-stream strides by m_Channels; positions / normals / tangents live in
stream 0, weights + bone indices in stream 2.  Positions and shape deltas are
in metres inside the bundle.
"""
import os
import shutil
import tempfile

import UnityPy
import numpy as np

FMT_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2,
            10: 4, 11: 4, 12: 4, 13: 4}
NP = {0: "<f4", 1: "<f2", 2: "<u1", 3: "<i1", 4: "<u2", 5: "<i2",
      6: "<u1", 7: "<i1", 8: "<u2", 9: "<i2", 10: "<u4", 11: "<i4",
      12: "<f4", 13: "<f4"}

CH_POS, CH_NRM, CH_TAN, CH_COL, CH_UV0 = 0, 1, 2, 3, 4
CH_W, CH_WI = 12, 13


def align16(x):
    return (x + 15) & ~15


class Lay(object):
    """Per-stream stride / base offset of one vertex buffer."""

    def __init__(self, channels, n):
        self.ch, self.n = channels, n
        ns = 1 + max(c["stream"] for c in channels)
        self.stride = {}
        for s in range(ns):
            self.stride[s] = sum(c["dimension"] * FMT_SIZE[c["format"]]
                                 for c in channels
                                 if c["stream"] == s and c["dimension"] > 0)
        self.off, acc = {}, 0
        for s in range(ns):
            self.off[s] = acc
            acc = align16(acc + self.stride[s] * n)
        self.size = acc

    def field(self, idx):
        c = self.ch[idx]
        return self.off[c["stream"]] + c["offset"], self.stride[c["stream"]], c

    def read(self, buf, idx, n=None, dim=None):
        p, st, c = self.field(idx)
        n = self.n if n is None else n
        d = c["dimension"] if dim is None else dim
        dt = np.dtype(NP[c["format"]])
        kind = np.float64 if dt.kind == "f" else np.int64
        out = np.empty((n, d), dtype=kind)
        b = bytes(buf)
        for i in range(n):
            q = p + i * st
            out[i] = np.frombuffer(b[q:q + d * dt.itemsize], dtype=dt)
        return out

    def write(self, buf, idx, vals, dim=None):
        p, st, c = self.field(idx)
        dt = np.dtype(NP[c["format"]])
        d = c["dimension"] if dim is None else dim
        vals = np.asarray(vals)
        if vals.ndim == 2 and vals.shape[1] != d:
            raise ValueError("channel %d takes %d floats per vertex, got a (%d, %d) array"
                             % (idx, d, vals.shape[0], vals.shape[1]))
        if vals.ndim == 2 and len(vals) != self.n:
            raise ValueError("channel %d has %d vertices, got %d" % (idx, self.n, len(vals)))
        raw = np.asarray(vals, dtype=dt).tobytes()
        isz = d * dt.itemsize
        for i in range(len(vals)):
            q = p + i * st
            buf[q:q + isz] = raw[i * isz:(i + 1) * isz]


class FaceMesh(object):
    """cf_O_face of one head bundle.  Positions / deltas are in metres."""

    def __init__(self, bundle, name="cf_O_face"):
        self.bundle = bundle
        self.name = name
        env = UnityPy.load(bundle)
        self.obj = None
        for o in env.objects:
            if o.type.name != "Mesh":
                continue
            t = o.read_typetree()
            if t.get("m_Name") == name:
                self.obj, self.tree = o, t
                break
        if self.obj is None:
            raise SystemExit("mesh %r not found in %s" % (name, bundle))
        self.vd = self.tree["m_VertexData"]
        self.nv = self.vd["m_VertexCount"]
        self.lay = Lay(self.vd["m_Channels"], self.nv)
        self.buf = bytearray(self.vd["m_DataSize"])
        self.pos = self.lay.read(self.buf, CH_POS)
        self.nrm = self.lay.read(self.buf, CH_NRM)
        self.w = self.lay.read(self.buf, CH_W)
        self.wi = self.lay.read(self.buf, CH_WI)
        self._read_index()
        self._read_shapes()

    # ---------------- index buffer / submeshes
    def _read_index(self):
        wide = int(self.tree.get("m_IndexFormat", 1)) == 1
        dt = "<u4" if wide else "<u2"
        size = 4 if wide else 2
        self.index = np.frombuffer(bytes(self.tree["m_IndexBuffer"]),
                                   dtype=dt).reshape(-1, 3)
        self.sub_ranges = [(sm["firstByte"] // (3 * size),
                            sm["indexCount"] // 3)
                           for sm in self.tree["m_SubMeshes"]]
        self.tri_sub = np.zeros(len(self.index), dtype=np.int64)
        for k, (a, n) in enumerate(self.sub_ranges):
            self.tri_sub[a:a + n] = k

    def edges(self):
        """Unique undirected edges as an (E,2) int array."""
        e = np.vstack([self.index[:, [0, 1]], self.index[:, [1, 2]],
                       self.index[:, [2, 0]]])
        return np.unique(np.sort(e, axis=1), axis=0)

    def dominant_bone(self):
        return self.wi[np.arange(self.nv), self.w.argmax(1)]

    # ---------------- blendshapes
    def _read_shapes(self):
        sh = self.tree["m_Shapes"]
        self.channels = [(c["name"], c["frameIndex"]) for c in sh["channels"]]
        self.deltas = []
        for fr in sh["shapes"]:
            d = np.zeros((self.nv, 3))
            a, n = fr["firstVertex"], fr["vertexCount"]
            for v in sh["vertices"][a:a + n]:
                d[v["index"]] = (v["vertex"]["x"], v["vertex"]["y"],
                                 v["vertex"]["z"])
            self.deltas.append(d)

    def scale_shapes(self, scale_per_vertex):
        """Scale every frame delta by scale_per_vertex[idx]; returns #verts."""
        nchanged = 0
        for fr in self.tree["m_Shapes"]["shapes"]:
            a, n = fr["firstVertex"], fr["vertexCount"]
            for v in self.tree["m_Shapes"]["vertices"][a:a + n]:
                s = float(scale_per_vertex[v["index"]])
                if s == 1.0:
                    continue
                for k in "xyz":
                    v["vertex"][k] = float(v["vertex"][k]) * s
                nchanged += 1
        return nchanged

    # ---------------- write back
    def set_positions(self, pos_m):
        self.pos = np.asarray(pos_m, dtype=np.float64)
        self.lay.write(self.buf, CH_POS, self.pos)
        self.vd["m_DataSize"] = bytes(self.buf)
        self.vd["m_VertexCount"] = self.nv

    def save(self, out_path):
        if os.path.abspath(out_path) == os.path.abspath(self.bundle):
            raise SystemExit("refusing to overwrite the source bundle")
        tmp = tempfile.mkdtemp(prefix="facemesh_")
        try:
            work = os.path.join(tmp, "in.unity3d")
            shutil.copyfile(self.bundle, work)
            env = UnityPy.load(work)
            obj = None
            for o in env.objects:
                if o.type.name == "Mesh" and \
                        o.read_typetree().get("m_Name") == self.name:
                    obj = o
                    break
            obj.save_typetree(self.tree)
            odir = os.path.join(tmp, "out")
            os.makedirs(odir)
            env.save(pack="original", out_path=odir)
            shutil.copyfile(os.path.join(odir, "in.unity3d"), out_path)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return out_path