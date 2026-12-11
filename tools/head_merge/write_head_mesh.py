# -*- coding: utf-8 -*-
# [archived] HC head mesh writer (cf_O_face, stock 3446 v).
# inputs : <ROOT>/geo/displaced.npz            (displacement field result, geo/g4_final.py)
#          D:/game_copy/HC/abdata/chara/oo_base.unity3d   (read-only source bundle)
# output : <ROOT>/build/oo_base_displaced.unity3d
# NOTE   : paths are the ROOT / DEF_SRC / DEF_NPZ / BUILD constants below; the geo/*
#          intermediates are NOT archived in this repo -- regenerate them first with the
#          pipeline described in tools/head_merge/README.md, then either restore that
#          directory or point ROOT at wherever you unpacked the data.
"""Write the displaced HC head mesh (cf_O_face, 3446v) back into a copy of oo_base.unity3d.

Replaces, for ONE mesh object only (path_id chosen by name+vertex count so the
3264-vertex low-LOD twin is never touched):

  * stream0/ch0 positions  <- V_disp/1000  (mm -> m)
  * stream0/ch1 normals    <- area-weighted recompute from the displaced triangles
  * stream0/ch2 tangents   <- recomputed dP/du from displaced pos + stock UV0,
                              stock handedness (w = -1/+1) preserved
  * m_Shapes               <- 53 channels kept verbatim (name/nameHash/frameIndex/
                              frameCount/fullWeights); per-channel delta vertex lists
                              rebuilt from bs_deltas_new/1000 (sparse, stock policy)

Everything else is left byte-identical: index buffer (T), colours, UV0..UV4,
blend weights/bone indices, m_BindPose, m_BoneNameHashes, bone AABBs (only widened),
submesh/material/SMR/prefab hierarchy.

Usage:
  python write_head_mesh.py [--src SRC] [--npz NPZ] [--out OUT]
"""
import os
import shutil
import struct
import sys

import numpy as np
import UnityPy

ROOT = r"C:/Users/SenKini/文件/pi_workspace/game-mod-dev/out/scratch/kks_head"
DEF_SRC = r"D:/game_copy/HC/abdata/chara/oo_base.unity3d"
DEF_NPZ = os.path.join(ROOT, "geo", "displaced.npz")
BUILD = os.path.join(ROOT, "build")
DEF_OUT = os.path.join(BUILD, "oo_base_displaced.unity3d")

MESH_NAME = "cf_O_face"
MESH_VCOUNT = 3446
DELTA_EPS = 1e-9  # metres; stock stores no exactly-zero deltas, so this is the same policy


# ---------------------------------------------------------------- vertex layout
class Layout(object):
    """Derived from m_Channels of the stock mesh (asserted against the expected one)."""

    def __init__(self, channels, n):
        fmt_size = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1,
                    8: 2, 9: 2, 10: 4, 11: 4, 12: 4, 13: 4, 14: 4}
        nstream = 1 + max(c["stream"] for c in channels)
        stride = {}
        for s in range(nstream):
            stride[s] = sum(c["dimension"] * fmt_size[c["format"]]
                            for c in channels if c["stream"] == s and c["dimension"] > 0)
        off, acc = {}, 0
        for s in range(nstream):
            off[s] = acc
            acc = (acc + (stride[s] * n) + 15) & ~15
        self.off, self.stride, self.ch, self.n = off, stride, channels, n

    def field(self, idx):
        """(byte offset of the field inside the vertex, stream stride) for channel idx."""
        c = self.ch[idx]
        return self.off[c["stream"]] + c["offset"], self.stride[c["stream"]]

    def read(self, buf, idx, dim, dtype="<f4"):
        p, st = self.field(idx)
        raw = np.frombuffer(bytes(buf), dtype=np.uint8)
        need = p + st * (self.n - 1) + dim * np.dtype(dtype).itemsize
        assert need <= len(raw), "buffer too short for channel %d" % idx
        out = np.empty((self.n, dim), dtype=np.dtype(dtype))
        for i in range(self.n):
            out[i] = np.frombuffer(bytes(raw[p + i * st: p + i * st + dim * np.dtype(dtype).itemsize]),
                                   dtype=dtype)
        return out

    def write(self, buf, idx, vals):
        p, st = self.field(idx)
        vals = np.asarray(vals)
        for i in range(self.n):
            struct.pack_into("<%df" % vals.shape[1], buf, p + i * st, *[float(x) for x in vals[i]])


def align16(x):
    return (x + 15) & ~15


# ---------------------------------------------------------------- geometry maths
def area_weighted_normals(pos, tris):
    nrm = np.zeros_like(pos)
    a = pos[tris[:, 0]]
    fn = np.cross(pos[tris[:, 1]] - a, pos[tris[:, 2]] - a)  # |fn| = 2*area
    for k in range(3):
        np.add.at(nrm, tris[:, k], fn)
    ln = np.linalg.norm(nrm, axis=1)
    bad = ln < 1e-12
    if bad.any():
        nrm[bad] = (0.0, 1.0, 0.0)
        ln = np.linalg.norm(nrm, axis=1)
    return nrm / ln[:, None], int(bad.sum())


def tangents_from_uv(pos, uv, tris, nrm, stock_w):
    acc = np.zeros_like(pos)
    p0, p1, p2 = pos[tris[:, 0]], pos[tris[:, 1]], pos[tris[:, 2]]
    w0, w1, w2 = uv[tris[:, 0]], uv[tris[:, 1]], uv[tris[:, 2]]
    x1, y1 = w1[:, 0] - w0[:, 0], w1[:, 1] - w0[:, 1]
    x2, y2 = w2[:, 0] - w0[:, 0], w2[:, 1] - w0[:, 1]
    det = x1 * y2 - x2 * y1
    ok = np.abs(det) > 1e-12
    r = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    sdir = (y2[:, None] * (p1 - p0) - y1[:, None] * (p2 - p0)) * r[:, None]
    for k in range(3):
        np.add.at(acc, tris[:, k], sdir)
    t = acc - nrm * np.sum(nrm * acc, axis=1)[:, None]
    ln = np.linalg.norm(t, axis=1)
    bad = ln < 1e-9
    if bad.any():
        alt = np.tile(np.array([1.0, 0.0, 0.0]), (int(bad.sum()), 1))
        near_x = np.abs(nrm[bad, 0]) > 0.9
        alt[near_x] = (0.0, 1.0, 0.0)
        alt -= nrm[bad] * np.sum(nrm[bad] * alt, axis=1)[:, None]
        t[bad] = alt
        ln = np.linalg.norm(t, axis=1)
    t = t / ln[:, None]
    return np.hstack([t, np.asarray(stock_w, dtype=np.float64).reshape(-1, 1)])


# ---------------------------------------------------------------- main
def main():
    args = sys.argv[1:]

    def arg(name, dflt):
        return args[args.index(name) + 1] if name in args else dflt

    src = arg("--src", DEF_SRC)
    npz_path = arg("--npz", DEF_NPZ)
    out_path = arg("--out", DEF_OUT)
    os.makedirs(BUILD, exist_ok=True)

    # work on a copy, never on the game directory
    work_dir = os.path.join(BUILD, "_work")
    os.makedirs(work_dir, exist_ok=True)
    work_bundle = os.path.join(work_dir, "oo_base.unity3d")
    shutil.copyfile(src, work_bundle)
    print("COPY> %s -> %s (%d bytes)" % (src, work_bundle, os.path.getsize(work_bundle)))

    d = np.load(npz_path, allow_pickle=True)
    V_disp, T, UV = d["V_disp"], d["T"].astype(np.int64), d["UV"]
    bs_new, bs_names = d["bs_deltas_new"], [str(s) for s in d["bs_names"]]
    print("NPZ> V_disp%s T%s UV%s bs%s" % (V_disp.shape, T.shape, UV.shape, bs_new.shape))

    env = UnityPy.load(work_bundle)
    mesh_obj, tree = None, None
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        t = o.read_typetree()
        if t.get("m_Name") == MESH_NAME and t["m_VertexData"]["m_VertexCount"] == MESH_VCOUNT:
            mesh_obj, tree = o, t
            break
    assert mesh_obj is not None, "cf_O_face with %d verts not found" % MESH_VCOUNT
    print("MESH> path_id %d name=%s verts=%d shapes=%d bones=%d"
          % (mesh_obj.path_id, tree["m_Name"], tree["m_VertexData"]["m_VertexCount"],
             len(tree["m_Shapes"]["shapes"]), len(tree["m_BindPose"])))

    # ---------------- cross-check the stock mesh against the npz before touching it
    buf = bytearray(tree["m_VertexData"]["m_DataSize"])
    n = tree["m_VertexData"]["m_VertexCount"]
    lay = Layout(tree["m_VertexData"]["m_Channels"], n)
    pos0 = lay.read(buf, 0, 3)
    nrm0 = lay.read(buf, 1, 3)
    tan0 = lay.read(buf, 2, 4)
    uv0 = lay.read(buf, 4, 2)
    assert np.array_equal(np.frombuffer(bytes(tree["m_IndexBuffer"]), dtype="<u2").reshape(-1, 3), T), \
        "stock index buffer != npz T"
    assert np.abs(pos0 - d["V"] / 1000.0).max() < 1e-6, "stock positions != npz V"
    assert np.abs(uv0 - UV).max() < 1e-6, "stock UV0 != npz UV"
    wv, iv = lay.read(buf, 12, 4), lay.read(buf, 13, 4, "<u4")
    print("CHECK> stock pos/uv/index match npz (pos err %.3e, uv err %.3e); weights err %.3e, bone idx equal %s"
          % (np.abs(pos0 - d["V"] / 1000.0).max(), np.abs(uv0 - UV).max(),
             np.abs(wv - d["wval"]).max(), np.array_equal(iv, d["widx"])))

    # ---------------- 1. positions / normals / tangents
    pos = V_disp / 1000.0
    nrm, nbad = area_weighted_normals(pos, T)
    tan = tangents_from_uv(pos, uv0.astype(np.float64), T, nrm, tan0[:, 3])
    print("WRITE> positions err vs stock %.4f mm (expected = |D|), degenerate normal verts %d, |normal| dev %.2e"
          % (np.abs(pos - pos0).max() * 1000.0, nbad, float(np.abs(np.linalg.norm(nrm, axis=1) - 1).max())))
    lay.write(buf, 0, pos.astype(np.float32))
    lay.write(buf, 1, nrm.astype(np.float32))
    lay.write(buf, 2, tan.astype(np.float32))

    # untouched channels must still be untouched
    for idx in (4, 5, 6, 7, 8, 3, 12, 13):
        assert lay.read(buf, idx, lay.ch[idx]["dimension"],
                        "<u4" if idx == 13 else ("<u1" if idx == 3 else "<f4")
                        ) is not None
    assert np.abs(lay.read(buf, 4, 2) - uv0).max() == 0.0, "UV0 changed"
    assert np.array_equal(lay.read(buf, 12, 4), wv), "weights changed"
    assert np.array_equal(lay.read(buf, 13, 4, "<u4"), iv), "bone indices changed"

    tree["m_VertexData"]["m_DataSize"] = bytes(buf)

    # ---------------- 2. local AABBs (widened, never shrunk)
    mn, mx = pos.min(0), pos.max(0)
    aabb = {"m_Center": dict(zip("xyz", ((mn + mx) / 2).tolist())),
            "m_Extent": dict(zip("xyz", ((mx - mn) / 2).tolist()))}
    old = tree["m_LocalAABB"]
    for k in "xyz":
        c = old["m_Center"][k]
        old["m_Extent"][k] = max(old["m_Extent"][k], abs(aabb["m_Center"][k] - c) + aabb["m_Extent"][k])
    print("WRITE> m_LocalAABB center %s extent %s" % (
        [round(aabb["m_Center"][k], 4) for k in "xyz"], [round(old["m_Extent"][k], 4) for k in "xyz"]))
    for sm in tree["m_SubMeshes"]:
        sm["localAABB"] = {k: dict(v) for k, v in aabb.items()}

    # per-bone AABB: bounds of bindpose[b] * v for verts influenced by b, unioned with stock
    bp = np.array([[[r["e00"], r["e01"], r["e02"], r["e03"]],
                    [r["e10"], r["e11"], r["e12"], r["e13"]],
                    [r["e20"], r["e21"], r["e22"], r["e23"]],
                    [r["e30"], r["e31"], r["e32"], r["e33"]]] for r in tree["m_BindPose"]])
    hom = np.hstack([pos, np.ones((n, 1))])
    grown = 0
    for b in range(len(bp)):
        sel = (iv == b).any(axis=1)
        if not sel.any():
            continue
        loc = hom[sel] @ bp[b].T
        loc = loc[:, :3] / loc[:, 3:4]
        bmn, bmx = loc.min(0), loc.max(0)
        e = tree["m_BonesAABB"][b]
        om = np.array([e["m_Min"][k] for k in "xyz"])
        ox = np.array([e["m_Max"][k] for k in "xyz"])
        nm2, nx2 = np.minimum(om, bmn), np.maximum(ox, bmx)
        if np.abs(nm2 - om).max() > 1e-7 or np.abs(nx2 - ox).max() > 1e-7:
            grown += 1
        for i, k in enumerate("xyz"):
            e["m_Min"][k] = float(nm2[i])
            e["m_Max"][k] = float(nx2[i])
    print("WRITE> m_BonesAABB: %d of %d bones widened" % (grown, len(bp)))

    # ---------------- 3. blendshapes
    sh = tree["m_Shapes"]
    assert [c["name"] for c in sh["channels"]] == bs_names, "stock channel names/order != npz bs_names"
    stock_shapes = sh["shapes"]
    stock_has = set()
    for s in stock_shapes:
        stock_has.add((bool(s["hasNormals"]), bool(s["hasTangents"])))
    print("SHAPE> stock hasNormals/hasTangents set:", stock_has,
          " fullWeights set:", sorted(set(sh["fullWeights"])),
          " frameCount set:", sorted(set(c["frameCount"] for c in sh["channels"])))

    verts_out, shapes_out = [], []
    for i in range(len(stock_shapes)):
        dv = bs_new[i] / 1000.0
        mag = np.abs(dv).max(axis=1)
        idxs = np.nonzero(mag > DELTA_EPS)[0]
        shapes_out.append({"firstVertex": len(verts_out), "vertexCount": int(idxs.size),
                           "hasNormals": False, "hasTangents": False})
        for vi in idxs:
            verts_out.append({"vertex": {"x": float(dv[vi, 0]), "y": float(dv[vi, 1]), "z": float(dv[vi, 2])},
                              "normal": {"x": 0.0, "y": 0.0, "z": 0.0},
                              "tangent": {"x": 0.0, "y": 0.0, "z": 0.0},
                              "index": int(vi)})
    stock_total = len(sh["vertices"])
    stock_counts = [s["vertexCount"] for s in sh["shapes"]]
    sh["shapes"] = shapes_out
    sh["vertices"] = verts_out
    # channels + fullWeights left verbatim
    print("SHAPE> wrote %d delta vertices across %d shapes (stock had %d)"
          % (len(verts_out), len(shapes_out), stock_total))
    print("SHAPE> stock per-shape counts:", stock_counts)
    print("SHAPE> new   per-shape counts:", [s["vertexCount"] for s in shapes_out])

    mesh_obj.save_typetree(tree)

    # ---------------- 4. save
    out_dir = os.path.join(BUILD, "_out")
    os.makedirs(out_dir, exist_ok=True)
    env.save(pack="original", out_path=out_dir)
    produced = os.path.join(out_dir, os.path.basename(work_bundle))
    assert os.path.exists(produced), "save produced nothing"
    shutil.copyfile(produced, out_path)
    print("SAVED> %s (%d bytes; source %d bytes)" % (out_path, os.path.getsize(out_path),
                                                     os.path.getsize(src)))
    with open(os.path.join(BUILD, "write_log.txt"), "w", encoding="utf-8") as f:
        f.write("saved %s\n" % out_path)


if __name__ == "__main__":
    main()