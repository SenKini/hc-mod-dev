"""Render the source head flat-textured (workbench) as a side-by-side reference for the bridge.

Perspective, vertical FOV and camera distance/framing chosen to match the in-game bridge shots
(bridge: Camera.fieldOfView = fov, looking at the head bounding-box centre), so the two images can
be laid next to each other without rescaling.

Usage:
  blender -b blender/花火1.0_Tpose_头.blend --python tools/head_src_render.py -- <outdir> ^
      [--views front,left,three] [--w 1280] [--h 720] [--fov 24] [--fill 0.78]
"""
import bpy
import sys
import math
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
outdir = argv[0]
views = ["front", "three", "left"]
w, h, fov, fill = 1280, 720, 24.0, 0.78
for i, a in enumerate(argv):
    if a == "--views":
        views = argv[i + 1].split(",")
    if a == "--w":
        w = int(argv[i + 1])
    if a == "--h":
        h = int(argv[i + 1])
    if a == "--fov":
        fov = float(argv[i + 1])
    if a == "--fill":
        fill = float(argv[i + 1])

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
print("HEAD bbox", lo, hi, "ext", ext)

scene = bpy.context.scene
scene.render.engine = "BLENDER_WORKBENCH"
sh = scene.display.shading
sh.light = "FLAT"
sh.color_type = "TEXTURE"
sh.show_backface_culling = False
scene.render.resolution_x = w
scene.render.resolution_y = h
scene.render.film_transparent = False
scene.world = bpy.data.worlds.new("W") if scene.world is None else scene.world
scene.world.color = (0.5, 0.5, 0.5)

cam_data = bpy.data.cameras.new("RefCam")
cam = bpy.data.objects.new("RefCam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
cam_data.type = "PERSP"
cam_data.sensor_fit = "VERTICAL"
cam_data.angle_y = math.radians(fov)

# distance that puts the head's vertical extent at `fill` of the frame height
dist = (ext.z / fill) / (2.0 * math.tan(math.radians(fov) / 2.0))
print("CAM dist %.4f for ext.z %.4f fill %.2f fov %.1f" % (dist, ext.z, fill, fov))

# camera direction per view, in the source model's own axes (front = -Y for a -Y facing model)
dirs = {
    "front": Vector((0, -1, 0)),
    "back": Vector((0, 1, 0)),
    "left": Vector((-1, 0, 0)),
    "right": Vector((1, 0, 0)),
    "three": Vector((-math.sin(math.radians(32)), -math.cos(math.radians(32)), 0.0)),
}
for v in views:
    d = dirs[v].normalized()
    cam.location = ctr + d * dist
    cam.rotation_euler = (ctr - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.render.filepath = "%s/%s.png" % (outdir, v)
    bpy.ops.render.render(write_still=True)
    print("WROTE", scene.render.filepath)