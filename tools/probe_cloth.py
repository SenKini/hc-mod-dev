# -*- coding: utf-8 -*-
"""Dump HC clothing bundle + list rows for reverse engineering (read-only).

usage:
  python tools/probe_cloth.py list <list_bundle> [textasset_prefix]
  python tools/probe_cloth.py bundle <bundle> [--full]
"""
import sys, json, collections
import UnityPy

sys.path.insert(0, __file__.rsplit("\\", 1)[0] + "\\ab")
import hc_list


def dump_list(path, prefix=None):
    env = UnityPy.load(path)
    for o in env.objects:
        if o.type.name != "TextAsset":
            continue
        d = o.read()
        name = getattr(d, "m_Name", "?")
        if prefix and not name.startswith(prefix):
            continue
        raw = d.m_Script if hasattr(d, "m_Script") else getattr(d, "script", b"")
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "surrogateescape")
        data = bytes(raw)
        try:
            ld, off = hc_list.ListData.decode(data)
        except Exception as e:
            print("ERR", name, e)
            continue
        print("=" * 70)
        print(f"TEXTASSET {name}  cat={ld.category} ver={ld.version} cols={ld.cols} rows={len(ld.rows)} bytes={len(data)} consumed={off}")
        for r in ld.rows:
            print(json.dumps({"id": r["id"], "kind": r["kind"], "vals": r["values"]}, ensure_ascii=False))


def dump_bundle(path, full=False):
    env = UnityPy.load(path)
    cnt = collections.Counter(o.type.name for o in env.objects)
    print("TYPES", json.dumps(dict(cnt), ensure_ascii=False))

    # GameObject tree
    names = {}
    for o in env.objects:
        if o.type.name == "GameObject":
            d = o.read()
            names[o.path_id] = getattr(d, "m_Name", "?")

    print("\n-- GAMEOBJECTS --")
    for o in env.objects:
        if o.type.name != "GameObject":
            continue
        d = o.read()
        comps = []
        for c in (d.m_Component or []):
            try:
                cc = c.read()
                comps.append(type(cc).__name__)
            except Exception:
                comps.append("?")
        print(f"{getattr(d,'m_Name','?'):40s} | {','.join(comps)}")

    print("\n-- SKINNED MESH RENDERERS --")
    for o in env.objects:
        if o.type.name != "SkinnedMeshRenderer":
            continue
        d = o.read()
        try:
            go = d.m_GameObject.read()
            goname = getattr(go, "m_Name", "?")
        except Exception:
            goname = "?"
        bones = []
        for b in (d.m_Bones or []):
            try:
                bones.append(getattr(b.read(), "m_Name", "?"))
            except Exception:
                bones.append("?")
        mesh = None
        try:
            mesh = d.m_Mesh.read()
        except Exception:
            pass
        mats = []
        for m in (d.m_Materials or []):
            try:
                mats.append(getattr(m.read(), "m_Name", "?"))
            except Exception:
                mats.append("?")
        print(json.dumps({"go": goname, "mesh": getattr(mesh, "m_Name", "?") if mesh else None,
                          "verts": getattr(mesh, "m_VertexData", None) and mesh.m_VertexData.m_VertexCount,
                          "boneCount": len(bones), "materials": mats,
                          "bones": bones if full else bones[:12]}, ensure_ascii=False, default=str))

    print("\n-- MATERIALS --")
    for o in env.objects:
        if o.type.name != "Material":
            continue
        d = o.read()
        props = []
        for p in (d.m_SavedProperties.m_TexEnvs or []):
            try:
                props.append(p[0])
            except Exception:
                pass
        print(json.dumps({"name": getattr(d, "m_Name", "?"), "shader": getattr(getattr(d, "m_Shader", None) and d.m_Shader.read(), "m_Name", "?"),
                          "texenv": props}, ensure_ascii=False))

    print("\n-- TEXTURES --")
    for o in env.objects:
        if o.type.name != "Texture2D":
            continue
        d = o.read()
        print(json.dumps({"name": getattr(d, "m_Name", "?"), "w": getattr(d, "m_Width", None),
                          "h": getattr(d, "m_Height", None), "fmt": getattr(d, "m_TextureFormat", None)}, ensure_ascii=False))

    print("\n-- MONOBEHAVIOURS --")
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read()
        go = "?"
        try:
            go = getattr(d.m_GameObject.read(), "m_Name", "?")
        except Exception:
            pass
        tname = "?"
        try:
            tname = d.m_Script.read().m_ClassName
        except Exception:
            pass
        print(json.dumps({"go": go, "script": tname, "name": getattr(d, "m_Name", "?")}, ensure_ascii=False))


if __name__ == "__main__":
    mode = sys.argv[1]
    p = sys.argv[2]
    if mode == "list":
        dump_list(p, sys.argv[3] if len(sys.argv) > 3 else None)
    else:
        dump_bundle(p, "--full" in sys.argv)
