# -*- coding: utf-8 -*-
"""材质 / 贴图链：Renderer -> Material -> m_TexEnvs -> Texture2D -> 容器名 / 尺寸 / 格式。

`Material.m_SavedProperties.m_TexEnvs` 是 `{first: 属性名, second: {m_Texture: PPtr, m_Scale, m_Offset}}` 的列表；
`m_Floats` 同理给出数值属性。贴图名取 UnityPy 解码后的 `m_Name`，并记录它在本 bundle 的
AssetBundle 容器里的路径（`AssetBundle.m_Container`，与 `abdata/list/characustom` 里的贴图键一致）。
"""
import numpy as np


class MaterialError(Exception):
    pass


def _pp(ref):
    if not ref:
        return 0
    return int(ref.get("m_PathID", 0) or 0)


def container_map(env):
    """AssetBundle.m_Container -> {path_id: 容器内路径}。"""
    out = {}
    for o in env.objects:
        if o.type.name != "AssetBundle":
            continue
        t = o.read_typetree()
        for e in t.get("m_Container") or []:
            path, info = e
            pid = _pp((info.get("asset") or {}))
            if pid:
                out[pid] = path
    return out


def texture_info(tex, containers):
    t = tex
    w = int(t.get("m_Width") or 0)
    h = int(t.get("m_Height") or 0)
    return {
        "texture": t.get("m_Name"),
        "container": containers.get(tex.get("__pid__", 0)),
        "width": w,
        "height": h,
        "format": int(t.get("m_TextureFormat") or 0),
        "mip_count": int(t.get("m_MipCount") or 0),
        "streaming": bool((t.get("m_StreamData") or {}).get("path")),
    }


def _pairs(v):
    """UnityPy 把键值对解码成 tuple 或 dict，两种都收。"""
    out = []
    for p in v or []:
        if isinstance(p, (tuple, list)) and len(p) == 2:
            out.append((p[0], p[1]))
        elif isinstance(p, dict):
            out.append((p.get("first"), p.get("second")))
    return out


def material_info(mat, objs, containers):
    name = mat.get("m_Name")
    props = mat.get("m_SavedProperties") or {}
    tex = {}
    for key, val in _pairs(props.get("m_TexEnvs")):
        val = val or {}
        pid = _pp(val.get("m_Texture"))
        if not pid:
            tex[key] = {"texture": None, "container": None}
            continue
        obj = objs.get(pid)
        if obj is None or obj.type.name != "Texture2D":
            tex[key] = {"texture": "<%s>" % (obj.type.name if obj else "missing"), "container": None}
            continue
        td = obj.read_typetree()
        td["__pid__"] = pid
        tex[key] = texture_info(td, containers)
    flt = {}
    for key, val in _pairs(props.get("m_Floats")):
        flt[key] = float(val or 0.0)
    cols = {}
    for key, val in _pairs(props.get("m_Colors")):
        val = val or {}
        cols[key] = [float(val.get("r", 1.0)), float(val.get("g", 1.0)),
                     float(val.get("b", 1.0)), float(val.get("a", 1.0))]
    shader_obj = objs.get(_pp(mat.get("m_Shader")))
    shader_name = None
    if shader_obj is not None and shader_obj.type.name == "Shader":
        st = shader_obj.read_typetree()
        shader_name = st.get("m_ParsedForm", {}).get("m_Name") or st.get("m_Name")
    return {
        "material": name,
        "shader": shader_name,
        "textures": tex,
        "floats": flt,
        "colors": cols,
        "renderQueue": int(mat.get("m_CustomRenderQueue") or -1),
    }


def renderer_info(tree, objs, containers):
    mats = []
    for ref in tree.get("m_Materials") or []:
        pid = _pp(ref)
        obj = objs.get(pid)
        if obj is None:
            mats.append({"material": None, "missing": pid})
        elif obj.type.name == "Material":
            mats.append(material_info(obj.read_typetree(), objs, containers))
        else:
            mats.append({"material": "<%s>" % obj.type.name, "missing": pid})
    return mats