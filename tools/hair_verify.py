# -*- coding: utf-8 -*-
"""Delivery gate: read the INSTALLED hair bundles back (mesh + material texture), re-measure
clearance against the game head/body and render the preview set.

This is deliberately reading the shipped files instead of the fit inputs: what ships is what
gets measured.

usage:
  python tools/hair_verify.py --game D:\\game_copy\\HC \
      --head work/hair/src/hc_face.npz --body work/hair/src/hc_body.npz \
      --head-bone work/hair/src/hc_head_bone.json \
      --out work/hair/out/verify --preview dist/Sparkle_Hair/preview
"""
import argparse
import json
import os
import subprocess
import sys

import numpy as np
import UnityPy
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "ab"))

MESHES = {"f": "hair_f_o_05_00", "b": "hair_b_o_08_00"}


def extract(bundle, out_dir, tag):
    """mesh npz + the material's main texture png, straight out of the shipped bundle."""
    os.makedirs(out_dir, exist_ok=True)
    npz = os.path.join(out_dir, tag + ".npz")
    r = subprocess.run([sys.executable, os.path.join(HERE, "geom_dump.py"), "dump",
                        bundle, MESHES[tag], npz], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode:
        sys.exit(r.stdout + r.stderr)
    fit = os.path.join(out_dir, tag + ".json")
    r = subprocess.run([sys.executable, os.path.join(HERE, "geom_npz_to_fit.py"),
                        bundle, MESHES[tag], npz, fit], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode:
        sys.exit(r.stdout + r.stderr)
    env = UnityPy.load(bundle)
    objs = {o.path_id: o for o in env.objects}
    tex_pid = None
    mat_info = {}
    for o in env.objects:
        if o.type.name != "Material":
            continue
        t = o.read_typetree()
        if not t.get("m_Name", "").startswith("cf_hair_%s_m_hanabi" % tag):
            continue
        fl = dict(t["m_SavedProperties"]["m_Floats"])
        mat_info = {"name": t["m_Name"], "cull": fl.get("_Cull"), "cutoff": fl.get("_Cutoff"),
                    "shader": (t.get("m_Shader") or {}).get("m_PathID")}
        for k, v in t["m_SavedProperties"]["m_TexEnvs"]:
            if k == "_Create_main_texture":
                tex_pid = (v.get("m_Texture") or {}).get("m_PathID")
    if tex_pid is None:
        sys.exit("no _Create_main_texture on the hair material in %s" % bundle)
    img = objs[tex_pid].read().image
    png = os.path.join(out_dir, tag + "_tex.png")
    img.save(png)
    print("VERIFY> %s mesh %s  texture %dx%d  %s -> %s"
          % (tag, MESHES[tag], img.size[0], img.size[1], mat_info, png))
    return fit, png, mat_info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", default=r"D:\game_copy\HC")
    ap.add_argument("--abdata", default=None,
                    help="verify a tree other than the installed one (e.g. dist/Sparkle_Hair/abdata)")
    ap.add_argument("--head", required=True)
    ap.add_argument("--body", required=True)
    ap.add_argument("--head-bone", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--preview", default=None)
    a = ap.parse_args()

    args = [sys.executable, os.path.join(HERE, "hair_check.py")]
    abdata = a.abdata or os.path.join(a.game, "abdata")
    infos = {}
    for tag in ("f", "b"):
        bundle = os.path.join(abdata, "chara", "MOD", "hanabi", "hair",
                              "hanabi_hair_%s.unity3d" % tag)
        if not os.path.exists(bundle):
            sys.exit("not installed: " + bundle)
        fit, png, info = extract(bundle, a.out, tag)
        infos[tag] = info
        args += ["--fit", fit, "--tex", png]
    args += ["--head", a.head, "--body", a.body, "--head-bone", a.head_bone,
             "--out", a.out + "/check"]
    if a.preview:
        os.makedirs(a.preview, exist_ok=True)
        args += ["--view", os.path.join(a.preview, "hair")]
    print("VERIFY>", " ".join(args[1:]))
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(r.stdout, r.stderr)
    if r.returncode:
        sys.exit("hair_check failed")
    json.dump(infos, open(os.path.join(a.out, "materials.json"), "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()