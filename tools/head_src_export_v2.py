"""Export the source head mesh (Blender) to npz for the head pipeline.
Uses the depsgraph-evaluated mesh so UVs and shape keys are populated.
Contents (all in Blender world coordinates, metres):
  V            (N,3) float64  vertex positions (basis/rest)
  UV           (N,2) float64  UVMap
  T            (M,3) int32    triangles (polygon triangulated fan; material split via TM)
  TM           (M,)  int32    material index per triangle
  mats         (K,)  str      material names
  vmat         (N,)  int32    material index of the first triangle using each vertex (-1 none)
  shapes       (S,)  str      shape key names
  D            (S,N,3) float32  vertex deltas of each shape key (relative to basis)
  wnames       (G,)  str      vertex group names that carry weight
  widx         (N,4) int32    top-4 weight indices into wnames (-1 pad)
  wval         (N,4) float32  weights
"""
import bpy
import numpy as np
import sys

obj_name = "花火1.0_头"
out = sys.argv[sys.argv.index("--") + 1]

ob = bpy.data.objects[obj_name]
# Use evaluated object to force modifiers + shape keys to populate.
dg = bpy.context.evaluated_depsgraph_get()
oe = ob.evaluated_get(dg)
me = oe.to_mesh()
mw = oe.matrix_world
N = len(me.vertices)
V = np.empty((N, 3), np.float64)
for i, v in enumerate(me.vertices):
    V[i] = mw @ v.co

uv = np.zeros((N, 2), np.float64)
active = me.uv_layers.active
if active is not None and len(active.data) == len(me.loops):
    seen = np.zeros(N, bool)
    for poly in me.polygons:
        for li in poly.loop_indices:
            vi = me.loops[li].vertex_index
            if not seen[vi]:
                uv[vi] = active.data[li].uv
                seen[vi] = True
else:
    for layer in me.uv_layers:
        if len(layer.data) == len(me.loops):
            seen = np.zeros(N, bool)
            for poly in me.polygons:
                for li in poly.loop_indices:
                    vi = me.loops[li].vertex_index
                    if not seen[vi]:
                        uv[vi] = layer.data[li].uv
                        seen[vi] = True
            break

mat_names = [m.name if m else "None" for m in me.materials]
tri = []
tmat = []
for poly in me.polygons:
    idx = list(poly.vertices)
    for k in range(1, len(idx) - 1):
        tri.append((idx[0], idx[k], idx[k + 1]))
        tmat.append(poly.material_index)
T = np.asarray(tri, np.int32)
TM = np.asarray(tmat, np.int32)

vmat = np.full(N, -1, np.int32)
for t, mi in zip(T, TM):
    for vi in t:
        if vmat[vi] < 0:
            vmat[vi] = mi

sk = me.shape_keys
shape_names = []
D = np.empty((0, N, 3), np.float32)
if sk:
    basis = sk.key_blocks[0]
    base = np.array([basis.data[i].co for i in range(N)], np.float64)
    names = [kb.name for kb in sk.key_blocks[1:]]
    arr = np.empty((len(names), N, 3), np.float32)
    for si, kb in enumerate(sk.key_blocks[1:]):
        cur = np.array([kb.data[i].co for i in range(N)], np.float64)
        arr[si] = (cur - base)
    shape_names = names
    D = arr

# weights: top-4 groups per vertex (read from RAW object, they are the same indices)
raw_ob = bpy.data.objects[obj_name]
gnames = [g.name for g in raw_ob.vertex_groups]
widx = np.full((N, 4), -1, np.int32)
wval = np.zeros((N, 4), np.float32)
for i, v in enumerate(me.vertices):
    gs = sorted(((g.group, g.weight) for g in v.groups if g.weight > 1e-5),
                key=lambda x: -x[1])[:4]
    for k, (gi, w) in enumerate(gs):
        widx[i, k] = gi
        wval[i, k] = w

np.savez_compressed(
    out,
    V=V, UV=uv, T=T, TM=TM, mats=np.array(mat_names, dtype=object),
    vmat=vmat, shapes=np.array(shape_names, dtype=object), D=D,
    wnames=np.array(gnames, dtype=object), widx=widx, wval=wval,
)
oe.to_mesh_clear()
print("WROTE %s  V=%d T=%d mats=%d shapes=%d groups=%d" % (out, N, len(T), len(mat_names), len(shape_names), len(gnames)))
