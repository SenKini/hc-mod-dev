# -*- coding: utf-8 -*-
"""Blender side of joint_read: rest heads (armature) vs weight-region centroids (vertex groups).

    blender -b <file.blend> --python tools/joint_read_blend.py -- --mesh 花火1.0_mesh --out work/joints.json

Prints / writes one row per bone:
    head      -- armature bone head in world space
    centroid  -- weighted centroid of that bone's vertex group (same space as the mesh)
    blend     -- for a parent/child pair, centroid of vertices weighted to both
                 (the actual joint surface)

Why the centroid is not on the head: a bone owns the mesh from its own head to the
child's head, so the centroid sits mid-bone; torso bones own a slab above their head.
Use the SIGN and the ordering of the offsets as the sanity check, not their magnitude.
"""
import argparse
import json
import sys

import bpy

MMD_STD = ["下半身", "上半身", "上半身2", "首", "頭", "センター",
           "左肩", "左腕", "左ひじ", "左手首", "右手首",
           "左足", "左ひざ", "左足首", "左つま先",
           "右足", "右ひざ", "右足首", "右つま先"]


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--bones-json", default=None, help="JSON array of bone names (UTF-8)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    ob = bpy.data.objects[a.mesh]
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    if not arms:
        sys.exit("no armature in file")
    arm = max(arms, key=lambda o: len(o.data.bones))

    names = MMD_STD
    if a.bones_json:
        names = json.load(open(a.bones_json, encoding="utf-8-sig"))

    gi = {g.index: g.name for g in ob.vertex_groups}
    acc = {n: [0.0, [0.0, 0.0, 0.0]] for n in names}
    for v in ob.data.vertices:
        p = ob.matrix_world @ v.co
        for ge in v.groups:
            n = gi.get(ge.group)
            if n in acc:
                s = acc[n]
                s[0] += ge.weight
                s[1][0] += p.x * ge.weight
                s[1][1] += p.y * ge.weight
                s[1][2] += p.z * ge.weight

    rows = []
    for n in names:
        rec = {"name": n}
        b = arm.data.bones.get(n)
        if b is not None:
            h = arm.matrix_world @ b.head_local
            rec["head"] = [round(h.x, 4), round(h.y, 4), round(h.z, 4)]
        w, s = acc[n]
        if w > 1e-6:
            rec["w"] = round(w, 1)
            rec["cen"] = [round(s[i] / w, 4) for i in range(3)]
        if "head" in rec and "cen" in rec:
            rec["d_mm"] = round(sum((rec["head"][i] - rec["cen"][i]) ** 2 for i in range(3)) ** 0.5 * 1000, 1)
        rows.append(rec)

    res = {"mesh": a.mesh, "armature": arm.name, "bones": len(arm.data.bones),
           "groups": len(ob.vertex_groups), "rows": rows}
    for r in rows:
        print("%-8s head=%-22s cen=%-22s d=%s" % (
            r["name"], r.get("head", "-"), r.get("cen", "-"), r.get("d_mm", "-")))
    if a.out:
        json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
