# -*- coding: utf-8 -*-
"""Compare SMR bone lists / mesh stats between bundles (clothing preparation check)."""
import sys
import UnityPy


def load_index(path):
    env = UnityPy.load(path)
    objs = {o.path_id: o for o in env.objects}
    return env, objs


def name_of(objs, pid):
    o = objs.get(pid)
    if o is None:
        return "?"
    try:
        return o.read_typetree().get("m_Name", "?")
    except Exception:
        return "?"


def dump(path, filt=None):
    env, objs = load_index(path)
    print("####", path)
    for o in env.objects:
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        go = name_of(objs, (t.get("m_GameObject") or {}).get("m_PathID"))
        if filt and filt not in go:
            continue
        bones = [name_of(objs, (b or {}).get("m_PathID")) for b in (t.get("m_Bones") or [])]
        mesh = objs.get((t.get("m_Mesh") or {}).get("m_PathID"))
        mt = mesh.read_typetree() if mesh else {}
        ch = mt.get("m_VertexData", {}).get("m_Channels", [])
        used = [(i, c.get("dimension"), c.get("format"), c.get("stream"), c.get("offset")) for i, c in enumerate(ch) if c.get("dimension")]
        mats = [name_of(objs, (m or {}).get("m_PathID")) for m in (t.get("m_Materials") or [])]
        print("%-28s verts=%-5s bones=%-4d chans=%s mats=%s" % (
            go, mt.get("m_VertexData", {}).get("m_VertexCount"), len(bones), used, mats))
        print("   bones:", ",".join(bones))


if __name__ == "__main__":
    dump(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
