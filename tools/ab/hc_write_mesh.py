# -*- coding: utf-8 -*-
"""Write a fitted Blender hair mesh into an existing HC hair bundle (replace one or more Meshes).

Usage: hc_write_mesh.py <in_bundle> <meshA,meshB,...> <fit_json> <out_bundle_path>
"""
import sys, os, json, struct, math, shutil, copy
import UnityPy

FMT_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4, 12: 4, 13: 4, 14: 4}

def align16(x):
    return (x + 15) & ~15

def layout(channels, n):
    nstream = 1 + max(c["stream"] for c in channels)
    strides = {}
    for s in range(nstream):
        strides[s] = sum(c["dimension"] * FMT_SIZE[c["format"]] for c in channels if c["stream"] == s and c["dimension"] > 0)
    offs, acc = {}, 0
    for s in range(nstream):
        offs[s] = acc
        acc = align16(acc + strides[s] * n)
    return offs, strides

def vsub(a, b): return (a[0]-b[0], a[1]-b[1], a[2]-b[2])
def vmul(a, k): return (a[0]*k, a[1]*k, a[2]*k)
def dot(a, b): return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]
def cross(a, b): return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
def norm(a):
    l = math.sqrt(dot(a, a))
    return (0.0, 0.0, 0.0) if l < 1e-12 else (a[0]/l, a[1]/l, a[2]/l)

def build_smr_maps(env):
    objs = {o.path_id: o for o in env.objects}
    go_name, tr_go = {}, {}
    for pid, o in objs.items():
        if o.type.name == "GameObject":
            go_name[pid] = o.read_typetree().get("m_Name")
        elif o.type.name == "Transform":
            tr_go[pid] = (o.read_typetree().get("m_GameObject") or {}).get("m_PathID")
    smr_by_mesh = {}
    for pid, o in objs.items():
        if o.type.name == "SkinnedMeshRenderer":
            t = o.read_typetree()
            mid = (t.get("m_Mesh") or {}).get("m_PathID")
            if mid is not None:
                smr_by_mesh[mid] = [go_name.get(tr_go.get((b or {}).get("m_PathID"))) for b in (t.get("m_Bones") or [])]
    return smr_by_mesh

def find_mesh(env, name):
    for o in env.objects:
        if o.type.name == "Mesh":
            t = o.read_typetree()
            if t.get("m_Name") == name:
                return o, t
    return None, None

def reset_renderer_transform(env, mesh_pid):
    """Zero the SkinnedMeshRenderer's own transform for a replaced mesh.

    The vanilla outline node carries a 90-degree local rotation that only made sense for the
    vanilla (already rotated) geometry. Once the outline borrows the main mesh's bindposes and
    our vertex data, that rotation has to go, otherwise the outline sits at a different pose.
    """
    go_by_transform = {}
    for o in env.objects:
        if o.type.name == "Transform":
            go_by_transform[(o.read_typetree().get("m_GameObject") or {}).get("m_PathID")] = o
    for o in env.objects:
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        if (t.get("m_Mesh") or {}).get("m_PathID") != mesh_pid:
            continue
        tr = go_by_transform.get((t.get("m_GameObject") or {}).get("m_PathID"))
        if tr is None:
            continue
        tt = tr.read_typetree()
        tt["m_LocalPosition"] = {"x": 0.0, "y": 0.0, "z": 0.0}
        tt["m_LocalRotation"] = {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}
        tt["m_LocalScale"] = {"x": 1.0, "y": 1.0, "z": 1.0}
        tr.save_typetree(tt)
        print("WRITE> reset transform of renderer for mesh", mesh_pid)

def replace_mesh(env, mesh_name, fit, tgt_bones, bindpose=None):
    target, tree = find_mesh(env, mesh_name)
    assert target is not None, "mesh not found: " + mesh_name
    # Outline meshes are sometimes authored in a rotated space: their m_BindPose carries a
    # 90-degree rotation that the main mesh doesn't have. Our vertices come from the main
    # mesh's space, so the outline has to borrow the main mesh's bindposes or it renders as
    # a giant rotated black copy (Unity applies the bindpose as part of skinning).
    if bindpose is not None and tree.get("m_BindPose") != bindpose:
        tree["m_BindPose"] = copy.deepcopy(bindpose)
        print("WRITE> %s: bindpose replaced with main mesh's (%d bones)" % (mesh_name, len(bindpose)))
    ch = tree["m_VertexData"]["m_Channels"]
    n = len(fit["positions"])
    offs, strides = layout(ch, n)
    tri = fit["triangles"]
    tris = [tuple(t) for t in tri] if isinstance(tri[0], (list, tuple)) else [tuple(tri[i:i+3]) for i in range(0, len(tri), 3)]
    print("WRITE>", mesh_name, "verts", n, "tris", len(tris), "layout", offs, strides)

    pos = [tuple(v) for v in fit["positions"]]
    uv = [tuple(v) for v in fit["uv0"]]
    # Some clothing meshes carry a second UV set (the glove templates do: channel 5 = UV1).
    # The vertex buffer is rebuilt from scratch here, so channel 5 has to come from
    # somewhere: fit["uv1"] when the exporter supplied it, otherwise the same UVs as uv0
    # (all-zero UV1 would make the cloth shader sample the corner texel).
    UV1 = [tuple(v) for v in fit["uv1"]] if fit.get("uv1") else uv

    if fit.get("normals"):
        # The exporter can supply welded-position normals; without them a UV seam whose
        # vertices are duplicated would render as a hard shading crease.
        nrm = [norm(tuple(x)) for x in fit["normals"]]
    else:
        nrm = [[0.0, 0.0, 0.0] for _ in range(n)]
    for a, b, c in ([] if fit.get("normals") else tris):
        fn = cross(vsub(pos[b], pos[a]), vsub(pos[c], pos[a]))
        for i in (a, b, c):
            nrm[i][0] += fn[0]; nrm[i][1] += fn[1]; nrm[i][2] += fn[2]
    nrm = [norm(tuple(x)) for x in nrm]

    tan = [[0.0, 0.0, 0.0] for _ in range(n)]
    for a, b, c in tris:
        x1, y1 = uv[b][0]-uv[a][0], uv[b][1]-uv[a][1]
        x2, y2 = uv[c][0]-uv[a][0], uv[c][1]-uv[a][1]
        det = x1*y2 - x2*y1
        if abs(det) < 1e-12:
            continue
        r = 1.0/det
        sdir = ((y2*(pos[b][0]-pos[a][0]) - y1*(pos[c][0]-pos[a][0]))*r,
                (y2*(pos[b][1]-pos[a][1]) - y1*(pos[c][1]-pos[a][1]))*r,
                (y2*(pos[b][2]-pos[a][2]) - y1*(pos[c][2]-pos[a][2]))*r)
        for i in (a, b, c):
            tan[i][0] += sdir[0]; tan[i][1] += sdir[1]; tan[i][2] += sdir[2]
    tang = []
    for i in range(n):
        nn = nrm[i]
        t = vsub(tan[i], vmul(nn, dot(nn, tan[i])))
        if dot(t, t) < 1e-12:
            t = (1.0, 0.0, 0.0) if abs(nn[0]) < 0.9 else (0.0, 1.0, 0.0)
            t = vsub(t, vmul(nn, dot(nn, t)))
        jt = norm(t)
        tang.append((jt[0], jt[1], jt[2], 1.0))

    bidx = {nm: i for i, nm in enumerate(tgt_bones) if nm}
    W = [0.0]*(n*4); I = [0]*n*4
    lost = 0
    for v, ws in enumerate(fit["weights4"]):
        k = 0
        for w, nm2 in ws:
            if nm2 in bidx and w > 0 and k < 4:
                W[v*4+k] = float(w); I[v*4+k] = bidx[nm2]; k += 1
        if k == 0:
            lost += 1
    if lost:
        print("WRITE> warning: %d verts lost all weights (bone set mismatch)" % lost)

    last = max(strides)
    buf = bytearray(offs[last] + strides[last]*n)
    # channel index -> source values; anything unlisted is written as zeros in its own format
    def chan_vals(idx, i):
        if idx == 0:  return pos[i]
        if idx == 5:  return UV1[i] if UV1 is not None else None
        if idx == 1:  return nrm[i]
        if idx == 2:  return tang[i]
        if idx == 4:  return uv[i]
        if idx == 3:  return (1.0, 1.0, 1.0, 1.0)   # vertex colour: white, not black (clothes multiply by it)
        if idx == 12: return (W[i*4], W[i*4+1], W[i*4+2], W[i*4+3])
        if idx == 13: return (I[i*4], I[i*4+1], I[i*4+2], I[i*4+3])
        return None
    for i in range(n):
        for idx, c in enumerate(ch):
            dim = c["dimension"]
            if dim == 0:
                continue
            p = offs[c["stream"]] + i*strides[c["stream"]] + c["offset"]
            vals = chan_vals(idx, i)
            if vals is None:
                vals = (0.0,)*dim
            fmt = c["format"]
            if fmt == 0:
                struct.pack_into("<%df" % dim, buf, p, *vals)
            elif fmt == 1:
                struct.pack_into("<%de" % dim, buf, p, *vals)
            elif fmt == 2:
                # UNorm8 xN (clothing vertex colour is Color32)
                struct.pack_into("<%dB" % dim, buf, p, *[max(0, min(255, int(round(float(v) * 255.0)))) for v in vals])
            elif fmt == 10:
                struct.pack_into("<%dI" % dim, buf, p, *vals)
            elif fmt == 11:
                # SInt32 blend indices (some community bundles use this instead of UInt32)
                struct.pack_into("<%di" % dim, buf, p, *[int(v) for v in vals])
            elif fmt == 8:
                struct.pack_into("<%dH" % dim, buf, p, *vals)
            else:
                sys.exit("%s: unsupported vertex format %s on channel %s" % (mesh_name, fmt, idx))

    xs = [p[0] for p in pos]; ys = [p[1] for p in pos]; zs = [p[2] for p in pos]
    aabb = {"m_Center": {"x": (min(xs)+max(xs))/2, "y": (min(ys)+max(ys))/2, "z": (min(zs)+max(zs))/2},
            "m_Extent": {"x": (max(xs)-min(xs))/2, "y": (max(ys)-min(ys))/2, "z": (max(zs)-min(zs))/2}}

    tree["m_VertexData"]["m_DataSize"] = bytes(buf)
    tree["m_VertexData"]["m_VertexCount"] = n
    tree["m_IndexBuffer"] = [b for t in tris for b in struct.pack("<3H", *t)]
    tree["m_SubMeshes"] = [{
        "firstByte": 0, "indexCount": len(tris)*3, "topology": 0, "baseVertex": 0,
        "firstVertex": 0, "vertexCount": n, "localAABB": aabb,
    }]
    tree["m_LocalAABB"] = aabb
    target.save_typetree(tree)
    print("WRITE> replaced", mesh_name, "datasize", len(buf), "aabb", [round(aabb["m_Center"][k],4) for k in "xyz"])
    if bindpose is not None:
        reset_renderer_transform(env, target.path_id)

def main():
    in_bundle, mesh_names, fit_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
    UV1 = None

    mesh_names = [m for m in mesh_names.split(",") if m]
    with open(fit_path, encoding="utf-8") as f:
        fit = json.load(f)
    UV1 = None

    if "--double-sided" in sys.argv:
        # HC hair material has _Cull = 2 (back faces culled). A single-sided card vanishes when
        # seen from its back, which reads as "the hair turns transparent" from some angles.
        # Duplicate every triangle with reversed winding and its own vertex copies, so both sides
        # are front faces with outward normals.
        tri0 = fit["triangles"]
        tris0 = [tuple(t) for t in tri0] if isinstance(tri0[0], (list, tuple)) else [tuple(tri0[i:i + 3]) for i in range(0, len(tri0), 3)]
        n0 = len(fit["positions"])
        fit["positions"] = list(fit["positions"]) + list(fit["positions"])
        fit["uv0"] = list(fit["uv0"]) + list(fit["uv0"])
        if "weights4" in fit:
            fit["weights4"] = list(fit["weights4"]) + list(fit["weights4"])
        fit["triangles"] = tris0 + [(c + n0, b + n0, a + n0) for a, b, c in tris0]
        print("WRITE> double-sided: %d verts, %d tris" % (2 * n0, len(fit["triangles"])))
    if "--uv1" in sys.argv and sys.argv[sys.argv.index("--uv1") + 1].startswith("islands"):
        import array
        tris0 = fit["triangles"]
        parent = list(range(len(fit["positions"])))
        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        def union(x, y):
            rx, ry = find(x), find(y)
            if rx != ry:
                parent[ry] = rx
        for t in tris0:
            union(t[0], t[1]); union(t[1], t[2])
        groups = {}
        for i in range(len(parent)):
            groups.setdefault(find(i), []).append(i)
        UV1 = [(0.5, 0.5)] * len(parent)
        for root, idxs in groups.items():
            ys = [fit["positions"][i][1] for i in idxs]
            lo, hi = min(ys), max(ys)
            span = hi - lo if hi - lo > 1e-9 else 1.0
            for i in idxs:
                UV1[i] = (0.5, (fit["positions"][i][1] - lo) / span)
        print("WRITE> uv1 islands", len(groups))

    env = UnityPy.load(in_bundle)
    smr_by_mesh = build_smr_maps(env)
    main_hashes = main_pose = None
    for mesh_name in mesh_names:
        target, tree = find_mesh(env, mesh_name)
        assert target is not None, "mesh not found: " + mesh_name
        pose = None
        hashes = tree.get("m_BoneNameHashes")
        if main_hashes is None:
            main_hashes, main_pose = hashes, tree.get("m_BindPose")
        elif hashes == main_hashes and tree.get("m_BindPose") != main_pose:
            pose = main_pose
        tgt_bones = smr_by_mesh.get(target.path_id) or fit["bones"]
        replace_mesh(env, mesh_name, fit, tgt_bones, pose)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmpdir = os.path.join("work", "hair", "_save")
    os.makedirs(tmpdir, exist_ok=True)
    env.save(pack="lz4", out_path=tmpdir)
    src = os.path.join(tmpdir, os.path.basename(in_bundle))
    shutil.copyfile(src, out_path)
    print("WRITE> saved", out_path, os.path.getsize(out_path))


if __name__ == "__main__":
    main()
