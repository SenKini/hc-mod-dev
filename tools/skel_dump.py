# -*- coding: utf-8 -*-
"""Dump a skinned mesh's skeleton: rest transforms (local pos/rot/scale + father) for
every Transform in the bundle, plus the SMR bone order for one mesh.

usage: python tools/skel_dump.py <bundle> <meshName> <out.json>

out.json = {
  "mesh": name, "bones": [ordered bone names], "bone_pid": [path_ids],
  "transforms": {pathid: {"name":..., "father": pathid|null, "go": name,
                          "pos":[x,y,z], "rot":[x,y,z,w], "scl":[x,y,z]}}
}
Unity quaternion is (x, y, z, w).
"""
import json
import sys

import UnityPy


def main():
    bundle, mesh_name, out = sys.argv[1:4]
    env = UnityPy.load(bundle)
    objs = {o.path_id: o for o in env.objects}

    go_name, tr_go = {}, {}
    for pid, o in objs.items():
        if o.type.name == "GameObject":
            try:
                go_name[pid] = o.read_typetree().get("m_Name")
            except Exception:
                pass
        elif o.type.name == "Transform":
            try:
                tr_go[pid] = (o.read_typetree().get("m_GameObject") or {}).get("m_PathID")
            except Exception:
                pass

    def vec3(v):
        if isinstance(v, dict):
            return [float(v.get("x", 0)), float(v.get("y", 0)), float(v.get("z", 0))]
        return [float(a) for a in (v or (0, 0, 0))]

    def quat4(v):
        if isinstance(v, dict):
            return [float(v.get("x", 0)), float(v.get("y", 0)), float(v.get("z", 0)), float(v.get("w", 1))]
        return [float(a) for a in (v or (0, 0, 0, 1))]

    transforms = {}
    for pid, o in objs.items():
        if o.type.name != "Transform":
            continue
        t = o.read_typetree()
        father = (t.get("m_Father") or {}).get("m_PathID") or None
        transforms[pid] = {
            "name": go_name.get(tr_go.get(pid), "?"),
            "go": tr_go.get(pid),
            "father": father,
            "pos": vec3(t.get("m_LocalPosition")),
            "rot": quat4(t.get("m_LocalRotation")),
            "scl": vec3(t.get("m_LocalScale")),
        }

    bones, bone_pid, found = None, None, 0
    for o in objs.values():
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        mesh_o = objs.get((t.get("m_Mesh") or {}).get("m_PathID"))
        if mesh_o is None:
            continue
        if mesh_o.read_typetree().get("m_Name") != mesh_name:
            continue
        found += 1
        if bones is None:
            pid_list = [(b or {}).get("m_PathID") for b in (t.get("m_Bones") or [])]
            bone_pid = pid_list
            bones = [transforms.get(p, {}).get("name", "?") for p in pid_list]

    if bones is None:
        sys.exit("no SMR renders mesh %s in %s" % (mesh_name, bundle))

    with open(out, "w", encoding="utf-8") as f:
        json.dump({"mesh": mesh_name, "smr_count": found, "bones": bones,
                   "bone_pid": bone_pid, "transforms": transforms}, f, ensure_ascii=False)

    print("SKEL> %s mesh=%s smr_instances=%d bones=%d transforms=%d -> %s"
          % (bundle, mesh_name, found, len(bones), len(transforms), out))


if __name__ == "__main__":
    main()
