# -*- coding: utf-8 -*-
"""Probe one HC clothing prefab subtree + its meshes/materials/textures.

usage: python tools/probe_cloth2.py <bundle> <prefab_root_name_substring> [maxdepth]
"""
import sys, json
import UnityPy

path, root = sys.argv[1], sys.argv[2]
maxdepth = int(sys.argv[3]) if len(sys.argv) > 3 else 6

env = UnityPy.load(path)
objs = {o.path_id: o for o in env.objects}

go_name = {}
for pid, o in objs.items():
    if o.type.name == "GameObject":
        try:
            go_name[pid] = o.read_typetree().get("m_Name")
        except Exception:
            go_name[pid] = "?"
tr_go, tr_child, tr_father = {}, {}, {}
for pid, o in objs.items():
    if o.type.name == "Transform":
        t = o.read_typetree()
        tr_go[pid] = (t.get("m_GameObject") or {}).get("m_PathID")
        tr_child[pid] = [(c or {}).get("m_PathID") for c in (t.get("m_Children") or [])]
        tr_father[pid] = (t.get("m_Father") or {}).get("m_PathID")

# map gameobject -> its transform
go_tr = {v: k for k, v in tr_go.items()}

# component index per gameobject
go_comps = {}
for pid, o in objs.items():
    if o.type.name == "GameObject":
        t = o.read_typetree()
        go_comps[pid] = [(c.get("component") or {}).get("m_PathID") for c in (t.get("m_Component") or [])]


def comp_info(cpid):
    o = objs.get(cpid)
    if o is None:
        return "?"
    tn = o.type.name
    try:
        if tn == "SkinnedMeshRenderer":
            t = o.read_typetree()
            mid = (t.get("m_Mesh") or {}).get("m_PathID")
            mesh = objs.get(mid)
            mt = mesh.read_typetree() if mesh else {}
            ch = mt.get("m_VertexData", {}).get("m_Channels", [])
            used = [(i, c.get("dimension"), c.get("format"), c.get("stream"), c.get("offset"))
                    for i, c in enumerate(ch) if c.get("dimension")]
            mats = []
            for m in (t.get("m_Materials") or []):
                mo = objs.get((m or {}).get("m_PathID"))
                mats.append(mo.read_typetree().get("m_Name") if mo else "?")
            return ("SMR mesh=%s verts=%s submesh=%s bones=%s shapes=%s chans=%s mats=%s bindpose=%s"
                    % (mt.get("m_Name"), mt.get("m_VertexData", {}).get("m_VertexCount"),
                       len(mt.get("m_SubMeshes") or []), len(t.get("m_Bones") or []),
                       len(mt.get("m_Shapes", {}).get("channels") or []) if mt.get("m_Shapes") else 0,
                       used, mats, len(t.get("m_BindPose") or [])))
        if tn == "Mesh":
            t = o.read_typetree()
            ch = t.get("m_VertexData", {}).get("m_Channels", [])
            used = [(i, c.get("dimension"), c.get("format")) for i, c in enumerate(ch) if c.get("dimension")]
            return "Mesh name=%s verts=%s submeshes=%s chans=%s" % (
                t.get("m_Name"), t.get("m_VertexData", {}).get("m_VertexCount"), len(t.get("m_SubMeshes") or []), used)
        if tn == "MonoBehaviour":
            t = o.read_typetree()
            keys = {k: (str(v)[:60]) for k, v in t.items() if k not in ("m_GameObject", "m_Script")}
            return "MB " + json.dumps(keys, ensure_ascii=False)[:1500]
        if tn == "Material":
            t = o.read_typetree()
            sh = t.get("m_Shader") or {}
            sho = objs.get(sh.get("m_PathID"))
            tex = [p[0] for p in (t.get("m_SavedProperties", {}).get("m_TexEnvs") or [])]
            flt = [p[0] for p in (t.get("m_SavedProperties", {}).get("m_Floats") or [])]
            return "Material name=%s shader=%s texs=%s floats=%s" % (
                t.get("m_Name"), sho.read_typetree().get("m_Name") if sho else "?", tex, flt)
        if tn == "Texture2D":
            t = o.read_typetree()
            return "Tex name=%s %sx%s fmt=%s" % (t.get("m_Name"), t.get("m_Width"), t.get("m_Height"), t.get("m_TextureFormat"))
    except Exception as e:
        return "%s ERR %s" % (tn, e)
    return tn


def walk(tpid, depth=0):
    goid = tr_go.get(tpid)
    nm = go_name.get(goid, "?")
    comps = [comp_info(c) for c in go_comps.get(goid, [])]
    comps = [c for c in comps if c not in ("Transform", "?")]
    print("  " * depth + nm + ("  :: " + " | ".join(comps) if comps else ""))
    if depth >= maxdepth:
        if tr_child.get(tpid):
            print("  " * (depth + 1) + f"... {len(tr_child[tpid])} children")
        return
    for c in tr_child.get(tpid, []):
        walk(c, depth + 1)


roots = [(tpid, go_name.get(tr_go.get(tpid), "")) for tpid in tr_go if root.lower() in (go_name.get(tr_go.get(tpid), "") or "").lower()]
# keep only roots (father not part of the match set)
roots_only = [(t, n) for t, n in roots if tr_father.get(t) not in dict(roots)]
print("MATCHED:", len(roots), "roots:", len(roots_only))
for tpid, nm in roots_only[:4]:
    print("=" * 60)
    walk(tpid)
