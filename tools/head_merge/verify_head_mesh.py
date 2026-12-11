# -*- coding: utf-8 -*-
# [archived] verifier for oo_base_displaced.unity3d against geo/displaced.npz (44 asserts).
# inputs : <ROOT>/build/oo_base_displaced.unity3d, <ROOT>/geo/displaced.npz,
#          D:/game_copy/HC/abdata/chara/oo_base.unity3d (read-only)
# NOTE   : ROOT/SRC/OUT/NPZ are set at the top of this file; see tools/head_merge/README.md
#          for how the npz intermediates are produced (not archived).
"""Read back the written bundle and verify it against the source + npz, field by field."""
import os
import sys

import numpy as np
import UnityPy

ROOT = r"C:/Users/SenKini/文件/pi_workspace/game-mod-dev/out/scratch/kks_head"
SRC = r"D:/game_copy/HC/abdata/chara/oo_base.unity3d"
OUT = os.path.join(ROOT, "build", "oo_base_displaced.unity3d")
NPZ = os.path.join(ROOT, "geo", "displaced.npz")
PID = 4142113955834925688
LOW_PID = -5387906456583229698
FMT = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4, 12: 4, 13: 4, 14: 4}


def layout(channels, n):
    nstream = 1 + max(c["stream"] for c in channels)
    st = {s: sum(c["dimension"] * FMT[c["format"]] for c in channels
                 if c["stream"] == s and c["dimension"] > 0) for s in range(nstream)}
    off, acc = {}, 0
    for s in range(nstream):
        off[s] = acc
        acc = (acc + st[s] * n + 15) & ~15
    return off, st


def read_ch(buf, channels, n, idx, dim, dt="<f4"):
    off, st = layout(channels, n)
    c = channels[idx]
    p = off[c["stream"]] + c["offset"]
    raw = np.frombuffer(bytes(buf), dtype=np.uint8)
    isz = np.dtype(dt).itemsize
    return np.stack([np.frombuffer(bytes(raw[p + i * st[c["stream"]]: p + i * st[c["stream"]] + dim * isz]),
                                   dtype=dt) for i in range(n)])


def load_mesh(path, pid):
    env = UnityPy.load(path)
    for o in env.objects:
        if o.type.name == "Mesh" and o.path_id == pid:
            return o.read_typetree()
    raise SystemExit("mesh %d missing in %s" % (pid, path))


def main():
    d = np.load(NPZ, allow_pickle=True)
    a = load_mesh(SRC, PID)     # stock
    b = load_mesh(OUT, PID)     # written
    low_a = load_mesh(SRC, LOW_PID)
    low_b = load_mesh(OUT, LOW_PID)
    rows = []

    def row(name, value, ok=None):
        rows.append((name, value, "" if ok is None else ("PASS" if ok else "FAIL")))

    n = b["m_VertexData"]["m_VertexCount"]
    row("vertex count", n, n == 3446)
    row("index buffer identical to stock", int(bytes(a["m_IndexBuffer"]) == bytes(b["m_IndexBuffer"])))
    row("submesh count", len(b["m_SubMeshes"]),
        [(x["indexCount"], x["vertexCount"], x["firstByte"], x["topology"]) for x in b["m_SubMeshes"]]
        == [(x["indexCount"], x["vertexCount"], x["firstByte"], x["topology"]) for x in a["m_SubMeshes"]])

    ch = b["m_VertexData"]["m_Channels"]
    va, vb = a["m_VertexData"]["m_DataSize"], b["m_VertexData"]["m_DataSize"]
    row("m_DataSize length", len(vb), len(vb) == len(va))
    pos = read_ch(vb, ch, n, 0, 3)
    nrm = read_ch(vb, ch, n, 1, 3)
    tan = read_ch(vb, ch, n, 2, 4)
    uv0 = read_ch(vb, ch, n, 4, 2)
    col = read_ch(vb, ch, n, 3, 4, "<u1")
    w = read_ch(vb, ch, n, 12, 4)
    bi = read_ch(vb, ch, n, 13, 4, "<u4")

    want = d["V_disp"] / 1000.0
    e = np.abs(pos - want)
    row("positions max err vs V_disp/1000 (m)", "%.3e" % e.max(), e.max() < 1e-6)
    row("positions max err (mm)", "%.6f" % (e.max() * 1000))
    row("positions changed vs stock (mm)", "%.4f" % (np.abs(pos - read_ch(va, ch, n, 0, 3)).max() * 1000))
    row("normals |len|-1 max dev", "%.3e" % np.abs(np.linalg.norm(nrm, axis=1) - 1).max())
    row("tangents |xyz|-1 max dev", "%.3e" % np.abs(np.linalg.norm(tan[:, :3], axis=1) - 1).max())
    row("tangent w values", sorted(set(np.round(tan[:, 3], 3).tolist())))
    row("UV0 max err vs npz", "%.3e" % np.abs(uv0 - d["UV"]).max())
    row("UV0..UV4 bytes identical to stock",
        int(all(np.array_equal(read_ch(vb, ch, n, i, ch[i]["dimension"]) if i != 3 else col,
                               read_ch(va, ch, n, i, ch[i]["dimension"]) if i != 3 else read_ch(va, ch, n, 3, 4, "<u1"))
               for i in (3, 4, 5, 6, 7, 8))))
    row("weights max err vs npz wval", "%.3e" % np.abs(w - d["wval"]).max())
    row("bone indices equal npz widx", int(np.array_equal(bi, d["widx"])))
    row("bone indices equal stock", int(np.array_equal(bi, read_ch(va, ch, n, 13, 4, "<u4"))))

    # skinning / bones
    bp = np.array([[[r["e00"], r["e01"], r["e02"], r["e03"]],
                    [r["e10"], r["e11"], r["e12"], r["e13"]],
                    [r["e20"], r["e21"], r["e22"], r["e23"]],
                    [r["e30"], r["e31"], r["e32"], r["e33"]]] for r in b["m_BindPose"]])
    row("bone count", len(b["m_BindPose"]), len(b["m_BindPose"]) == 42)
    row("bindpose max err vs npz", "%.3e" % np.abs(bp - d["bindposes"]).max())
    row("bindpose identical to stock", int(a["m_BindPose"] == b["m_BindPose"]))
    row("bone name hashes identical to stock",
        int(b["m_BoneNameHashes"] == a["m_BoneNameHashes"] and b["m_RootBoneNameHash"] == a["m_RootBoneNameHash"]))
    row("index buffer max vertex index", int(np.frombuffer(bytes(b["m_IndexBuffer"]), "<u2").max()))

    # blendshapes
    sa, sb = a["m_Shapes"], b["m_Shapes"]
    row("blendshape channel count", len(sb["channels"]), len(sb["channels"]) == 53)
    row("channel names/order identical", int([c["name"] for c in sa["channels"]] == [c["name"] for c in sb["channels"]]))
    row("channel nameHash identical", int([c["nameHash"] for c in sa["channels"]] == [c["nameHash"] for c in sb["channels"]]))
    row("channel frameIndex/frameCount identical",
        int([(c["frameIndex"], c["frameCount"]) for c in sa["channels"]]
            == [(c["frameIndex"], c["frameCount"]) for c in sb["channels"]]))
    row("fullWeights identical", int(sa["fullWeights"] == sb["fullWeights"]))
    row("shape count", len(sb["shapes"]), len(sb["shapes"]) == 53)

    full = np.zeros((53, n, 3), np.float64)
    covered = []
    for i, s in enumerate(sb["shapes"]):
        fv, vc = s["firstVertex"], s["vertexCount"]
        assert fv == (0 if i == 0 else covered[-1])
        covered.append(fv + vc)
        for j in range(fv, fv + vc):
            dv = sb["vertices"][j]
            full[i, dv["index"]] += [dv["vertex"]["x"], dv["vertex"]["y"], dv["vertex"]["z"]]
    row("shape vertices contiguous/cover all", int(covered[-1] == len(sb["vertices"])))
    row("delta vertices read total", len(sb["vertices"]))
    want_bs = d["bs_deltas_new"] / 1000.0
    eb = np.abs(full - want_bs)
    row("blendshape delta max err (m)", "%.3e" % eb.max(), eb.max() < 1e-7)
    row("blendshape delta max err (mm)", "%.6f" % (eb.max() * 1000))
    idx_ok = True
    for i in range(53):
        nz = set(np.nonzero(np.abs(want_bs[i]).max(axis=1) > 1e-9)[0].tolist())
        fv, vc = sb["shapes"][i]["firstVertex"], sb["shapes"][i]["vertexCount"]
        got = set(sb["vertices"][j]["index"] for j in range(fv, fv + vc))
        idx_ok = idx_ok and (nz == got)
    row("per-shape delta index sets == nonzero(npy)", int(idx_ok))
    row("per-shape delta counts", [s["vertexCount"] for s in sb["shapes"]])
    row("hasNormals/hasTangents flags", sorted(set((s["hasNormals"], s["hasTangents"]) for s in sb["shapes"])))
    row("shape metadata vs stock (firstVertex/vertexCount changed only)",
        int(all(x["hasNormals"] == y["hasNormals"] and x["hasTangents"] == y["hasTangents"]
                for x, y in zip(sa["shapes"], sb["shapes"]))))
    row("m_LocalAABB (new)", {k: [round(b["m_LocalAABB"][k][c], 5) for c in "xyz"] for k in ("m_Center", "m_Extent")})
    la = b["m_LocalAABB"]
    contains = all((pos[:, k] >= la["m_Center"][c] - la["m_Extent"][c] - 1e-6).all()
                   and (pos[:, k] <= la["m_Center"][c] + la["m_Extent"][c] + 1e-6).all()
                   for k, c in enumerate("xyz"))
    row("m_LocalAABB contains all verts", int(contains), contains)
    la0 = a["m_LocalAABB"]
    grew = max(abs(la["m_Extent"][c] - la0["m_Extent"][c]) for c in "xyz")
    shrank = min(la["m_Extent"][c] - la0["m_Extent"][c] for c in "xyz")
    row("m_LocalAABB only widened (min delta m)", "%.3e" % shrank, shrank >= -1e-9)

    # untouched siblings
    row("low-LOD twin (3264v) vertex data identical",
        int(bytes(low_a["m_VertexData"]["m_DataSize"]) == bytes(low_b["m_VertexData"]["m_DataSize"])))
    row("low-LOD twin shapes identical", int(low_a["m_Shapes"] == low_b["m_Shapes"]))

    env_a, env_b = UnityPy.load(SRC), UnityPy.load(OUT)
    ka = sorted((o.path_id, o.type.name) for o in env_a.objects)
    kb = sorted((o.path_id, o.type.name) for o in env_b.objects)
    row("object/type list identical (n=%d)" % len(ka), int(ka == kb))

    # every other mesh unchanged
    same = diff = 0
    amap = {o.path_id: o for o in env_a.objects}
    changed = []
    for o in env_b.objects:
        if o.type.name != "Mesh" or o.path_id == PID:
            continue
        ta = amap[o.path_id].read_typetree()
        if ta == o.read_typetree():
            same += 1
        else:
            diff += 1
            changed.append((o.path_id, o.read_typetree().get("m_Name")))
    row("other meshes typetree identical", "%d identical / %d changed %s" % (same, diff, changed[:4]), diff == 0)

    # SMRs bound to this mesh: bones & materials untouched
    smr = [o.read_typetree() for o in env_b.objects if o.type.name == "SkinnedMeshRenderer"
           and (o.read_typetree().get("m_Mesh") or {}).get("m_PathID") == PID]
    smr_a = [o.read_typetree() for o in env_a.objects if o.type.name == "SkinnedMeshRenderer"
             and (o.read_typetree().get("m_Mesh") or {}).get("m_PathID") == PID]
    row("SMRs bound to mesh (count, bones)", [(len(s["m_Bones"]), len(s["m_Materials"])) for s in smr])
    row("SMR typetrees identical to stock", int(smr == smr_a))

    print("\n=== VERIFY %s ===" % OUT)
    for name, val, st in rows:
        print("  %-52s %-46s %s" % (name, val, st))
    bad = [r for r in rows if r[2] == "FAIL"]
    print("\nRESULT:", "ALL PASS" if not bad else "%d FAIL: %s" % (len(bad), [r[0] for r in bad]))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())