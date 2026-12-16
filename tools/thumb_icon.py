# -*- coding: utf-8 -*-
"""Replace one Texture2D inside a HC thumbnail bundle with an external PNG icon.

HC thumbnails are 128x128 DXT5 textures whose pixels live in the bundle's .resS
stream.  Re-encoding to DXT5 has no pure-python encoder, so instead the texture
is switched to inline RGBA32 (Unity texture format 4) with m_StreamData cleared.
Unity loads that fine and the Sprite/UI keeps pointing at the same Texture2D.

usage: thumb_icon.py <bundle> <textureName> <png> <outBundle> [--size N]
"""
import argparse, shutil, sys, tempfile, os
import UnityPy
from PIL import Image

RGBA32 = 4


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bundle")
    ap.add_argument("texture")
    ap.add_argument("png")
    ap.add_argument("out")
    ap.add_argument("--size", type=int, default=0, help="force NxN; default keep texture size")
    a = ap.parse_args()

    env = UnityPy.load(a.bundle)
    target = None
    for o in env.objects:
        if o.type.name != "Texture2D":
            continue
        if o.read_typetree().get("m_Name") == a.texture:
            target = o
            break
    if target is None:
        sys.exit("texture not found: %s" % a.texture)

    tree = target.read_typetree()
    w, h = tree["m_Width"], tree["m_Height"]
    if a.size:
        w = h = a.size

    img = Image.open(a.png).convert("RGBA")
    if img.size != (w, h):
        img = img.resize((w, h), Image.LANCZOS)
    img = img.transpose(Image.FLIP_TOP_BOTTOM)          # Unity stores bottom-up
    raw = img.tobytes()

    tree["m_Width"] = w
    tree["m_Height"] = h
    tree["m_TextureFormat"] = RGBA32
    tree["m_CompleteImageSize"] = len(raw)
    tree["m_MipCount"] = 1
    tree["m_IsReadable"] = False
    tree["m_StreamingMipmaps"] = False
    tree["image data"] = raw
    tree["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
    target.save_typetree(tree)

    # 写到输出目录下的临时子目录（用完删掉），不设固定暂存目录
    odir = os.path.dirname(os.path.abspath(a.out))
    os.makedirs(odir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".thumb_icon_", dir=odir)
    try:
        env.save(pack="lz4", out_path=tmp)
        cands = [os.path.join(tmp, f) for f in os.listdir(tmp)]
        produced = os.path.join(tmp, os.path.basename(a.bundle))
        if not os.path.exists(produced):
            if not cands:
                sys.exit("save produced no file")
            produced = cands[0]
        shutil.copyfile(produced, a.out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("wrote %s  (%d bytes, %dx%d RGBA32, %d raw)" % (a.out, os.path.getsize(a.out), w, h, len(raw)))


if __name__ == "__main__":
    main()
