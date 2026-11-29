# -*- coding: utf-8 -*-
"""Build a chara/thumb bundle holding one square icon, cut down to just that icon.

A custom list row points at (thumb AB, sprite name). Vanilla thumbs are 128x128 Sprites sharing
the bundle with a dozen other hairstyles, and their pixels live in the bundle's .resS stream.
This writes the icon into the texture that the named sprite actually uses, renames the pair,
drops every other object and rebuilds the preload table — the shipped bundle then carries two
sprites and two inline textures, with no reference to a .resS it will not carry.

Sprite order and texture order in the file are unrelated, so the pair must be resolved through
the sprite's own m_RD.texture: renaming "the first sprite" and "the first texture" independently
leaves the sprite pointing at another hairstyle's picture (the icon then never changes).

usage:
  python tools/build_thumb_bundle.py --icon assets/icon/x.png --sprite p_cf_top_hanabi01_thumb \
      --sprite-b p_cf_top_hanabi01_thumb_b --base <vanilla thumb bundle> \
      --ab-name chara/thumb/hanabi_top.unity3d --out work/out3/hanabi_top_thumb.unity3d
"""
import argparse
import os
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "ab"))
import UnityPy
from PIL import Image

import hc_package as HP


def pptr_ids(tree, out, depth=0):
    """Every internal PPtr pathID reachable from a typetree."""
    if depth > 8:
        return
    if isinstance(tree, dict):
        if "m_PathID" in tree and "m_FileID" in tree:
            if tree.get("m_FileID", 0) == 0 and tree.get("m_PathID"):
                out.add(tree["m_PathID"])
            return
        for v in tree.values():
            pptr_ids(v, out, depth + 1)
    elif isinstance(tree, list):
        for v in tree:
            pptr_ids(v, out, depth + 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--icon", required=True)
    ap.add_argument("--base", required=True, help="vanilla thumb bundle (chara/thumb/*.unity3d)")
    ap.add_argument("--sprite", required=True, help="name for the first icon pair")
    ap.add_argument("--sprite-b", default=None, help="name for the second (blurred) icon pair")
    ap.add_argument("--ab-name", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    env = UnityPy.load(a.base)
    # a thumb ships as a compressed bundle, so the AssetBundle object lives in the
    # SerializedFile nested one level down
    sf = HP.serialized_file(env)
    by_id = dict(sf.objects)
    ab = next(o for o in sf.objects.values() if o.type.name == "AssetBundle")
    img = Image.open(a.icon).convert("RGBA").transpose(Image.FLIP_TOP_BOTTOM)
    w, h = img.size
    names = [a.sprite, a.sprite_b or (a.sprite + "_b")]
    sprites = [o for o in sf.objects.values() if o.type.name == "Sprite"]
    print("icon %dx%d -> %s" % (w, h, ", ".join(names)))

    keep = {ab.path_id}
    pairs = []
    for i, name in enumerate(names):
        assert i < len(sprites), "base bundle has fewer sprites than requested names"
        sp = sprites[i]
        st = sp.read_typetree()
        tex = by_id.get(((st.get("m_RD") or {}).get("texture") or {}).get("m_PathID"))
        assert tex is not None and tex.type.name == "Texture2D", "sprite %r has no texture" % st.get("m_Name")
        tt = tex.read_typetree()
        print("  %s + %s -> %s" % (st.get("m_Name"), tt.get("m_Name"), name))
        st["m_Name"] = name
        st["m_RD"]["texture"] = {"m_FileID": 0, "m_PathID": tex.path_id}
        sp.save_typetree(st)
        tt["m_Name"] = name
        tt["m_Width"], tt["m_Height"] = w, h
        tt["m_CompleteImageSize"] = w * h * 4
        tt["m_TextureFormat"] = 4
        tt["m_MipCount"] = 1
        tt["m_ImageCount"] = 1
        tt["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
        tt["image data"] = img.tobytes()
        tex.save_typetree(tt)
        keep.update((sp.path_id, tex.path_id))
        pairs.append((sp.path_id, tex.path_id, name))

    # close over whatever the kept objects still point at (sprite metadata in practice)
    frontier = list(keep)
    while frontier:
        o = by_id.get(frontier.pop())
        if o is None or o.type.name == "AssetBundle":
            continue
        found = set()
        pptr_ids(o.read_typetree(), found)
        for pid in found - keep:
            if pid in by_id:
                keep.add(pid)
                frontier.append(pid)

    dropped = [pid for pid in sf.objects if pid not in keep]
    for pid in dropped:
        del sf.objects[pid]
    print("  dropped %d objects, kept %d" % (len(dropped), len(sf.objects)))

    abt = ab.read_typetree()
    abt["m_Name"] = a.ab_name
    abt["m_AssetBundleName"] = a.ab_name
    head = "/".join((abt["m_Container"][0][0] if abt["m_Container"] else "assets/thumbnail").split("/")[:-1])
    cont = []
    for sp_id, tex_id, name in pairs:
        for pid in (sp_id, tex_id):
            cont.append((head + "/" + name + ".png",
                         {"preloadIndex": 0, "preloadSize": 0,
                          "asset": {"m_FileID": 0, "m_PathID": pid}}))
    abt["m_Container"] = cont
    HP.rebuild_preload(env, abt)
    ab.save_typetree(abt)
    print("  container", [k.rsplit("/", 1)[-1] for k, _ in abt["m_Container"]])
    for f in env.files.values():
        f.mark_changed()
    path = HP.save(env, a.out)
    HP.rename_cabs(path)
    print("written %s (%d B)" % (path, os.path.getsize(path)))


if __name__ == "__main__":
    main()