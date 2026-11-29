# -*- coding: utf-8 -*-
"""Map a HC material's texture properties to the actual Texture2D names in the bundle."""
import sys
import UnityPy


def main(path, mat_filter=None):
    env = UnityPy.load(path)
    objs = {o.path_id: o for o in env.objects}
    for o in env.objects:
        if o.type.name != "Material":
            continue
        t = o.read_typetree()
        name = t.get("m_Name")
        if mat_filter and mat_filter not in name:
            continue
        sh = objs.get((t.get("m_Shader") or {}).get("m_PathID"))
        shn = sh.read_typetree().get("m_Name") if sh else "?"
        print("MATERIAL %s  shader=%r" % (name, shn))
        for k, v in (t.get("m_SavedProperties", {}).get("m_TexEnvs") or []):
            pp = v.get("m_Texture") or {}
            to = objs.get(pp.get("m_PathID"))
            tn = "null"
            if to is not None:
                try:
                    tn = to.read_typetree().get("m_Name")
                except Exception:
                    tn = "?"
            print("   %-22s -> %-28s scale=%s off=%s" % (k, tn, v.get("m_Scale"), v.get("m_Offset")))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
