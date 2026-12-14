# -*- coding: utf-8 -*-
"""成品交叉校验：包内网格身份 = 渲染器名 = 预设文件名 = 列表行，缩略图注册与预览计数。用法：python tools/shoes_delivery_check.py（只读 dist/Sparkle_Shoes，不改任何文件）。"""
import json, os, sys
import numpy as np
import UnityPy

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "tools", "ab"))
from mw.core import geom as GD
import hc_list
import hc_package as HP
import hc_write_mesh as WM

D = os.path.join(ROOT, "dist", "Sparkle_Shoes")
MAIN = os.path.join(D, "abdata/chara/MOD/hanabi/cloth/hanabi_shoes01.unity3d")
THUMB = os.path.join(D, "abdata/chara/thumb/hanabi_shoes.unity3d")
LIST = os.path.join(D, "abdata/list/characustom/000_845601_hanabi_shoes.unity3d")
PRESET = os.path.join(D, "BepInEx/plugins/SwdzHighheels/config/o_shoes_huahuo01_618.json")

fail = []


def chk(ok, label, detail):
    print("%s %-46s %s" % ("OK  " if ok else "FAIL", label, detail))
    if not ok:
        fail.append(label)


# ---- main bundle
env = UnityPy.load(MAIN)
sf = HP.serialized_file(env)
objs = {o.path_id: o for o in sf.objects.values()}
ab = next(o.read_typetree() for o in sf.objects.values() if o.type.name == "AssetBundle")
cabs = [n for n in list(env.files.values())[0].files if not n.endswith(".resS")]
renderer = mesh_name = None
for o in sf.objects.values():
    if o.type.name == "SkinnedMeshRenderer":
        go = objs[(o.read_typetree().get("m_GameObject") or {}).get("m_PathID")]
        renderer = go.read_typetree().get("m_Name")
        mesh_name = objs[(o.read_typetree().get("m_Mesh") or {}).get("m_PathID")].read_typetree().get("m_Name")
_, meshes = GD.mesh_index(env)
name, pid, n, bb, t, ch, offs, strides, data = meshes[0]
w = GD.chan_val(ch, 12, offs, strides, data, n)
s = w.sum(1)
bones = WM.build_smr_maps(env).get(pid) or []
chk(n == 618, "main.verts", "%d" % n)
chk(renderer == "o_shoes_huahuo01", "main.renderer", repr(renderer))
chk(mesh_name == "o_shoes_huahuo01", "main.meshAsset", repr(mesh_name))
chk(len(bones) == 8, "main.bones", "%d %s" % (len(bones), bones))
chk(abs(s.min() - 1) < 1e-3 and abs(s.max() - 1) < 1e-3, "main.weights", "%.6f..%.6f" % (s.min(), s.max()))
chk(len(t["m_BindPose"]) == 8, "main.bindpose", "%d" % len(t["m_BindPose"]))
chk(ab["m_Name"] == ab["m_AssetBundleName"] == "chara/MOD/hanabi/cloth/hanabi_shoes01.unity3d",
    "main.abName", ab["m_Name"])
texs = {o.read_typetree().get("m_Name") for o in sf.objects.values() if o.type.name == "Texture2D"}
chk({"t_cf_shoes_pumps00_t", "t_cf_shoes_pumps00_mc", "t_cf_shoes_pumps00_md01",
     "t_cf_shoes_pumps00_n"} <= texs, "main.textures", ",".join(sorted(texs)))
main_tex = next(o.read_typetree() for o in sf.objects.values()
                if o.type.name == "Texture2D" and o.read_typetree().get("m_Name") == "t_cf_shoes_pumps00_t")
chk((main_tex["m_Width"], main_tex["m_Height"], main_tex["m_TextureFormat"]) == (2048, 1024, 4),
    "main.mainTex", "%dx%d fmt%d mip%d" % (main_tex["m_Width"], main_tex["m_Height"],
                                           main_tex["m_TextureFormat"], main_tex["m_MipCount"]))
chk(len(ab["m_Container"]) == 3, "main.container", "%d" % len(ab["m_Container"]))

# ---- thumb
tenv = UnityPy.load(THUMB)
tsf = HP.serialized_file(tenv)
tobjs = {o.path_id: o for o in tsf.objects.values()}
tab = next(o.read_typetree() for o in tsf.objects.values() if o.type.name == "AssetBundle")
registered = {(i.get("asset") or {}).get("m_PathID") for _p, i in tab["m_Container"]}
sprites = {o.read_typetree().get("m_Name"): o.path_id for o in tsf.objects.values() if o.type.name == "Sprite"}
chk(set(sprites) == {"p_cf_shoes_hanabi_thumb", "p_cf_shoes_hanabi_thumb_b"},
    "thumb.sprites", ",".join(sorted(sprites)))
chk(all(p in registered for p in sprites.values()), "thumb.inContainer",
    "%d/%d" % (sum(p in registered for p in sprites.values()), len(sprites)))
tt = [o.read_typetree() for o in tsf.objects.values() if o.type.name == "Texture2D"]
chk(all((x["m_Width"], x["m_Height"], x["m_TextureFormat"]) == (128, 128, 4) for x in tt),
    "thumb.textures", "%d x 128x128 RGBA32" % len(tt))
chk(tab["m_Name"] == tab["m_AssetBundleName"] == "chara/thumb/hanabi_shoes.unity3d",
    "thumb.abName", tab["m_Name"])

# ---- list
lenv = UnityPy.load(LIST)
lsf = HP.serialized_file(lenv)
lab = next(o.read_typetree() for o in lsf.objects.values() if o.type.name == "AssetBundle")
ta = next(o for o in lsf.objects.values() if o.type.name == "TextAsset")
ld, _ = hc_list.ListData.decode(HP.textasset_bytes(ta))
row = ld.rows[0]
d = dict(zip(ld.cols, row["values"]))
chk(len(ld.rows) == 1 and len(ld.cols) == 25, "list.shape", "%d 行 × %d 列 cat=%d TA=%r"
    % (len(ld.rows), len(ld.cols), ld.category, ta.read_typetree().get("m_Name")))
chk(str(row["id"]) == "845601" and d[26] == "845601", "list.id", "%s" % row["id"])
chk(d[31] == "chara/MOD/hanabi/cloth/hanabi_shoes01.unity3d", "list.MainAB", d[31])
chk(d[32] == "p_cf_shoes_pumps00", "list.MainData", d[32])
chk(d[37] == d[31] and d[5] == d[31], "list.textureAB", "%s" % d[37])
chk(d[67] == "chara/thumb/hanabi_shoes.unity3d" and d[68] == "p_cf_shoes_hanabi_thumb",
    "list.thumb", "%s / %s" % (d[67], d[68]))
chk(d[62] == "1" and d[129] == "1" and d[60] == "1", "list.shoeColumns", "62=%s 129=%s 60=%s" % (d[62], d[129], d[60]))
chk(lab["m_AssetBundleName"] == "list/characustom/" + os.path.basename(LIST), "list.abName", lab["m_AssetBundleName"])

# ---- preset cross-check
p = json.load(open(PRESET, encoding="utf-8"))
chk(os.path.basename(PRESET) == "%s_%d.json" % (renderer, n), "preset.fileName", os.path.basename(PRESET))
chk(p["matchName"] == renderer == p["shoeName"] and p["vertCount"] == n, "preset.match",
    "id=%s %s/%d" % (p["id"], p["matchName"], p["vertCount"]))
chk(p["height"] == 0.034 and p["angle"] == 21.2 and p["toe"] == 0.0, "preset.params",
    "%s / %s / %s" % (p["height"], p["angle"], p["toe"]))

# ---- preview
pngs = sorted(os.listdir(os.path.join(D, "preview")))
chk(len(pngs) >= 3, "preview.files", ", ".join(pngs))

print("\nFAIL=%d" % len(fail))
sys.exit(1 if fail else 0)