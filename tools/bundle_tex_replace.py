# -*- coding: utf-8 -*-
"""Replace named Texture2D objects inside an AssetBundle, keeping every reference intact.

The textures are rewritten as RGBA32 in place (same object, same PathID, same name) because
`Texture2D.set_image` follows the template's format and its DXT/BC branch silently writes wrong
bytes without an etcpak encoder.

usage:
  python tools/bundle_tex_replace.py --bundle in.unity3d --out out.unity3d \
      --tex cf_face_00_t=path.png [--tex name=path.png ...]
"""
import argparse
import os
import shutil
import sys
import tempfile

import UnityPy
from PIL import Image


def png_bytes(img):
    w, h = img.size
    raw = img.tobytes("raw", "RGBA")
    stride = w * 4
    return w, h, b"".join(raw[y * stride:(y + 1) * stride] for y in range(h - 1, -1, -1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tex", action="append", default=[], help="name=path.png")
    ap.add_argument("--format", type=int, default=4)
    a = ap.parse_args()
    wants = {}
    for spec in a.tex:
        name, _, path = spec.partition("=")
        if not path:
            sys.exit("bad --tex %r" % spec)
        wants[name.strip()] = path.strip()

    env = UnityPy.load(a.bundle)
    done = set()
    for o in env.objects:
        if o.type.name != "Texture2D":
            continue
        d = o.read_typetree()
        name = d.get("m_Name")
        if name not in wants:
            continue
        img = Image.open(wants[name]).convert("RGBA")
        w, h, data = png_bytes(img)
        old = (d.get("m_Width"), d.get("m_Height"), d.get("m_TextureFormat"))
        d["m_Width"], d["m_Height"] = w, h
        d["m_TextureFormat"] = a.format
        d["m_CompleteImageSize"] = len(data)
        d["image data"] = data
        if "m_MipMap" in d:
            d["m_MipMap"] = False
        if "m_MipCount" in d:
            d["m_MipCount"] = 1
        sd = d.get("m_StreamData")
        if isinstance(sd, dict):
            sd["path"], sd["offset"], sd["size"] = "", 0, 0
        o.save_typetree(d)
        print("TEX> %-24s %sx%s fmt%s -> %dx%d fmt%d (%d B)" % (name, old[0], old[1], old[2], w, h,
                                                                a.format, len(data)))
        done.add(name)

    missing = set(wants) - done
    if missing:
        sys.exit("textures not found in bundle: %s" % sorted(missing))

    scratch = tempfile.mkdtemp(prefix="texrep_")
    env.save(pack="lz4", out_path=scratch)
    produced = [os.path.join(scratch, f) for f in os.listdir(scratch) if f.endswith(".unity3d")]
    if not produced:
        sys.exit("save produced no bundle")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    shutil.copyfile(max(produced, key=os.path.getsize), a.out)
    shutil.rmtree(scratch, ignore_errors=True)
    print("TEX> saved %s %d B" % (a.out, os.path.getsize(a.out)))


if __name__ == "__main__":
    main()