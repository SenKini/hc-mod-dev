# -*- coding: utf-8 -*-
"""Blender headless: export one garment object as a game-ready JSON
(vertices split by UV, triangles, per-triangle material id, material list,
connected components per material) and save every image used by its materials.

Run: blender -b work/src/garment_top.blend --python tools/cloth_src_export.py \
        -- <object> <out.json> <texdir>

Options (after the three positional arguments):
  --mats A,B          keep only the faces of these materials (a multi-material model
                      such as 花火1.0_mesh is sliced per part; the material list keeps
                      every slot so tri_mat still indexes the same names)
  --arm <object>      armature object, required by --straighten / --pose-chain
  --pose-chain PREFIX pose every bone whose name starts with PREFIX (a hair tail chain) so
                      each segment turns --pose-alpha of the way onto --pose-target; the mesh
                      is then exported from the evaluated (posed) result.  Repeatable.
  --pose-target X,Y,Z desired chain direction in world space (Blender: -Z is down)
  --pose-alpha F      0..1, how far each segment turns onto the target (default 0.75)
  --straighten A:B    rotate the geometry on B's side rigidly about head(B) so that
                      head(B)-head(A) becomes horizontal (the source T-pose may keep the
                      arms at an angle; HC's bind pose is horizontal, and the fit stage is
                      only allowed a similarity, so the pose has to be fixed here).
                      Repeatable, e.g. --straighten 右腕:右手首 --straighten 左腕:左手首.
                      The pivots are written to the JSON as "pivots" (per side, in the
                      straightened frame) so the aligner can anchor wrist to wrist.
"""
import json
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
opts, pos = {}, []
_i = 0
while _i < len(argv):
    a = argv[_i]
    if a.startswith("--"):
        key = a[2:]
        val = argv[_i + 1] if _i + 1 < len(argv) and not argv[_i + 1].startswith("--") else "1"
        opts.setdefault(key, []).append(val)
        _i += 2
    else:
        pos.append(a)
        _i += 1
if len(pos) < 3:
    raise SystemExit("usage: -- <object> <out.json> <texdir> [--mats A,B] [--arm OBJ] "
                     "[--straighten A:B ...]")
obj_name, out_path, tex_dir = pos[0], pos[1], pos[2]
os.makedirs(tex_dir, exist_ok=True)
keep_mats = None
for spec in opts.get("mats", []):
    keep_mats = {s.strip() for s in spec.split(",") if s.strip()}


def _horizontalize(arm_obj, upper, lower):
    """Rotate about head(lower) so that head(lower)-head(upper) becomes horizontal (+-x).
    Returns (pivot_world, rotation_matrix_3x3, side_sign, angle_deg)."""
    aw = arm_obj.matrix_world
    bones = arm_obj.data.bones
    pa = aw @ bones[upper].head_local
    pb = aw @ bones[lower].head_local
    u = (pb - pa)
    if u.length < 1e-9:
        raise SystemExit("straighten: %s and %s share a head, cannot derive a direction" % (upper, lower))
    u.normalize()
    tgt = Vector((1.0 if u.x >= 0 else -1.0, 0.0, 0.0))
    axis = u.cross(tgt)
    s, c = axis.length, max(-1.0, min(1.0, u.dot(tgt)))
    if s < 1e-9:
        return pb.copy(), Matrix.Identity(3), (1.0 if u.x >= 0 else -1.0), 0.0
    R = Matrix.Rotation(__import__("math").atan2(s, c), 3, axis.normalized())
    return pb.copy(), R, (1.0 if u.x >= 0 else -1.0), __import__("math").degrees(
        __import__("math").atan2(s, c))


obj = bpy.data.objects[obj_name]
mw = obj.matrix_world

# --- hair-tail posing -------------------------------------------------------
# A source hair tail is modelled in whatever pose the model came in (this one has the twin
# tails splayed out to the sides).  A game hair prefab sits on the head, so the pose has to
# be turned into a hanging one BEFORE the fit: the fit itself is only allowed a similarity,
# which cannot straighten a chain.
posed = False
if opts.get("pose-chain"):
    arm_obj = bpy.data.objects[opts["arm"][0]] if opts.get("arm") else None
    if arm_obj is None:
        raise SystemExit("--pose-chain needs --arm <armature object>")
    tgt_world = Vector([float(v) for v in opts.get("pose-target", ["0,0,-1"])[0].split(",")])
    alpha = float(opts.get("pose-alpha", ["0.75"])[0])
    aw = arm_obj.matrix_world
    aw3 = aw.to_3x3()

    def chain_bones(prefix):
        members = [b for b in arm_obj.pose.bones if b.name.startswith(prefix)]
        return members

    for prefix in opts["pose-chain"]:
        members = chain_bones(prefix)
        if not members:
            raise SystemExit("--pose-chain: no bone starts with %r" % prefix)
        names = {b.name for b in members}
        roots = [b for b in members if b.parent is None or b.parent.name not in names]
        if len(roots) != 1:
            raise SystemExit("--pose-chain %s: expected one root, got %s"
                             % (prefix, [b.name for b in roots]))
        order, stack = [], [roots[0]]
        while stack:
            b = stack.pop(0)
            order.append(b)
            stack.extend([c for c in b.children if c.name in names])
        tgt = (aw3.inverted() @ tgt_world)
        # mirror the sideways component for the left-side chain
        if roots[0].head.x < 0:
            tgt.x = -abs(tgt.x) if tgt_world.x >= 0 else abs(tgt.x)
        else:
            tgt.x = abs(tgt.x) if tgt_world.x >= 0 else -abs(tgt.x)
        tgt.normalize()
        print("CLOTHX> pose chain %-10s %d bones, target(%s) alpha %.2f"
              % (prefix, len(order), tuple(round(v, 3) for v in tgt), alpha))
        for pb in order:
            bpy.context.view_layer.update()
            cur = (pb.tail - pb.head).normalized()
            d = cur.lerp(tgt, alpha)
            if d.length < 1e-6:
                continue
            q = cur.rotation_difference(d.normalized())
            h = pb.head.copy()
            pb.matrix = Matrix.Translation(h) @ q.to_matrix().to_4x4() @ Matrix.Translation(-h) @ pb.matrix
        bpy.context.view_layer.update()
    posed = True

if posed:
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(obj.evaluated_get(dg))
else:
    me = obj.data.copy()
bm = bmesh.new()
bm.from_mesh(me)
bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
bm.to_mesh(me)
bm.free()

uv_layer = me.uv_layers.active.data if me.uv_layers else None

mat_names = [m.name if m else "<none>" for m in me.materials]
keep_idx = None
if keep_mats is not None:
    keep_idx = {i for i, n in enumerate(mat_names) if n in keep_mats}
    missing = keep_mats - set(mat_names)
    if missing:
        raise SystemExit("--mats: no such material %s (have %s)" % (sorted(missing), mat_names))

# rigid arm straightening: one rotation per side, about that side's lower-bone head
straight = []
if opts.get("straighten"):
    arm_obj = bpy.data.objects[opts["arm"][0]] if opts.get("arm") else None
    if arm_obj is None:
        raise SystemExit("--straighten needs --arm <armature object>")
    for spec in opts["straighten"]:
        upper, _, lower = spec.partition(":")
        pivot, R, side, ang = _horizontalize(arm_obj, upper, lower)
        straight.append({"upper": upper, "lower": lower, "pivot": pivot, "R": R,
                         "side": side, "angle": ang})
        print("CLOTHX> straighten %s:%s  angle %.2f deg about %s"
              % (upper, lower, ang, tuple(round(v, 4) for v in pivot)))


def _dump_bones(specs):
    """{bone name: {head:[x,y,z], tail:[x,y,z]}} in the exported (straightened) frame."""
    out = {}
    if not specs:
        return out
    names = [n.strip() for spec in specs for n in spec.split(",") if n.strip()]
    arm_obj = bpy.data.objects[opts["arm"][0]] if opts.get("arm") else None
    if arm_obj is None:
        print("CLOTHX> --dump-bones ignored: no --arm")
        return out
    aw = arm_obj.matrix_world
    for n in names:
        b = arm_obj.data.bones.get(n)
        if b is None:
            print("CLOTHX> --dump-bones: no bone %s" % n)
            continue
        h = place(aw @ b.head_local)
        t = place(aw @ b.tail_local)
        out[n] = {"head": [h.x, h.y, h.z], "tail": [t.x, t.y, t.z], "side": 1.0 if h.x >= 0 else -1.0}
    print("CLOTHX> dumped %d/%d bones" % (len(out), len(names)))
    return out


def place(p):
    """world position -> exported position (after arm straightening)."""
    for st in straight:
        if (p.x >= 0) == (st["side"] > 0):
            q = st["R"] @ (p - st["pivot"]) + st["pivot"]
            return q
    return p


verts, uvs, tris, tri_mat = [], [], [], []
vmap = {}
for poly in me.polygons:
    if keep_idx is not None and poly.material_index not in keep_idx:
        continue
    tri = []
    for li in poly.loop_indices:
        loop = me.loops[li]
        vi = loop.vertex_index
        uv = tuple(uv_layer[li].uv) if uv_layer else (0.0, 0.0)
        key = (vi, round(uv[0], 6), round(uv[1], 6))
        idx = vmap.get(key)
        if idx is None:
            idx = len(verts)
            vmap[key] = idx
            p = place(mw @ me.vertices[vi].co)
            verts.append([p.x, p.y, p.z])
            uvs.append([uv[0], uv[1]])
        tri.append(idx)
    tris.append(tri)
    tri_mat.append(poly.material_index)


# image per material: follow the Principled BSDF base color chain
def image_of(mat):
    if mat is None or not mat.use_nodes:
        return None
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.image is not None:
            return node.image
    return None


tex_info = []
used_images = []
for i, mat in enumerate(me.materials):
    img = image_of(mat)
    entry = {"index": i, "material": mat.name if mat else None, "image": None, "file": None}
    if img is not None:
        entry["image"] = img.name
        entry["size"] = list(img.size)
        if img.name not in [u["name"] for u in used_images]:
            fn = "tex_%02d.png" % (len(used_images))
            path = os.path.join(tex_dir, fn)
            try:
                img_copy = img.copy()
                img_copy.filepath_raw = os.path.abspath(path)
                img_copy.file_format = "PNG"
                img_copy.save()
            except Exception:
                import shutil
                srcp = bpy.path.abspath(img.filepath)
                if not os.path.isfile(srcp):
                    raise
                shutil.copyfile(srcp, path)
            used_images.append({"name": img.name, "file": fn, "size": list(img.size)})
        entry["file"] = [u["file"] for u in used_images if u["name"] == img.name][0]
    tex_info.append(entry)

# connected components per material (union over triangles of the same material)
parent = list(range(len(verts)))


def find(a):
    while parent[a] != a:
        parent[a] = parent[parent[a]]
        a = parent[a]
    return a


def union(a, b):
    ra, rb = find(a), find(b)
    if ra != rb:
        parent[rb] = ra


for t, mi in zip(tris, tri_mat):
    union(t[0], t[1])
    union(t[1], t[2])

comp_of = {}
comps = []
for vi in range(len(verts)):
    r = find(vi)
    if r not in comp_of:
        comp_of[r] = len(comps)
        comps.append({"mat": None, "verts": []})
    idx = comp_of[r]
    comps[idx]["verts"].append(vi)
vert_comp = [comp_of[find(vi)] for vi in range(len(verts))]

# material of each component = material of its first triangle
for t, mi in zip(tris, tri_mat):
    ci = vert_comp[t[0]]
    comps[ci]["mat"] = int(mi)

data = {
    "object": obj_name,
    "materials": mat_names,
    "textures": tex_info,
    "used_images": used_images,
    "verts": verts,
    "uv": uvs,
    "tris": tris,
    "tri_mat": tri_mat,
    "verts_per_comp": [len(c["verts"]) for c in comps],
    "comp_mat": [c["mat"] for c in comps],
    "vert_comp": vert_comp,
    "bones": _dump_bones(opts.get("dump-bones", [])),
    "pivots": [{"upper": st["upper"], "lower": st["lower"],
                "pos": [st["pivot"].x, st["pivot"].y, st["pivot"].z],
                "side": st["side"], "angle_deg": st["angle"]} for st in straight],
}
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(data, f)

print("CLOTHX> %s verts=%d tris=%d mats=%d components=%d images=%d -> %s"
      % (obj_name, len(verts), len(tris), len(mat_names), len(comps), len(used_images), out_path))
for i, c in enumerate(comps):
    print("CLOTHX>   comp %-2d mat=%-10s verts=%d" % (i, mat_names[c["mat"]] if c["mat"] is not None else "?", len(c["verts"])))
for t in tex_info:
    print("CLOTHX>   mat %-10s image=%s file=%s" % (t["material"], t["image"], t["file"]))
