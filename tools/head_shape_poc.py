# -*- coding: utf-8 -*-
"""Proof-of-route: patch the face-shape table inside the installed head bundle.

The head list row (bo_head col 7) names a TextAsset that the game loads *from the item's own
bundle*, then `HumanFace.InitShapeFace(bundle, asset, bone, sex)` builds ShapeHeadInfoFemale from
it. So a head mod can rebake the neutral face by rewriting that table. This script does the
minimal version: keep every slider curve intact, shift a couple of bones, and see whether the
game's own bones follow (head bundle stays byte-length identical, only float payload changes).

usage: python tools/head_shape_poc.py --in <bundle> --out <bundle> --set FaceUp_ty:pos:y:0.03 ...
"""
import argparse
import os
import struct
import sys

import UnityPy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import head_shape


def find_table(env, want="cf_anmShapeHead_00"):
    for o in env.objects:
        if o.type.name != "TextAsset":
            continue
        d = o.read()
        if getattr(d, "m_Name", "") == want:
            return o, d
    return None, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", dest="dst", required=True)
    ap.add_argument("--set", action="append", default=[],
                    help="bone:pos|rot|scl:axis:value   e.g. cf_J_FaceUp_ty:pos:y:0.03")
    ap.add_argument("--asset", default="cf_anmShapeHead_00")
    a = ap.parse_args()

    env = UnityPy.load(a.src)
    obj, ta = find_table(env, a.asset)
    if obj is None:
        print("no TextAsset", a.asset); return 1
    raw = ta.m_Script if hasattr(ta, "m_Script") else ta.script
    if isinstance(raw, str):
        raw = raw.encode("utf-8", "surrogateescape")
    print("table %s bytes=%d" % (a.asset, len(raw)))
    t = head_shape.ShapeTable.load_bytes(bytes(raw))

    deltas = {}
    for spec in a.set:
        bone, kind, axis, val = spec.split(":")
        axis = "xyz".index(axis)
        v = float(val)
        d = deltas.setdefault(bone, [[0.0] * 3, [0.0] * 3, None])
        if kind == "pos":
            d[0][axis] += v
        elif kind == "rot":
            d[1][axis] += v
        elif kind == "scl":
            if d[2] is None:
                d[2] = [1.0, 1.0, 1.0]
            d[2][axis] *= v
        else:
            raise SystemExit("bad kind " + kind)

    for b in t.blocks:
        if b.name not in deltas:
            continue
        dp, dr, ds = deltas[b.name]
        ns = []
        for p, r, sc in b.samples:
            ns.append((tuple(p[i] + dp[i] for i in range(3)),
                       tuple(r[i] + dr[i] for i in range(3)),
                       tuple(sc[i] * ds[i] for i in range(3)) if ds else sc))
        b.samples = ns
        print("  baked %-22s n=%d  dpos=%s drot=%s dscl=%s" % (b.name, len(ns), dp, dr, ds))
    for nm in deltas:
        if t.bone(nm) is None:
            print("  ! not in table:", nm)

    out = t.dumps()
    print("new bytes=%d  %s" % (len(out), "same-size" if len(out) == len(raw) else "SIZE CHANGED"))
    if hasattr(ta, "m_Script"):
        ta.m_Script = out.decode("utf-8", "surrogateescape")
    else:
        ta.script = out.decode("utf-8", "surrogateescape")
    ta.save()

    os.makedirs(os.path.dirname(os.path.abspath(a.dst)), exist_ok=True)
    with open(a.dst, "wb") as f:
        f.write(env.file.save(packer="original"))
    print("wrote", a.dst, os.path.getsize(a.dst))

    # verify round-trip
    env2 = UnityPy.load(a.dst)
    _, ta2 = find_table(env2, a.asset)
    raw2 = ta2.m_Script if hasattr(ta2, "m_Script") else ta2.script
    if isinstance(raw2, str):
        raw2 = raw2.encode("utf-8", "surrogateescape")
    print("verify: readback=%d match=%s" % (len(raw2), bytes(raw2) == out))
    return 0


if __name__ == "__main__":
    sys.exit(main())