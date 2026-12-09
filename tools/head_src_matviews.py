"""Render the source head one material at a time, so each visible feature can be attributed.

For every material slot in use, duplicate the head mesh, delete the faces of all other slots and
render it flat-textured from the front. Output: <outdir>/mat<idx>_<name>.png

Usage:
  blender -b blender/花火1.0_Tpose_头.blend --python tools/head_src_matviews.py -- <outdir> [--size 700] [--only 1,7]
"""
import bpy
import bmesh
import sys
import math
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
outdir = argv[0]
size = 700
only = None
for i, a in enumerate(argv):
    if a == "--size":
        size = int(argv[i + 1])
    if a == "--only":
        only = {int(x) for x in argv[i + 1].split(",")}

HEAD = "花火1.0_头"
for ob in list(bpy.data.objects):
    if ob.name != HEAD and ob.type in ("MESH", "ARMATURE", "CURVE"):
        ob.hide_render = True
        ob.hide_viewport = True

head = bpy.data.objects[HEAD]
mw = head.matrix_world
pts = [mw @ v.co for v in head.data.vertices]
lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
ctr = (lo + hi) / 2
ext = hi - lo

scene = bpy.context.scene
scene.render.engine = "BLENDER_WORKBENCH"
sh = scene.display.shading
sh.light = "FLAT"
sh.color_type = "TEXTURE"
sh.show_backface_culling = False
scene.render.resolution_x = size
scene.render.resolution_y = size
scene.render.film_transparent = False
scene.world = bpy.data.worlds.new("W") if scene.world is None else scene.world
scene.world.color = (0.5, 0.5, 0.5)

cam_data = bpy.data.cameras.new("MatCam")
cam = bpy.data.objects.new("MatCam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
cam_data.type = "ORTHO"
cam_data.ortho_scale = ext.z * 1.12
cam.location = ctr + Vector((0, -1, 0)) * ext.y * 4.0
cam.rotation_euler = (ctr - cam.location).to_track_quat("-Z", "Y").to_euler()

me = head.data
used = sorted({p.material_index for p in me.polygons})
head.hide_render = True   # hide the original, render copies

for idx in used:
    if only is not None and idx not in only:
        continue
    mat = me.materials[idx]
    name = mat.name if mat else "none"
    dup = head.copy()
    dup.data = me.copy()
    dup.hide_render = False
    dup.hide_viewport = False
    scene.collection.objects.link(dup)
    bm = bmesh.new()
    bm.from_mesh(dup.data)
    kill = [f for f in bm.faces if f.material_index != idx]
    bmesh.ops.delete(bm, geom=kill, context="FACES")
    bm.to_mesh(dup.data)
    bm.free()
    scene.render.filepath = "%s/mat%02d_%s.png" % (outdir, idx, name)
    bpy.ops.render.render(write_still=True)
    print("WROTE", scene.render.filepath, "faces", len(dup.data.polygons))
    bpy.data.objects.remove(dup, do_unlink=True)