# -*- coding: utf-8 -*-
"""Patch the shape table that lives in a *global* bundle (chara/oo_base.unity3d).

Only for the route test: proves that the shape table really drives the face bones at load time.
The item-level path (`bo_head` col 7 + the item bundle) cannot be exercised on a live human
because `HumanFace.InitShapeFace` only runs when the human is built.

usage: python tools/head_shape_patch_global.py --in <oo_base.unity3d> --out <patched.unity3d> \
           --delta <delta.json> [--asset cf_anmShapeHead_00]
"""
import argparse
import json
import os
import sys

import UnityPy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import head_shape
from head_shape_install import apply_delta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", dest="dst", required=True)
    ap.add_argument("--asset", default="cf_anmShapeHead_00")
    ap.add_argument("--delta", required=True)
    a = ap.parse_args()

    delta = {k: v for k, v in json.load(open(a.delta, encoding="utf-8")).items() if not k.startswith("_")}
    env = UnityPy.load(a.src)
    hit = 0
    for o in env.objects:
        if o.type.name != "TextAsset":
            continue
        d = o.read()
        if getattr(d, "m_Name", "") != a.asset:
            continue
        raw = d.m_Script if hasattr(d, "m_Script") else d.script
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "surrogateescape")
        t = head_shape.ShapeTable.load_bytes(bytes(raw))
        apply_delta(t, delta)
        out = t.dumps()
        if len(out) != len(raw):
            print("  size changed %d -> %d" % (len(raw), len(out)))
        d.m_Script = out.decode("utf-8", "surrogateescape")
        d.save()
        hit += 1
        print("  patched %s (%d B)" % (a.asset, len(out)))
    if not hit:
        raise SystemExit("asset not found: " + a.asset)
    os.makedirs(os.path.dirname(os.path.abspath(a.dst)), exist_ok=True)
    open(a.dst, "wb").write(env.file.save(packer="original"))
    print("wrote %s (%d B)" % (a.dst, os.path.getsize(a.dst)))

    env2 = UnityPy.load(a.dst)
    for o in env2.objects:
        if o.type.name != "TextAsset":
            continue
        d = o.read()
        if getattr(d, "m_Name", "") == a.asset:
            raw = d.m_Script if hasattr(d, "m_Script") else d.script
            if isinstance(raw, str):
                raw = raw.encode("utf-8", "surrogateescape")
            print("verify: table bytes=%d match=%s" % (len(raw), bytes(raw) == out))
    return 0


if __name__ == "__main__":
    sys.exit(main())