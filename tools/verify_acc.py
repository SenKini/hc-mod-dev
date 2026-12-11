# -*- coding: utf-8 -*-
"""饰品三件套验收：读**游戏目录**里的包 / 缩略图 / 清单行，逐项判定。

为什么读游戏目录：装机时复制错路径、漏文件、旧文件没覆盖，只有在目标位置读回来才会暴露
（同 docs/common/04-贴皮与残件补全通则.md）。

用法（默认值就是本仓库 845030 面具的装机路径）:
  python tools/verify_acc.py [--bundle ...] [--thumb ...] [--list ...] [--id 845030]
      [--parent a_n_head] [--verts 390] [--tris 580] [--tex-size 256] [--thumb-size 128]
"""
import argparse
import os
import sys

import UnityPy

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ab"))
import hc_list  # noqa: E402

ROOT = "D:/game_copy/HC/abdata"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", default=ROOT + "/chara/MOD/hanabi/acc/hanabi_mask01.unity3d")
    ap.add_argument("--thumb", default=ROOT + "/chara/thumb/hanabi_mask01.unity3d")
    ap.add_argument("--list", default=ROOT + "/list/characustom/000_845030_hanabi_mask.unity3d")
    ap.add_argument("--id", type=int, default=845030)
    ap.add_argument("--name", default="[hanabi] 花火面具")
    ap.add_argument("--parent", default="a_n_head")
    ap.add_argument("--verts", type=int, default=390)
    ap.add_argument("--tris", type=int, default=580)
    ap.add_argument("--tex-size", type=int, default=256)
    ap.add_argument("--thumb-size", type=int, default=128)
    ap.add_argument("--mesh", default="", help="网格名；模板包里还有别的件时必须给")
    a = ap.parse_args()

    ok = True

    def chk(cond, msg):
        nonlocal ok
        print(("  OK   " if cond else "  FAIL ") + msg)
        ok = ok and bool(cond)

    print("== bundle")
    env = UnityPy.load(a.bundle)
    tex, meshes, mats, mbs = {}, {}, {}, {}
    for o in env.objects:
        n = o.type.name
        if n == "Texture2D":
            d = o.read_typetree()
            tex[o.path_id] = (d["m_Name"], d["m_Width"], d["m_Height"], d["m_TextureFormat"])
        elif n == "Mesh":
            d = o.read_typetree()
            meshes[o.path_id] = d
        elif n == "Material":
            d = o.read_typetree()
            mats[o.path_id] = d
        elif n == "MonoBehaviour":
            d = o.read_typetree()
            mbs[o.path_id] = d
    # 按名字取网格；材质要从**引用它的渲染器**取，不能拿包里最后一个材质。
    # 刚性件的网格挂在 MeshFilter 上、材质挂在同一个 GameObject 的 MeshRenderer 上；
    # 蒙皮件才是 SMR 自己同时带 m_Mesh 和 m_Materials。
    if a.mesh:
        hit = [pid for pid, d in meshes.items() if d.get("m_Name") == a.mesh]
        if not hit:
            sys.exit("mesh %r not in bundle (have %s)" % (a.mesh, [d.get("m_Name") for d in meshes.values()]))
        mesh_pid = hit[0]
    else:
        mesh_pid = list(meshes)[0]
    mesh = meshes[mesh_pid]
    go_mats = {}
    go_renderer = {}
    for o in env.objects:
        if o.type.name in ("MeshRenderer", "SkinnedMeshRenderer"):
            r = o.read_typetree()
            go = ((r.get("m_GameObject") or {}).get("m_PathID"))
            go_renderer[go] = o.path_id
            m0 = (r.get("m_Materials") or [{}])[0]
            go_mats.setdefault(go, []).append(((r.get("m_Mesh") or {}).get("m_PathID") or 0,
                                               (m0 or {}).get("m_PathID")))
    mat_pid = None
    renderer_pid = None
    for o in env.objects:
        r = o.read_typetree()
        # 模板包里可能有两个 SMR 共用同一个 mesh（ao_neck_01 就是），其中被我们禁用的
        # 那个 m_Enabled=0、rendNormal 也清了。选渲染器时要跳过它，否则会拿它去反查组件。
        if r.get("m_Enabled", 1) == 0:
            continue
        if o.type.name == "SkinnedMeshRenderer" and (r.get("m_Mesh") or {}).get("m_PathID") == mesh_pid:
            mat_pid = ((r.get("m_Materials") or [{}])[0] or {}).get("m_PathID")
            renderer_pid = o.path_id
            break
        if o.type.name == "MeshFilter" and (r.get("m_Mesh") or {}).get("m_PathID") == mesh_pid:
            go = (r.get("m_GameObject") or {}).get("m_PathID")
            renderer_pid = go_renderer.get(go)
            for _, mpid in go_mats.get(go, []):
                if mpid:
                    mat_pid = mpid
                    break
            break
    mat = mats.get(mat_pid) or {}
    print("  mesh %r mat %r" % (mesh.get("m_Name"), mat.get("m_Name")))
    chk(mesh["m_VertexData"]["m_VertexCount"] == a.verts,
        "mesh verts = %s (want %d)" % (mesh["m_VertexData"]["m_VertexCount"], a.verts))
    chk(mesh["m_SubMeshes"][0]["indexCount"] == a.tris * 3,
        "triangles = %d (want %d)" % (mesh["m_SubMeshes"][0]["indexCount"] // 3, a.tris))
    chk(mesh.get("m_StreamData", {}).get("path", "") == "", "vertex stream cleared (inline data)")
    main_tex = None
    for e in (mat.get("m_SavedProperties", {}).get("m_TexEnvs") or []):
        k, v = e if isinstance(e, (tuple, list)) else (e.get("first"), e.get("second"))
        k = k.get("name") if isinstance(k, dict) else k
        if k == "_Main_texture" and (v.get("m_Texture") or {}).get("m_PathID"):
            main_tex = tex.get(v["m_Texture"]["m_PathID"])
    chk(main_tex is not None and main_tex[1] == a.tex_size and main_tex[2] == a.tex_size,
        "_Main_texture -> %s" % (main_tex,))
    # ChaAccessoryComponent 的 rendNormal 决定游戏渲染谁：必须是**本件的那个渲染器**，
    # 而且只能有它一个。包里可能还有别的 prefab（带自己的组件），所以要按渲染器反查。
    mb = None
    for pid, d in mbs.items():
        if "rendNormal" not in d:
            continue
        if any((v or {}).get("m_PathID") == renderer_pid for v in d.get("rendNormal") or []):
            mb = d
            break
    chk(mb is not None,
        "ChaAccessoryComponent references renderer %s (found %s)"
        % (renderer_pid, [(k, [v.get("m_PathID") for v in d.get("rendNormal") or []])
                          for k, d in mbs.items() if "rendNormal" in d]))
    chk(mb is None or len(mb.get("rendNormal") or []) == 1,
        "rendNormal has exactly one renderer (%d)" % (len(mb.get("rendNormal") or []) if mb else 0))

    print("== list row")
    lenv = UnityPy.load(a.list)
    raw, tname = None, ""
    for o in lenv.objects:
        if o.type.name == "TextAsset":
            d = o.read()
            raw = d.m_Script if hasattr(d, "m_Script") else d.script
            tname = getattr(d, "m_Name", "")
    if isinstance(raw, str):
        raw = raw.encode("utf-8", "surrogateescape")
    ld, _ = hc_list.ListData.decode(bytes(raw))
    r = ld.rows[0]
    val = lambda cid: r["values"][ld.cols.index(cid)]  # noqa: E731
    print("  TextAsset %s cat=%s cols=%d" % (tname, ld.category, len(ld.cols)))
    chk(val(26) == str(a.id), "id = %s" % val(26))
    chk(val(42) == a.name, "name = %s" % val(42))
    chk(str(val(31)).endswith(os.path.basename(a.bundle)), "MainAB = %s" % val(31))
    chk(val(57).strip() == a.parent, "Parent = %r (want %r)" % (val(57), a.parent))
    chk(str(val(67)).endswith(os.path.basename(a.thumb)), "ThumbAB = %s" % val(67))
    chk(all(isinstance(v, str) for v in r["values"]), "all cells are strings")

    print("== thumb")
    tenv = UnityPy.load(a.thumb)
    sp = [o.read_typetree().get("m_Name") for o in tenv.objects if o.type.name == "Sprite"]
    tx = [(o.read_typetree().get("m_Name"), o.read_typetree().get("m_Width"))
          for o in tenv.objects if o.type.name == "Texture2D"]
    chk(val(68) in sp, "sprite %s contains %r" % (sp, val(68)))
    chk(any(n == val(68) and w == a.thumb_size for n, w in tx), "texture %s" % tx)

    print("== RESULT", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
