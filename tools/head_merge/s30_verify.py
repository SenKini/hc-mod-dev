# -*- coding: utf-8 -*-
# [archived] read back hanabi_head01_neck.unity3d and assert everything (38 checks).
# inputs : neck/hanabi_head01_neck.unity3d, neck/final_mesh.npz, neck/n3_diag.npz,
#          dist/Sparkle_Head/.../hanabi_head01.unity3d (baseline for the 325 untouched objects)
# checks : 3503 v / 5322 tri / 53 morph / 42 bones / weight sum / seam ring<->collar 0.0163 mm /
#          boundary-edge delta +8 / no new degenerates.
"""s30: read back neck/hanabi_head01_neck.unity3d and assert everything."""
import hashlib
import json
import os

import numpy as np
import UnityPy
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

ROOT = r"C:/Users/SenKini/文件/pi_workspace/game-mod-dev"
SK = os.path.join(ROOT, "out/scratch/kks_head/neck")
BASE = os.path.join(ROOT, "dist/Sparkle_Head/abdata/chara/MOD/hanabi/hanabi_head01.unity3d")
NEW = os.path.join(SK, "hanabi_head01_neck.unity3d")
FMT = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4,
       11: 4, 12: 4, 13: 4}
NP = {0: "<f4", 1: "<f2", 2: "<u1", 3: "<i1", 4: "<u2", 5: "<i2",
      6: "<u1", 7: "<i1", 8: "<u2", 9: "<i2", 10: "<u4", 11: "<i4",
      12: "<f4", 13: "<f4"}
F = np.load(os.path.join(SK, "final_mesh.npz"), allow_pickle=True)
d3 = np.load(os.path.join(SK, "n3_diag.npz"), allow_pickle=True)
TT = d3["T"]
fails = []


def ck(name, ok, extra=""):
    print("  [%s] %s %s" % ("OK " if ok else "FAIL", name, extra))
    if not ok:
        fails.append(name)


def lay(ch, n):
    ns = 1 + max(c["stream"] for c in ch)
    stride = {s: sum(c["dimension"] * FMT[c["format"]] for c in ch
                     if c["stream"] == s and c["dimension"] > 0) for s in range(ns)}
    off, acc = {}, 0
    for s in range(ns):
        off[s] = acc
        acc = (acc + stride[s] * n + 15) & ~15
    return off, stride, acc


def rd(buf, ch, off, stride, idx, n, dim):
    c = ch[idx]
    p = off[c["stream"]] + c["offset"]
    st = stride[c["stream"]]
    dt = np.dtype(NP[c["format"]])
    out = np.empty((n, dim), dtype=np.float64 if dt.kind == "f" else np.int64)
    for i in range(n):
        out[i] = np.frombuffer(bytes(buf[p + i * st:p + i * st + dim * dt.itemsize]),
                               dtype=dt)
    return out


def objects(path):
    env = UnityPy.load(path)
    ids = {}
    for o in env.objects:
        ids[o.path_id] = (o.type.name, hashlib.sha256(bytes(o.get_raw_data())).hexdigest())
    return env, ids


print("== bundle compare")
env, ids_new = objects(NEW)
_, ids_base = objects(BASE)
ck("object count", len(ids_new) == len(ids_base) == 326, "%d vs %d" % (len(ids_new),
                                                                       len(ids_base)))
missing = set(ids_base) - set(ids_new)
extra = set(ids_new) - set(ids_base)
changed = [k for k in ids_base if k in ids_new and ids_base[k][1] != ids_new[k][1]]
ck("no missing/extra", not missing and not extra, "%s %s" % (missing, extra))
ck("changed objects == 1", len(changed) == 1, str(changed))

mesh = tree = None
for o in env.objects:
    if o.type.name == "Mesh":
        t = o.read_typetree()
        if t.get("m_Name") == "cf_O_face":
            mesh, tree = o, t
vd = tree["m_VertexData"]
n = vd["m_VertexCount"]
buf = bytearray(vd["m_DataSize"])
off, stride, size = lay(vd["m_Channels"], n)
ib = np.frombuffer(bytes(tree["m_IndexBuffer"]),
                   dtype="<u4" if tree.get("m_IndexFormat") == 1 else "<u2").astype(np.int64)
P = rd(buf, vd["m_Channels"], off, stride, 0, n, 3) * 1000.0
N = rd(buf, vd["m_Channels"], off, stride, 1, n, 3)
UV = rd(buf, vd["m_Channels"], off, stride, 4, n, 2)
W = rd(buf, vd["m_Channels"], off, stride, 12, n, 4)
I = rd(buf, vd["m_Channels"], off, stride, 13, n, 4)
print("\n== mesh")
ck("vertex count", n == 3503, str(n))
ck("index format u32", tree.get("m_IndexFormat") == 1)
ck("triangles", len(ib) // 3 == 5322, str(len(ib) // 3))
ck("buffer size", len(buf) == 406368, str(len(buf)))
ck("pos max err", np.abs(P - F["pos"]).max() < 5e-4,
   "%.3e mm" % np.abs(P - F["pos"]).max())
ck("normal max err", np.abs(N - F["nrm"]).max() < 1e-5,
   "%.3e" % np.abs(N - F["nrm"]).max())
ck("uv max err", np.abs(UV - F["uv"]).max() < 1e-6, "%.3e" % np.abs(UV - F["uv"]).max())
ck("weights max err", np.abs(W - F["wval"]).max() < 1e-6,
   "%.3e" % np.abs(W - F["wval"]).max())
ck("bone idx equal", bool((I.astype(np.int64) == F["widx"]).all()))
ck("wsum==1", np.abs(W.sum(1) - 1).max() < 1e-5, "%.2e" % np.abs(W.sum(1) - 1).max())
ck("bone idx <= 41", I.max() <= 41, str(I.max()))
ck("normal unit", np.abs(np.linalg.norm(N, axis=1) - 1).max() < 1e-4,
   "%.2e" % np.abs(np.linalg.norm(N, axis=1) - 1).max())

Tv = ib.reshape(-1, 3)
tot = sum(sm["indexCount"] for sm in tree["m_SubMeshes"])
ck("submesh indexCount sum", tot == len(ib), "%d vs %d" % (tot, len(ib)))
counts = [sm["indexCount"] // 3 for sm in tree["m_SubMeshes"]]
ck("submesh tri counts", counts == [0, 3222, 442, 168, 152, 324, 558, 216, 200, 40],
   str(counts))
# submesh ranges must be contiguous and match firstByte
ok = True
acc = 0
for sm in tree["m_SubMeshes"]:
    if sm["firstByte"] != acc * 4:
        ok = False
    acc += sm["indexCount"]
ck("submesh firstByte contiguous", ok)

# ---- skeleton / morph / smr
ck("bindpose 42", len(tree["m_BindPose"]) == 42)
ck("bone hashes 42", len(tree["m_BoneNameHashes"]) == 42)
ck("BonesAABB 42", len(tree["m_BonesAABB"]) == 42)
sh = tree["m_Shapes"]
names = [c["name"] for c in sh["channels"]]
ck("53 morph channels", len(names) == 53, str(len(names)))
ck("morph names/order", names == [str(x) for x in F["bs_names"]])
ck("morph shapes 53", len(sh["shapes"]) == 53)
ck("morph delta verts", len(sh["vertices"]) == 51523, str(len(sh["vertices"])))
ck("shape hasNormals 0", not any(s["hasNormals"] or s["hasTangents"] for s in sh["shapes"]))

# ---- seam / water tightness
ring_all = F["ring_all"].astype(np.int64)
collar = d3["body_ring"] - TT
ds, _ = cKDTree(collar).query(P[ring_all])
ds2, _ = cKDTree(P[ring_all]).query(collar)
print("\n== seam (head opening vs body collar, head-local mm)")
ck("ring -> collar max", ds.max() < 0.05, "p50 %.2f max %.4f mm" % (
    np.percentile(ds, 50), ds.max()))
ck("collar -> ring max", ds2.max() < 0.05, "p50 %.4f max %.4f mm" % (
    np.percentile(ds2, 50), ds2.max()))
ck("neck ring is 24 verts", len(ring_all) == 24)

print("\n== weights at the neck")
fn = F["widx"][:, 0] == 13
ck("Faceneck on 24 ring verts", bool(((F["widx"][ring_all, 0] == 13) &
                                     (F["widx"][ring_all, 1] == 29)).all()))
ck("Faceneck full-1 verts == 24", int(((F["widx"][:, 0] == 13) &
                                     (F["wval"][:, 0] > 0.999)).sum()) == 24,
   str(int(((F["widx"][:, 0] == 13) & (F["wval"][:, 0] > 0.999)).sum())))
w_fn = np.where(F["widx"][:, 0] == 13, F["wval"][:, 0], 0.0)
ck("Faceneck max weight", w_fn.max() == 1.0, "%.3f on %d verts >0.01" % (
    w_fn.max(), int((w_fn > 0.01).sum())))

print("\n== geometry checks")
def boundary(P_, T_):
    tr = cKDTree(P_)
    prq = tr.query_pairs(1e-3, output_type="ndarray")
    g = coo_matrix((np.ones(len(prq)), (prq[:, 0], prq[:, 1])),
                   shape=(len(P_), len(P_)))
    _, lab = connected_components(g, directed=False)
    Tw = lab[T_]
    good = (Tw[:, 0] != Tw[:, 1]) & (Tw[:, 1] != Tw[:, 2]) & (Tw[:, 0] != Tw[:, 2])
    Tw = Tw[good]
    E = np.sort(np.vstack([Tw[:, [0, 1]], Tw[:, [1, 2]], Tw[:, [2, 0]]]), 1)
    uq, cnt = np.unique(E, axis=0, return_counts=True)
    bnd = uq[cnt == 1]
    adj = {}
    for a, b in bnd:
        adj.setdefault(int(a), set()).add(int(b))
        adj.setdefault(int(b), set()).add(int(a))
    seen, L = set(), []
    for v in sorted(adj):
        if v in seen:
            continue
        st, comp = [v], []
        seen.add(v)
        while st:
            x = st.pop()
            comp.append(x)
            for y in adj[x]:
                if y not in seen:
                    seen.add(y)
                    st.append(y)
        L.append(comp)
    return bnd, L, Tw


bnd, L, Tw = boundary(P, Tv.astype(np.int64))
ck("boundary edges == 1066", len(bnd) == 1066, str(len(bnd)))
ck("boundary loops == 30", len(L) == 30, str(len(L)))
ck("neck loop is 24", any(len(l) == 24 for l in L))


def triq(P_, T_):
    a_ = 0.5 * np.linalg.norm(np.cross(P_[T_[:, 1]] - P_[T_[:, 0]],
                                        P_[T_[:, 2]] - P_[T_[:, 0]]), axis=1)
    e_ = np.stack([np.linalg.norm(P_[T_[:, 1]] - P_[T_[:, 0]], axis=1),
                   np.linalg.norm(P_[T_[:, 2]] - P_[T_[:, 1]], axis=1),
                   np.linalg.norm(P_[T_[:, 0]] - P_[T_[:, 2]], axis=1)], 1)
    q_ = 4 * np.sqrt(3) * a_ / np.maximum((e_ * e_).sum(1), 1e-9)
    return a_, q_


ar, q = triq(P, Tv)
# baseline for a fair comparison
envb = UnityPy.load(BASE)
for o in envb.objects:
    if o.type.name == "Mesh":
        tb = o.read_typetree()
        if tb.get("m_Name") == "cf_O_face":
            vdb = tb["m_VertexData"]
            offb, strideb, _ = lay(vdb["m_Channels"], vdb["m_VertexCount"])
            Pb = rd(bytearray(vdb["m_DataSize"]), vdb["m_Channels"], offb, strideb, 0,
                    vdb["m_VertexCount"], 3) * 1000.0
            ibb = np.frombuffer(bytes(tb["m_IndexBuffer"]), dtype="<u4").astype(
                np.int64).reshape(-1, 3)
            ar0, q0 = triq(Pb, ibb)
            break
new_bad = int((ar < 1e-3).sum())
base_bad = int((ar0 < 1e-3).sum())
ck("no new degenerate tri", new_bad <= base_bad,
   "base %d (%.5f mm2) -> new %d (%.5f mm2)" % (base_bad, ar0.min(), new_bad, ar.min()))
ck("no quality regression", q.min() >= q0.min() - 1e-9,
   "base p05 %.3f min %.3f -> new p05 %.3f min %.3f" % (
       np.percentile(q0, 5), q0.min(), np.percentile(q, 5), q.min()))
ck("8 new triangles ok", (ar[5314:] > 1.0).all(), "min %.3f mm2 / q min %.3f" % (
    ar[5314:].min(), q[5314:].min()))
ck("all verts used", len(np.unique(Tv)) == 3503, str(len(np.unique(Tv))))
print("\nnon-manifold triangles removed by the weld: %d (base 5314 -> 5225 was 89)" % (
    len(Tv) - len(Tw)))

sha = hashlib.sha256(open(NEW, "rb").read()).hexdigest()
print("\n=%s" % ("ALL OK" if not fails else "FAILURES: %s" % fails))
print("bundle %s (%d B) sha256 %s" % (NEW, os.path.getsize(NEW), sha.upper()))
json.dump(dict(sha256=sha.upper(), size=os.path.getsize(NEW), verts=int(n),
               tris=int(len(Tv)), fails=fails,
               seam_ring_to_collar_max=float(ds.max()),
               seam_collar_to_ring_max=float(ds2.max()),
               boundary_edges=int(len(bnd)), loops=int(len(L)),
               tri_q_min=float(q.min()), tri_q_p05=float(np.percentile(q, 5)),
               tri_area_min=float(ar.min()),
               pos_err=float(np.abs(P - F["pos"]).max()),
               nrm_err=float(np.abs(N - F["nrm"]).max()),
               uv_err=float(np.abs(UV - F["uv"]).max()),
               w_err=float(np.abs(W - F["wval"]).max()),
               wsum_err=float(np.abs(W.sum(1) - 1).max()),
               changed_objects=changed, sub_counts=counts),
          open(os.path.join(SK, "s30_verify.json"), "w", encoding="utf-8"), indent=1)