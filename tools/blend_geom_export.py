# -*- coding: utf-8 -*-
"""Blender headless: export a mesh as npz geometry (positions / triangles / per-triangle
material), i.e. the "source" side input for the baseline tools.

    blender -b <file.blend> --python tools/blend_geom_export.py -- <object> <out.npz>

The result keeps world coordinates and does not split vertices by UV, so triangle counts
match the mesh; per-triangle material id maps into `materials`.
"""
import sys

import bmesh
import bpy
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if len(argv) < 2:
    raise SystemExit("usage: -- <object> <out.npz>")
obj_name, out = argv[0], argv[1]

obj = bpy.data.objects[obj_name]
mw = obj.matrix_world

me = obj.data.copy()
bm = bmesh.new()
bm.from_mesh(me)
bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
bm.to_mesh(me)
bm.free()

P = np.array([(mw @ v.co)[:] for v in me.vertices], dtype=np.float32)
T = np.array([list(p.vertices) for p in me.polygons], dtype=np.int32)
M = np.array([p.material_index for p in me.polygons], dtype=np.int32)
names = [m.name if m else "" for m in me.materials]
np.savez_compressed(out, positions=P, triangles=T, tri_mat=M,
                    materials=np.array(names, dtype=object))
print("EXPORT>%s v=%d t=%d mats=%d -> %s" % (obj_name, len(P), len(T), len(names), out))
