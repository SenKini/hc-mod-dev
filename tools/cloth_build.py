# -*- coding: utf-8 -*-
"""Build the shipping clothing bundle from the fitted meshes.

Steps (all in one UnityPy session, since read_typetree() always re-reads the original
bytes - a second pass silently undoes the first):
  1. write every renderer's mesh from a fit json (hc_write_mesh.replace_mesh)
  2. collapse meshes that must not be visible (vanilla-only parts)
  3. replace the main texture with the garment's PNG
  4. neutralise the parameter textures: ColorMask all red (=everything in Color01),
     DetailMasks black, normal map flat, liquid mask black
  5. set defMainColor01..04 to white so the PNG is shown unmodified
  6. rename the AssetBundle + CAB to the mod's own names

usage:
  python tools/cloth_build.py --template work/pkg/top_tpl.unity3d \
      --mesh o_cf_top_parker01a:work/fit/top/fit_a.json \
      --mesh o_cf_top_parker01a_sk:work/fit/top/fit_a_sk.json \
      --collapse o_cf_top_eri \
      --tex t_cf_top_parker01:work/art/tex/tex_00.png \
      --solid t_cf_top_parker01mc=FF0000 --solid t_cf_top_parker01md=000000 \
      --ab-name chara/MOD/hanabi/cloth/hanabi_top01.unity3d --out work/pkg/hanabi_top01.unity3d
"""
import argparse
import json
import os
import sys

import UnityPy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "ab"))
import hc_package as HP
import hc_write_mesh as WM

COLLAPSE_POS = (0.0, -8.0, 0.0)


def collapse_fit(bones):
    """A degenerate mesh: three coincident vertices, invisible and harmless."""
    return {
        "positions": [list(COLLAPSE_POS)] * 3,
        "uv0": [[0.0, 0.0], [0.0, 0.0], [0.0, 0.0]],
        "triangles": [[0, 1, 2]],
        "weights4": [[[1.0, "cf_j_hips"], [0.0, "cf_j_hips"], [0.0, "cf_j_hips"], [0.0, "cf_j_hips"]]] * 3,
        "bones": bones,
    }


def inset_fit(fit, eps):
    """Same garment, pushed `eps` along -normal: a hidden backup for a spare renderer."""
    sys.path.insert(0, HERE)
    import numpy as np
    from mw.core import mesh as hm

    V = np.array(fit["positions"], dtype=float)
    T = np.array(fit["triangles"], dtype=np.int64)
    n = hm.vertex_normals(V, T)
    out = dict(fit)
    out["positions"] = (V - n * eps).tolist()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True, help="pruned template bundle (work/pkg/*_tpl.unity3d)")
    ap.add_argument("--mesh", action="append", default=[], help="meshName:fit.json")
    ap.add_argument("--mesh-inset", action="append", default=[],
                    help="meshName:fit.json:eps_m - write the garment eps inside itself (spare renderer)")
    ap.add_argument("--collapse", action="append", default=[], help="meshName to collapse to nothing")
    ap.add_argument("--tex", action="append", default=[], help="textureName:path.png")
    ap.add_argument("--solid", action="append", default=[], help="textureName=RRGGBB")
    ap.add_argument("--white-colors", action="store_true",
                    help="set defMainColor01..04 to white (show the PNG as authored)")
    ap.add_argument("--ab-name", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    env = UnityPy.load(a.template)
    smr_by_mesh = WM.build_smr_maps(env)

    jobs = []
    for spec in a.mesh:
        name, _, path = spec.partition(":")
        fit = json.load(open(path, encoding="utf-8"))
        jobs.append((name, fit))
    for spec in a.mesh_inset:
        name, path, eps = spec.split(":")
        fit = json.load(open(path, encoding="utf-8"))
        jobs.append((name, inset_fit(fit, float(eps))))
    for name in a.collapse:
        jobs.append((name, None))

    main_hashes = main_pose = None
    for name, fit in jobs:
        target, tree = WM.find_mesh(env, name)
        if target is None:
            sys.exit("mesh not found: " + name)
        pose = None
        hashes = tree.get("m_BoneNameHashes")
        if main_hashes is None:
            main_hashes, main_pose = hashes, tree.get("m_BindPose")
        elif hashes == main_hashes and tree.get("m_BindPose") != main_pose:
            pose = main_pose
        tgt_bones = smr_by_mesh.get(target.path_id) or (fit or {}).get("bones")
        if fit is None:
            fit = collapse_fit(tgt_bones)
        WM.replace_mesh(env, name, fit, tgt_bones, pose)

    # textures: main PNG + neutral parameter maps
    pngs = []
    for spec in a.tex:
        name, _, path = spec.partition(":")
        pngs.append("%s=%s" % (name, path))
    solids = list(a.solid)
    cab = "CAB-mod" + "0" * 25
    if pngs or solids:
        HP.process_textures(env, cab, solids, pngs, [])

    if a.white_colors:
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                t = o.read_typetree()
            except Exception:
                continue
            if "defMainColor01" not in t:
                continue
            for k in ("defMainColor01", "defMainColor02", "defMainColor03", "defMainColor04"):
                if k in t:
                    t[k] = {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}
            o.save_typetree(t)
            print("BUILD> %s colors -> white" % t.get("m_Name") or "component")

    for o in env.objects:
        if o.type.name == "AssetBundle":
            ab = o.read_typetree()
            ab["m_AssetBundleName"] = a.ab_name
            o.save_typetree(ab)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    tmpdir = os.path.join("work", "_tmp_build")
    os.makedirs(tmpdir, exist_ok=True)
    path = HP.save(env, a.out)
    HP.rename_cabs(path)
    print("BUILD> wrote %s %.2f MB" % (path, os.path.getsize(path) / 1e6))

    # verify
    chk = UnityPy.load(path)
    for o in chk.objects:
        if o.type.name == "Mesh":
            t = o.read_typetree()
            if t.get("m_Name") in {n for n, _ in jobs}:
                print("BUILD> verify mesh %-26s verts %5d" % (t["m_Name"], t["m_VertexData"]["m_VertexCount"]))
        elif o.type.name == "Texture2D":
            t = o.read_typetree()
            print("BUILD> verify tex  %-26s %dx%d fmt %d" % (t["m_Name"], t["m_Width"], t["m_Height"],
                                                             t["m_TextureFormat"]))
    for o in chk.objects:
        if o.type.name == "AssetBundle":
            print("BUILD> verify ab   %s (%d entries)" % (o.read_typetree()["m_AssetBundleName"],
                                                          len(o.read_typetree()["m_Container"])))


if __name__ == "__main__":
    main()
