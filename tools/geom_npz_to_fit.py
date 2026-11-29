# -*- coding: utf-8 -*-
"""Convert a geom_dump .npz (+ bundle for bone names) into the fit json hc_write_mesh expects.

fit json = {positions:[[x,y,z]...], uv0:[[u,v]...], triangles:[i0,i1,i2,...],
            weights4:[[[w,boneName],...] x4] per vertex, bones:[name...]}

usage: python tools/geom_npz_to_fit.py <bundle> <mesh_name> <npz> <out.json>
"""
import json, sys
import numpy as np
import UnityPy


def smr_bones_for_mesh(bundle, mesh_name):
    env = UnityPy.load(bundle)
    objs = {o.path_id: o for o in env.objects}
    go_name = {}
    for pid, o in objs.items():
        if o.type.name == "GameObject":
            try:
                go_name[pid] = o.read_typetree().get("m_Name")
            except Exception:
                pass
    # transform -> gameobject
    tr_go = {}
    for pid, o in objs.items():
        if o.type.name == "Transform":
            tr_go[pid] = (o.read_typetree().get("m_GameObject") or {}).get("m_PathID")
    first = None
    for o in objs.values():
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        mesh_o = objs.get((t.get("m_Mesh") or {}).get("m_PathID"))
        if mesh_o is None:
            continue
        mt = mesh_o.read_typetree()
        if mt.get("m_Name") != mesh_name:
            continue
        names = []
        for b in t.get("m_Bones") or []:
            tr = objs.get((b or {}).get("m_PathID"))
            names.append(go_name.get(tr_go.get(tr.path_id), "?") if tr else "?")
        if first is None:
            first = names
    if first is None:
        sys.exit("mesh %s not found in %s" % (mesh_name, bundle))
    return first


def main():
    bundle, mesh_name, npz, out = sys.argv[1:5]
    bones = smr_bones_for_mesh(bundle, mesh_name)
    d = np.load(npz, allow_pickle=True)
    pos = d["positions"].astype(float).tolist()
    uv = d["uv0"].astype(float).tolist()
    tris = d["triangles"].astype(int).tolist()
    W = d["weights"].astype(float)
    I = d["bone_indices"].astype(int)
    weights4 = []
    lost = 0
    for v in range(len(pos)):
        w = []
        for k in range(4):
            ww = float(W[v, k])
            bi = int(I[v, k])
            if ww <= 0:
                continue
            name = bones[bi] if 0 <= bi < len(bones) else "?"
            if name == "?":
                lost += 1
                continue
            w.append([ww, name])
        weights4.append(w)
    fit = {"positions": pos, "uv0": uv, "triangles": tris, "weights4": weights4, "bones": bones}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(fit, f)
    print("FIT> %s verts=%d tris=%d bones=%d lost_weight_slots=%d" % (out, len(pos), len(tris) // 3, len(bones), lost))


if __name__ == "__main__":
    main()
