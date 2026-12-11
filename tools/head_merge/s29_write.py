# -*- coding: utf-8 -*-
# [archived] write final_mesh.npz (3503 v / 5322 tri) into a copy of the head bundle.
# inputs : neck/final_mesh.npz, dist/Sparkle_Head/.../hanabi_head01.unity3d
# output : neck/hanabi_head01_neck.unity3d  (4740769 B, identical to the shipped dist head)
"""s29: write the neck-repaired head into a copy of the delivered bundle.

Only the cf_O_face Mesh object is replaced (3503 v / 5322 tri).
Everything else (326 objects) is copied byte-for-byte by UnityPy's 'original' packer.
"""
import json
import os
import shutil

import numpy as np
import UnityPy

ROOT = r"C:/Users/SenKini/文件/pi_workspace/game-mod-dev"
SK = os.path.join(ROOT, "out/scratch/kks_head/neck")
SRC = os.path.join(ROOT, "dist/Sparkle_Head/abdata/chara/MOD/hanabi/hanabi_head01.unity3d")
OUT = os.path.join(SK, "hanabi_head01_neck.unity3d")
WORK = os.path.join(SK, "_work")
NV0 = 3495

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
            out[i] = np.frombuffer(bytes(buf[p + i * st:p + i * st + d * dt.itemsize]),
                                   dtype=dt)
        return out

    def write(self, buf, idx, vals, dim=None):
        p, st, c = self.pos(idx)
        dt = np.dtype(NP[c["format"]])
        d = dim or vals.shape[1]
        raw = np.asarray(vals, dtype=dt).tobytes()
        isz = d * dt.itemsize
        for i in range(len(vals)):
            buf[p + i * st: p + i * st + isz] = raw[i * isz:(i + 1) * isz]


def main():
    f = np.load(os.path.join(SK, "final_mesh.npz"), allow_pickle=True)
    pos, nrm, tan, uv = f["pos"], f["nrm"], f["tan"], f["uv"]
    widx, wval = f["widx"], f["wval"]
    T, SMP = f["T"].astype(np.int64), f["SMP"].astype(np.int64)
    BSN = [str(x) for x in f["bs_names"]]
    BS = f["bs_deltas"]
    nold = int(f["nold"])
    NV, NT = len(pos), len(T)
    print("FINAL> %d v / %d tri (old %d) ; sub counts %s" % (
        NV, NT, nold, np.bincount(SMP).tolist()))

    os.makedirs(WORK, exist_ok=True)
    wb = os.path.join(WORK, "hanabi_head01_neck.unity3d")
    shutil.copyfile(SRC, wb)
    env = UnityPy.load(wb)
    mesh = tree = None
    for o in env.objects:
        if o.type.name == "Mesh":
            t = o.read_typetree()
            if t.get("m_Name") == "cf_O_face" and t["m_VertexData"]["m_VertexCount"] == NV0:
                mesh, tree = o, t
                break
    assert mesh is not None, "cf_O_face(%d v) not found" % NV0
    vd = tree["m_VertexData"]
    print("MESH> pid %d v0=%d ifmt=%s buffer %d" % (
        mesh.path_id, vd["m_VertexCount"], tree.get("m_IndexFormat"),
        len(vd["m_DataSize"])))
    lay0 = Lay(vd["m_Channels"], NV0)
    buf0 = bytearray(vd["m_DataSize"])
    col0 = lay0.read(buf0, 3, dim=4)
    uvs_extra = [lay0.read(buf0, k, dim=2) for k in (5, 6, 7, 8)]
    print("     colour %s ; uv1..4 absmax %s" % (
        (col0.min(0), col0.max(0)), [float(np.abs(u).max()) for u in uvs_extra]))

    # ---- new rows for colour / uv1..4: interpolate along the split edge
    col = np.zeros((NV, 4), np.int64)
    col[:nold] = col0
    ex = [np.zeros((NV, 2)) for _ in range(4)]
    for k in range(4):
        ex[k][:nold] = uvs_extra[k]
    for j, (a, b, t, cvi) in enumerate(f["added_edge"]):
        a, b, t = int(a), int(b), float(t)
        v = nold + j
        col[v] = np.round(col0[a] * (1 - t) + col0[b] * t).astype(np.int64)
        for k in range(4):
            ex[k][v] = uvs_extra[k][a] * (1 - t) + uvs_extra[k][b] * t
    assert (col == 255).all(), "colour not uniform"

    # ---------------- vertex buffer
    lay = Lay(vd["m_Channels"], NV)
    nb = bytearray(lay.size)
    lay.write(nb, 0, pos / 1000.0)
    lay.write(nb, 1, nrm)
    lay.write(nb, 2, tan)
    lay.write(nb, 3, col)
    lay.write(nb, 4, uv)
    for k in range(4):
        lay.write(nb, 5 + k, ex[k])
    lay.write(nb, 12, wval)
    lay.write(nb, 13, widx.astype(np.uint32))
    print("WRITE> buffer %d B (was %d) ; stride %d/%d/%d" % (
        lay.size, len(buf0), lay.stride[0], lay.stride[1], lay.stride[2]))

    # ---------------- index buffer, grouped per submesh
    order = np.argsort(SMP, kind="stable")
    Ti = T[order]
    nsub = len(tree["m_SubMeshes"])
    counts = np.bincount(SMP, minlength=nsub)
    tree["m_IndexBuffer"] = Ti.astype("<u4").tobytes()
    tree["m_IndexFormat"] = 1
    for k, sm in enumerate(tree["m_SubMeshes"]):
        a, b = int(sum(counts[:k])), int(sum(counts[:k + 1]))
        sm["firstByte"] = int(a * 3 * 4)
        sm["indexCount"] = int(counts[k] * 3)
        if b > a:
            sub = Ti[a:b]
            sm["firstVertex"] = int(sub.min())
            sm["vertexCount"] = int(sub.max() - sub.min() + 1)
        else:
            sm["firstVertex"] = 0
            sm["vertexCount"] = 0
        sm["baseVertex"] = 0
    print("WRITE> idx %d (%d tri) submesh counts %s" % (
        Ti.size, len(Ti), counts.tolist()))
    vd["m_VertexCount"] = NV
    vd["m_DataSize"] = bytes(nb)

    # ---------------- AABBs (submesh AABBs = per-triangle ranges)
    p3 = pos / 1000.0
    mn, mx = p3.min(0), p3.max(0)
    cen, ext = (mn + mx) / 2, (mx - mn) / 2
    old = tree["m_LocalAABB"]
    for i, k in enumerate("xyz"):
        old["m_Extent"][k] = max(old["m_Extent"][k],
                                 abs(cen[i] - old["m_Center"][k]) + ext[i])
    for k, sm in enumerate(tree["m_SubMeshes"]):
        a, b = int(sum(counts[:k])), int(sum(counts[:k + 1]))
        if b <= a:
            sm["localAABB"] = {"m_Center": dict(old["m_Center"]),
                               "m_Extent": dict(old["m_Extent"])}
            continue
        sub = p3[Ti[a:b].reshape(-1)]
        smn, smx = sub.min(0), sub.max(0)
        sm["localAABB"] = {"m_Center": {kk: float((smn[i2] + smx[i2]) / 2)
                                        for i2, kk in enumerate("xyz")},
                           "m_Extent": {kk: float((smx[i2] - smn[i2]) / 2)
                                        for i2, kk in enumerate("xyz")}}
    bp = np.array([[[r["e%d%d" % (i, j)] for j in range(4)] for i in range(4)]
                   for r in tree["m_BindPose"]])
    hom = np.hstack([p3, np.ones((NV, 1))])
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
    print("WRITE> AABB centre %s extent %s ; %d bones widened" % (
        np.round(cen, 4), np.round(ext, 4), grown))

    # ---------------- blendshapes
    sh = tree["m_Shapes"]
    names = [c["name"] for c in sh["channels"]]
    assert names == BSN, "channel names/order changed"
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
    print("SHAPE> %d channels / %d delta verts (was %d) ; names identical" % (
        len(shapes_out), len(verts_out), old_n))

    mesh.save_typetree(tree)
    outdir = os.path.join(SK, "_out")
    os.makedirs(outdir, exist_ok=True)
    env.save(pack="original", out_path=outdir)
    prod = os.path.join(outdir, os.path.basename(wb))
    assert os.path.exists(prod), "save failed"
    shutil.copyfile(prod, OUT)
    print("SAVED> %s (%d B ; source %d)" % (OUT, os.path.getsize(OUT),
                                            os.path.getsize(SRC)))
    json.dump(dict(verts=NV, tris=NT, sub_counts=counts.tolist(), out=OUT,
                   size=os.path.getsize(OUT), shape_verts=len(verts_out),
                   bones_widened=grown, buffer=lay.size,
                   stride=[lay.stride[s] for s in range(len(lay.stride))]),
              open(os.path.join(SK, "s29_write.json"), "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()