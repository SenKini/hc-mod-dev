# -*- coding: utf-8 -*-
# [archived] write merged2.npz (3495 v / 5314 tri) into a copy of the head bundle.
# inputs : skull/merged2.npz, skull/s1_src.npz, dist/Sparkle_Head/.../hanabi_head01.unity3d
# output : skull/hanabi_head01_skull.unity3d  (4738730 B)
# NOTE   : only the Mesh cf_O_face is replaced; the other 325 objects are copied verbatim.
"""s21: write the merged head back into a copy of hanabi_head01.unity3d.

Replaces only the cf_O_face Mesh object:
  vertex buffer rebuilt for the new vertex count (pos/normal/tangent/colour/uv0-4/weights/bone idx)
  index buffer rebuilt as u32, triangles grouped per submesh (cap+band appended to submesh 1)
  m_Shapes rebuilt from the dense deltas (53 channels, positions only)
  AABBs widened, bindpose / bones / SMR / materials / prefab untouched
"""
import json
import os
import shutil
import struct
import sys

import numpy as np
import UnityPy

ROOT = r"C:/Users/SenKini/文件/pi_workspace/game-mod-dev"
SK = os.path.join(ROOT, "out/scratch/kks_head/skull")
SRC = os.path.join(ROOT, "dist/Sparkle_Head/abdata/chara/MOD/hanabi/hanabi_head01.unity3d")
OUT = os.path.join(SK, "hanabi_head01_skull.unity3d")
WORK = os.path.join(SK, "_work")

FMT = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4,
       11: 4, 12: 4, 13: 4}
NP = {0: "<f4", 1: "<f2", 2: "<u1", 3: "<i1", 4: "<u2", 5: "<i2",
      6: "<u1", 7: "<i1", 8: "<u2", 9: "<i2", 10: "<u4", 11: "<i4",
      12: "<f4", 13: "<f4"}


class Lay(object):
    def __init__(self, ch, n):
        ns = 1 + max(c["stream"] for c in ch)
        self.stride = {}
        for s in range(ns):
            self.stride[s] = sum(c["dimension"] * FMT[c["format"]]
                                 for c in ch if c["stream"] == s and c["dimension"] > 0)
        self.off, acc = {}, 0
        for s in range(ns):
            self.off[s] = acc
            acc = (acc + self.stride[s] * n + 15) & ~15
        self.size = acc
        self.ch, self.n = ch, n

    def pos(self, idx):
        c = self.ch[idx]
        return self.off[c["stream"]] + c["offset"], self.stride[c["stream"]], c

    def read(self, buf, idx, n=None, dim=None):
        p, st, c = self.pos(idx)
        n = self.n if n is None else n
        d = c["dimension"] if dim is None else dim
        dt = np.dtype(NP[c["format"]])
        out = np.empty((n, d), dtype=np.float64 if dt.kind == "f" else np.int64)
        for i in range(n):
            out[i] = np.frombuffer(bytes(buf[p + i * st:p + i * st + d * dt.itemsize]), dtype=dt)
        return out

    def write(self, buf, idx, vals, dim=None):
        p, st, c = self.pos(idx)
        dt = np.dtype(NP[c["format"]])
        d = dim or vals.shape[1]
        raw = np.asarray(vals, dtype=dt).tobytes()
        for i in range(len(vals)):
            buf[p + i * st: p + i * st + d * dt.itemsize] = raw[i * d * dt.itemsize:(i + 1) * d * dt.itemsize]


def main():
    m = np.load(os.path.join(SK, "merged2.npz"), allow_pickle=True)
    pos, nrm, tan, uv = m["pos"], m["nrm"], m["tan"], m["uv"]
    widx, wval = m["widx"], m["wval"]
    T, SMP = m["T"].astype(np.int64), m["SMP"].astype(np.int64)
    BSN = [str(x) for x in m["bs_names"]]
    BN = [str(x) for x in m["bone_names"]]
    BS = m["bs_deltas"]
    NV, NT = len(pos), len(T)
    print("MERGED> %d verts %d tris ; SPM counts %s" % (NV, NT, np.bincount(SMP).tolist()))

    os.makedirs(WORK, exist_ok=True)
    wb = os.path.join(WORK, "hanabi_head01.unity3d")
    shutil.copyfile(SRC, wb)
    env = UnityPy.load(wb)
    mesh = None
    for o in env.objects:
        if o.type.name == "Mesh":
            t = o.read_typetree()
            if t.get("m_Name") == "cf_O_face" and t["m_VertexData"]["m_VertexCount"] == 3322:
                mesh, tree = o, t
                break
    assert mesh is not None
    vd = tree["m_VertexData"]
    n0 = vd["m_VertexCount"]
    print("MESH> cf_O_face pid %d v0=%d ifmt=%s" % (mesh.path_id, n0, tree.get("m_IndexFormat")))
    lay0 = Lay(vd["m_Channels"], n0)
    buf0 = bytearray(vd["m_DataSize"])
    print("     channels %s" % [(i, c["stream"], c["offset"], c["format"], c["dimension"])
                                for i, c in enumerate(vd["m_Channels"]) if c["dimension"] > 0])
    # cross-check against the npz arrays
    p0, nn0 = lay0.read(buf0, 0, dim=3), lay0.read(buf0, 1, dim=3)
    uv0, col0 = lay0.read(buf0, 4, dim=2), lay0.read(buf0, 3, dim=4)
    w0, i0 = lay0.read(buf0, 12, dim=4), lay0.read(buf0, 13, dim=4)
    ss = np.load(os.path.join(SK, "s1_src.npz"), allow_pickle=True)
    print("CHECK> pos err %.2e ; normal err %.2e ; uv0 err %.2e ; weights err %.2e ; boneidx equal %s" % (
        np.abs(p0 * 1000.0 - ss["V"]).max(), np.abs(nn0 - ss["N"]).max(),
        np.abs(uv0 - ss["UV"]).max(), np.abs(w0 - ss["W"]).max(),
        bool((i0.astype(np.int64) == ss["I"]).all())))
    print("     colour range", col0.min(0), col0.max(0))
    uvs_extra = [lay0.read(buf0, k, dim=2) for k in (5, 6, 7, 8)]
    print("     uv1..4 absmax %s" % [float(np.abs(u).max()) for u in uvs_extra])

    # ---------------- rebuild the vertex buffer ----------------
    lay = Lay(vd["m_Channels"], NV)
    nb = bytearray(lay.size)
    # original vertex attributes for source rows: remap through the cleaning
    s = np.load(os.path.join(SK, "s1_src.npz"), allow_pickle=True)
    # original -> compacted map from the cleaning step (keep-first)
    newmap = m["newmap"].astype(np.int64)
    first_old = np.full(int(newmap.max()) + 1, -1, np.int64)
    for o in range(len(newmap) - 1, -1, -1):
        first_old[newmap[o]] = o
    nS = int(m["nS"])
    col = np.full((NV, 4), 255, np.int64)
    col[:nS] = col0[first_old[:nS]]
    # band-inner copies live at the (paired) rim: copy their colour from the paired rim row
    rimidx = np.asarray(m["rim_paired"], np.int64)
    col[nS + int(m["nC"]):] = col[rimidx]
    lay.write(nb, 0, pos / 1000.0)
    lay.write(nb, 1, nrm)
    lay.write(nb, 2, tan)
    lay.write(nb, 3, col)
    lay.write(nb, 4, uv)
    for k, arr in zip((5, 6, 7, 8), uvs_extra):
        full = np.zeros((NV, 2))
        full[:nS] = arr[first_old[:nS]]
        lay.write(nb, k, full)
    lay.write(nb, 12, wval)
    lay.write(nb, 13, widx.astype(np.uint32))
    print("WRITE> vertex buffer %d bytes (was %d) ; stride0 %d stride1 %d stride2 %d" % (
        lay.size, len(buf0), lay.stride[0], lay.stride[1], lay.stride[2]))

    # ---------------- index buffer, grouped per submesh ----------------
    order = np.argsort(SMP, kind="stable")
    Ti = T[order]
    counts = np.bincount(SMP, minlength=len(tree["m_SubMeshes"]))
    first = np.concatenate([[0], np.cumsum(counts) * 3 * 4])[:-1]
    print("WRITE> index buffer %d indices (%d tris) ; submesh counts %s" % (
        Ti.size, len(Ti), counts.tolist()))
    tree["m_IndexBuffer"] = Ti.astype("<u4").tobytes()
    tree["m_IndexFormat"] = 1
    for k, sm in enumerate(tree["m_SubMeshes"]):
        a, b = int(sum(counts[:k])), int(sum(counts[:k + 1]))
        sm["firstByte"] = int(first[k])
        sm["indexCount"] = int(counts[k] * 3)
        if b > a:
            sub = Ti[a:b]
            sm["firstVertex"] = int(sub.min())
            sm["vertexCount"] = int(sub.max() - sub.min() + 1)
        else:
            sm["firstVertex"] = 0
            sm["vertexCount"] = 0
        sm["baseVertex"] = 0
    vd["m_VertexCount"] = NV
    vd["m_DataSize"] = bytes(nb)

    # ---------------- AABBs ----------------
    mn, mx = (pos / 1000.0).min(0), (pos / 1000.0).max(0)
    cen, ext = (mn + mx) / 2, (mx - mn) / 2
    old = tree["m_LocalAABB"]
    for i, k in enumerate("xyz"):
        old["m_Extent"][k] = max(old["m_Extent"][k], abs(cen[i] - old["m_Center"][k]) + ext[i])
    aabb = {"m_Center": {k: float(cen[i]) for i, k in enumerate("xyz")},
            "m_Extent": {k: float(ext[i]) for i, k in enumerate("xyz")}}
    for sm in tree["m_SubMeshes"]:
        sm["localAABB"] = {k: dict(v) for k, v in aabb.items()}
    bp = np.array([[[r["e00"], r["e01"], r["e02"], r["e03"]],
                    [r["e10"], r["e11"], r["e12"], r["e13"]],
                    [r["e20"], r["e21"], r["e22"], r["e23"]],
                    [r["e30"], r["e31"], r["e32"], r["e33"]]] for r in tree["m_BindPose"]])
    hom = np.hstack([pos / 1000.0, np.ones((NV, 1))])
    grown = 0
    for b in range(len(bp)):
        sel = (widx == b).any(1)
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
    print("WRITE> AABB center %s extent %s ; %d bones widened" % (
        np.round(cen, 4), np.round(ext, 4), grown))

    # ---------------- blendshapes ----------------
    sh = tree["m_Shapes"]
    assert [c["name"] for c in sh["channels"]] == BSN, "channel names differ"
    assert all(not s_["hasNormals"] and not s_["hasTangents"] for s_ in sh["shapes"])
    verts_out, shapes_out = [], []
    for i in range(len(sh["shapes"])):
        dv = BS[i] / 1000.0
        idxs = np.nonzero(np.abs(dv).max(1) > 1e-9)[0]
        shapes_out.append({"firstVertex": len(verts_out), "vertexCount": int(idxs.size),
                           "hasNormals": False, "hasTangents": False})
        z = {"x": 0.0, "y": 0.0, "z": 0.0}
        for vi in idxs:
            verts_out.append({"vertex": {"x": float(dv[vi, 0]), "y": float(dv[vi, 1]),
                                         "z": float(dv[vi, 2])},
                              "normal": dict(z), "tangent": dict(z), "index": int(vi)})
    old_n = len(sh["vertices"])
    sh["shapes"], sh["vertices"] = shapes_out, verts_out
    print("SHAPE> %d channels, %d delta verts (was %d) ; channel names/hashes/fullWeights untouched" % (
        len(shapes_out), len(verts_out), old_n))

    mesh.save_typetree(tree)
    outdir = os.path.join(SK, "_out")
    os.makedirs(outdir, exist_ok=True)
    env.save(pack="original", out_path=outdir)
    prod = os.path.join(outdir, os.path.basename(wb))
    assert os.path.exists(prod), "save failed"
    shutil.copyfile(prod, OUT)
    print("SAVED> %s (%d bytes ; source %d)" % (OUT, os.path.getsize(OUT), os.path.getsize(SRC)))
    json.dump(dict(n_verts=NV, n_tris=NT, sub_counts=counts.tolist(),
                   out=OUT, size=os.path.getsize(OUT), shape_verts=len(verts_out),
                   bones_widened=grown),
              open(os.path.join(SK, "s26_write.json"), "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()