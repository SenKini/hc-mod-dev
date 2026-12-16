# -*- coding: utf-8 -*-
"""Build one HoneyCome hair bundle (front = bo_hair_f, back = bo_hair_b) from a template
bundle that already carries the cloth shader.

Why a cloth material and not the hair shader: lif_main_hair paints the hair from a colour
mask and the game then overrides that colour from the character's hair setting, so a
black-with-red-tips design cannot survive it.  lif_main_cloth has `_Create_main_texture`,
a straight full-colour texture slot, and that is what the community hair mods use.

The template bundle must already ship lif_main_cloth + a cloth material + one hair prefab
with the right bone names; shaders cannot be added with UnityPy.  TekitoMOD_ArimaKana has
p_cf_hair_f_arimakana / p_cf_hair_b_arimakana and two cloth materials, so it is used once
per part and pruned down to the prefab.

usage:
  python tools/hair_build.py --part f --template work/pkg/hair_f_tpl.unity3d \
      --fit work/hair/fit/f.json --tex work/hair/src/tex_f/tex_00.png \
      --out work/pkg/hanabi_hair_f.unity3d [--no-cull-off] [--keep-outline]
"""
import argparse
import copy
import json
import os
import random
import shutil
import sys
import tempfile

import UnityPy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "ab"))
import hc_package as HP
import hc_write_mesh as WM

PARTS = {
    # part: template prefab, meshes, material object to repurpose, bone names
    "f": {
        "root": "p_cf_hair_f_arimakana", "main": "hair_f_o_05_00", "line": "hair_f_o_05_00_line",
        "cloth_mat": None, "bone": "cf_J_hairF_top", "cat": 102, "list": "bo_hair_f",
        "new_root": "p_cf_hair_f_hanabi", "new_mesh": "hair_f_o_hanabi_00",
        "new_mat": "cf_hair_f_m_hanabi",
    },
    "b": {
        "root": "p_cf_hair_b_arimakana", "main": "hair_b_o_08_00", "line": "hair_b_o_08_00_line",
        "cloth_mat": None, "bone": "cf_J_hairB_top", "cat": 101, "list": "bo_hair_b",
        "new_root": "p_cf_hair_b_hanabi", "new_mesh": "hair_b_o_hanabi_00",
        "new_mat": "cf_hair_b_m_hanabi",
    },
}
COLLAPSE_POS = (0.0, -8.0, 0.0)
COLLAPSE_BONE = "cf_J_hairF_top"


def collapse_fit(bones):
    return {"positions": [list(COLLAPSE_POS)] * 3,
            "uv0": [[0.0, 0.0]] * 3,
            "triangles": [[0, 1, 2]],
            "weights4": [[[1.0, b], [0.0, b], [0.0, b], [0.0, b]] for b in [bones[0]]] * 3,
            "bones": bones}


def obj_name(env, o):
    return o.read_typetree().get("m_Name") if o.type.name == "GameObject" else None


def find_go(env, name):
    for o in env.objects:
        if o.type.name == "GameObject" and o.read_typetree().get("m_Name") == name:
            return o
    return None


def smr_of_go(env, go_pid):
    for o in env.objects:
        if o.type.name == "SkinnedMeshRenderer":
            t = o.read_typetree()
            if (t.get("m_GameObject") or {}).get("m_PathID") == go_pid:
                return o, t
    return None, None


def material_cloth(env):
    """The template's cloth material: the one whose _Create_main_texture slot is populated."""
    for o in env.objects:
        if o.type.name != "Material":
            continue
        t = o.read_typetree()
        if (t.get("m_Shader") or {}).get("m_PathID") is None:
            continue
        for k, v in t.get("m_SavedProperties", {}).get("m_TexEnvs", []):
            if k == "_Create_main_texture" and (v.get("m_Texture") or {}).get("m_PathID"):
                return o, t
    return None, None


def tex_name(env, pid):
    for o in env.objects:
        if o.path_id == pid and o.type.name == "Texture2D":
            return o.read_typetree().get("m_Name")
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", required=True, choices=sorted(PARTS))
    ap.add_argument("--template", required=True)
    ap.add_argument("--fit", required=True)
    ap.add_argument("--tex", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ab-name", default=None)
    ap.add_argument("--keep-outline", action="store_true",
                    help="keep the template's *_line renderer (vanilla outline pass)")
    a = ap.parse_args()

    cfg = PARTS[a.part]
    ab_name = a.ab_name or ("chara/MOD/hanabi/hair/hanabi_hair_%s.unity3d" % a.part)
    fit = json.load(open(a.fit, encoding="utf-8"))

    env = UnityPy.load(a.template)
    print("BUILD> template %s: %d objects" % (os.path.basename(a.template), len(list(env.objects))))

    root = find_go(env, cfg["root"])
    if root is None:
        sys.exit("template prefab %s not found" % cfg["root"])

    mat_o, mat_t = material_cloth(env)
    if mat_o is None:
        sys.exit("no material with _Create_main_texture in the template")
    texenv = {k: (v.get("m_Texture") or {}).get("m_PathID") for k, v in
              mat_t["m_SavedProperties"]["m_TexEnvs"]}
    main_tex = tex_name(env, texenv["_Create_main_texture"])
    mask_names = {}
    for key in ("_Main_color_mask", "_Detail_mask_01", "_Detail_mask_02", "_Normal_map",
                "_Texture2", "_liquidmask", "_Lamp", "_Mat_cap_01", "_Mat_cap_02",
                "_Mat_cap_03", "_Matcap_mask"):
        pid = texenv.get(key)
        mask_names[key] = tex_name(env, pid) if pid else None
    print("BUILD> cloth material %-22s main tex %s" % (mat_t.get("m_Name"), main_tex))

    # UnityPy re-reads the ORIGINAL bytes on every read_typetree(), so each object may be
    # read+written exactly once. Everything a single object needs is done in one pass, and
    # the mesh replacement stays the LAST touch on a mesh (nothing re-reads a mesh later).

    # 1) renderer -> the cloth material (before pruning, so the closure keeps it)
    main_go = find_go(env, cfg["main"])
    line_go = find_go(env, cfg["line"])
    if main_go is None:
        sys.exit("mesh node %s not found in the prefab" % cfg["main"])
    smr_o, smr_t = smr_of_go(env, main_go.path_id)
    if smr_o is None:
        sys.exit("no SkinnedMeshRenderer on %s" % cfg["main"])
    tgt_bones = None
    smr_t["m_Materials"] = [{"m_FileID": 0, "m_PathID": mat_o.path_id}]
    smr_o.save_typetree(smr_t)
    # the outline renderer renders a collapsed mesh, so its hair-shader material (and the 2K
    # detail maps behind it) would only inflate the bundle: point it at the hair material too
    if not a.keep_outline and line_go is not None:
        line_smr, line_t = smr_of_go(env, line_go.path_id)
        if line_smr is not None:
            line_t["m_Materials"] = [{"m_FileID": 0, "m_PathID": mat_o.path_id}]
            line_smr.save_typetree(line_t)
    smr_by_mesh = WM.build_smr_maps(env)
    tgt_bones = smr_by_mesh.get((smr_t.get("m_Mesh") or {}).get("m_PathID"))
    if not tgt_bones:
        sys.exit("cannot resolve the SMR bone list of %s" % cfg["main"])
    print("BUILD> SMR bones %s" % tgt_bones)

    # 1b) ChaCustomHairComponent.rendHair / rendLines are Renderer[] — the game pushes the
    #     character's hair colour through these renderers' materials, and the hair-physics setup
    #     walks them as Renderers. Filling them with Material PPtrs (a type-confused reference)
    #     survives the asset load and then faults natively inside ChangeHairBack, so they must
    #     name the two SkinnedMeshRenderers. The colour writes land on our cloth material anyway,
    #     because that is what the renderers' m_Materials point at.
    line_smr_id = None
    if not a.keep_outline and line_go is not None:
        line_smr, _ = smr_of_go(env, line_go.path_id)
        if line_smr is not None:
            line_smr_id = line_smr.path_id
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        mt_mb = o.read_typetree()
        if "rendHair" not in mt_mb:
            continue
        mt_mb["rendHair"] = [{"m_FileID": 0, "m_PathID": smr_o.path_id}]
        if "rendLines" in mt_mb and line_smr_id is not None:
            mt_mb["rendLines"] = [{"m_FileID": 0, "m_PathID": line_smr_id}]
        o.save_typetree(mt_mb)
        print("BUILD> hair component %d: rendHair/rendLines -> renderers %s/%s"
              % (o.path_id, smr_o.path_id, line_smr_id))

    # 2) the cloth material becomes the hair material
    mt = mat_o.read_typetree()
    mt["m_Name"] = cfg["new_mat"]
    props = mt["m_SavedProperties"]
    white = {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}
    for k, v in props["m_Colors"]:
        if k in ("_Main_color_01", "_Main_color_02", "_Main_color_03", "_Main_color_04",
                 "_Color", "_BaseColor"):
            v.update(white)
        elif k in ("_Rim_main_color", "_Rim_shadow_color", "_EmissionColor"):
            v.update({"r": 0.0, "g": 0.0, "b": 0.0, "a": 0.0})
    # _Cull 0 = double sided: the hair is a set of thin open shell cards
    # matcap off: the hair must not pick up the cloth's glossy cap
    props["m_Floats"] = [[k, (0.0 if k in ("_Cull", "_Matcaponoff", "_Matcap_power_03") else v)]
                         for k, v in props["m_Floats"]]
    mat_o.save_typetree(mt)

    # 3) renames (one pass per GameObject)
    renames = {cfg["root"]: cfg["new_root"], cfg["main"]: cfg["new_mesh"]}
    if line_go is not None:
        renames[cfg["line"]] = cfg["new_mesh"] + "_line"
    for old, new in renames.items():
        go = find_go(env, old)
        if go is None:
            print("BUILD> warning: rename target %s missing" % old)
            continue
        t = go.read_typetree()
        t["m_Name"] = new
        go.save_typetree(t)

    # 4) Two passes are required. UnityPy computes a dependency closure from the ORIGINAL
    #    bytes, so an in-memory prune still sees the template's renderer -> template hair
    #    material -> its 2K textures and keeps ~1.2 MB of dead weight. So: write the edited
    #    file out to scratch, reload it, and prune against the real references.
    tmp_edit = tempfile.mkdtemp(prefix="hair_edit_", dir=os.path.dirname(os.path.abspath(a.out)))
    scratch = os.path.join(tmp_edit, "hair_edit_%s.unity3d" % a.part)
    HP.save(env, scratch)

    env = UnityPy.load(scratch)
    shutil.rmtree(tmp_edit, ignore_errors=True)
    # UnityPy names the saved bundle after the loaded file's basename and HP.save picks the
    # largest *.unity3d in its temp dir: give the reloaded env the final name, or the save
    # lands as "hair_edit_f.unity3d" and looks like it produced nothing.
    bf = list(env.files.values())[0]
    env.files = {os.path.basename(a.out): bf}
    root = find_go(env, cfg["new_root"])
    if root is None:
        sys.exit("prefab %s missing after the edit pass" % cfg["new_root"])
    mat_o = None
    for o in env.objects:
        if o.type.name == "Material" and o.read_typetree().get("m_Name") == cfg["new_mat"]:
            mat_o = o
            break
    if mat_o is None:
        sys.exit("material %s missing after the edit pass" % cfg["new_mat"])
    keep = HP.dependency_closure(env, [root.path_id])
    keep |= HP.dependency_closure(env, [mat_o.path_id])
    keep |= {o.path_id for o in env.objects if o.type.name == "AssetBundle"}
    sf = HP.serialized_file(env)
    removed = [pid for pid in sf.objects if pid not in keep]
    for pid in removed:
        del sf.objects[pid]
    print("BUILD> keep %d objects (removed %d)" % (len(sf.objects), len(removed)))

    # 5) meshes: main = the hair, outline = collapsed (unless kept)
    WM.replace_mesh(env, cfg["main"], fit, tgt_bones, None)
    if line_go is not None and not a.keep_outline:
        WM.replace_mesh(env, cfg["line"], collapse_fit(tgt_bones), tgt_bones, None)

    # 6) textures: the hair atlas into the main slot, every mask neutralised
    solids = []
    for key, fill in (("_Main_color_mask", "FF0000"), ("_Detail_mask_01", "000000"),
                      ("_Detail_mask_02", "000000"), ("_Normal_map", "8080FF"),
                      ("_Texture2", "000000"), ("_liquidmask", "000000"),
                      ("_Lamp", "000000"), ("_Mat_cap_01", "000000"),
                      ("_Mat_cap_02", "000000"), ("_Mat_cap_03", "000000"),
                      ("_Matcap_mask", "000000")):
        if mask_names.get(key):
            solids.append("%s=%s" % (mask_names[key], fill))
    cab = "CAB-" + "".join(random.choice("0123456789abcdef") for _ in range(25))
    HP.process_textures(env, cab, solids, ["%s=%s" % (main_tex, a.tex)], [])

    # 7) AssetBundle name + container follow the prefab rename
    for o in env.objects:
        if o.type.name != "AssetBundle":
            continue
        ab = o.read_typetree()
        ab["m_AssetBundleName"] = ab_name
        # m_Name is the *internal* bundle name: Unity uses it as part of the package
        # identity, and both hair bundles are cut from the same template, so leaving the
        # template's name would make the pair collide ("已经加载了同名包" -> 模型不出现)
        ab["m_Name"] = ab_name
        ab["m_Container"] = [[p.replace(cfg["root"], cfg["new_root"]), i]
                             for p, i in ab.get("m_Container", [])
                             if i.get("asset", {}).get("m_PathID") in sf.objects]
        HP.rebuild_preload(env, ab, set(sf.objects))
        o.save_typetree(ab)
        print("BUILD> AB %s: %d container entries" % (ab_name, len(ab["m_Container"])))

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    # deleting objects is a plain dict operation: nothing else tells UnityPy this file must
    # be written again, so mark both the serialized file and the bundle
    sf.mark_changed()
    for f in env.files.values():
        f.mark_changed()
    path = HP.save(env, a.out)
    HP.rename_cabs(path)
    print("BUILD> wrote %s %.2f MB" % (path, os.path.getsize(path) / 1e6))

    chk = UnityPy.load(path)
    for o in chk.objects:
        if o.type.name == "Mesh":
            t = o.read_typetree()
            print("BUILD> mesh %-28s verts %5d tris %5d" % (
                t.get("m_Name"), t.get("m_VertexData", {}).get("m_VertexCount"),
                len(t.get("m_IndexBuffer") or []) // 6))
        elif o.type.name == "Material":
            t = o.read_typetree()
            print("BUILD> mat  %-28s shader %s" % (t.get("m_Name"),
                                                   (t.get("m_Shader") or {}).get("m_PathID")))
        elif o.type.name == "Texture2D":
            t = o.read_typetree()
            print("BUILD> tex  %-28s %dx%d" % (t.get("m_Name"), t.get("m_Width"), t.get("m_Height")))
        elif o.type.name == "SkinnedMeshRenderer":
            t = o.read_typetree()
            print("BUILD> smr  bones %d mats %d" % (len(t.get("m_Bones", [])), len(t.get("m_Materials", []))))


if __name__ == "__main__":
    main()