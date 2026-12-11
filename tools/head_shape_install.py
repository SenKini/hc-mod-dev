# -*- coding: utf-8 -*-
"""Rebake a head item's face-shape table with a per-bone delta.

Why: `bo_head` rows carry (bundle, prefab, shapeTable) and the game hands that pair to
`HumanFace.InitShapeFace(bundle, asset, headBone, sex)` **when the character is built**. The table
is the whole face shape: 25 absolute local-TRS samples per driven bone, sample k sitting at slider
value v = k/24. Adding a per-bone delta to every sample keeps every slider's excursion intact while
moving the neutral face, so a head mod can ship its own face shape without touching geometry.

The asset keeps the stock name `cf_anmShapeHead_00`: an AssetBundle resolves assets through its
*container* map, which is built from the asset path, not from `m_Name`. Renaming the TextAsset alone
leaves the container pointing at the old name, so `LoadAsset(newName)` silently fails and the game
keeps the stock table — which looks exactly like "the item table is ignored".

usage:
  python tools/head_shape_install.py --bundle <head.unity3d> --list <000_xxx.unity3d> \
      --out-dir out/hc/shape/fit --delta out/hc/fit/delta_hanabi.json
"""
import argparse
import json
import os
import sys

import UnityPy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ab"))
import head_shape
import hc_list


def apply_delta(table, delta, verbose=True):
    touched = []
    for b in table.blocks:
        if b.name not in delta:
            continue
        d = delta[b.name]
        dp, dr = d[0:3], d[3:6]
        ds = d[6:9] if len(d) >= 9 else None
        ns = []
        for p, r, s in b.samples:
            ns.append((tuple(p[i] + dp[i] for i in range(3)),
                       tuple(r[i] + dr[i] for i in range(3)),
                       tuple(s[i] * ds[i] for i in range(3)) if ds and any(x != 1.0 for x in ds) else s))
        b.samples = ns
        touched.append(b.name)
    missing = [k for k in delta if table.bone(k) is None]
    if verbose:
        print("  baked %d bones%s" % (len(touched), ("  ! not in table: %s" % missing) if missing else ""))
    return touched, missing


def patch_bundle(src, dst, asset, delta):
    env = UnityPy.load(src)
    ta = None
    for o in env.objects:
        if o.type.name != "TextAsset":
            continue
        d = o.read()
        if getattr(d, "m_Name", "") == asset:
            ta = d
            break
    if ta is None:
        raise SystemExit("no TextAsset %s in %s" % (asset, src))
    raw = ta.m_Script if hasattr(ta, "m_Script") else ta.script
    if isinstance(raw, str):
        raw = raw.encode("utf-8", "surrogateescape")
    t = head_shape.ShapeTable.load_bytes(bytes(raw))
    apply_delta(t, delta)
    out = t.dumps()
    ta.m_Script = out.decode("utf-8", "surrogateescape")
    ta.save()
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    open(dst, "wb").write(env.file.save(packer="original"))
    # verify bytes + container/asset name agreement
    env2 = UnityPy.load(dst)
    got = None
    for o in env2.objects:
        if o.type.name == "TextAsset":
            d = o.read()
            if getattr(d, "m_Name", "") == asset:
                got = d.m_Script if hasattr(d, "m_Script") else d.script
    if isinstance(got, str):
        got = got.encode("utf-8", "surrogateescape")
    ok = got is not None and bytes(got) == out
    in_container = asset in env2.container
    print("  bundle -> %s (%d B) asset=%s table=%d B bytes_ok=%s in_container=%s"
          % (dst, os.path.getsize(dst), asset, len(out), ok, in_container))
    if not in_container:
        raise SystemExit("asset %s is not in the bundle container - LoadAsset would fail" % asset)
    return dst


def patch_list(src, dst, asset, col=7):
    env = UnityPy.load(src)
    done = False
    for o in env.objects:
        if o.type.name != "TextAsset":
            continue
        d = o.read()
        nm = getattr(d, "m_Name", "")
        if not nm.startswith("bo_head["):
            continue
        raw = d.m_Script if hasattr(d, "m_Script") else d.script
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "surrogateescape")
        ld, used = hc_list.ListData.decode(bytes(raw))
        for r in ld.rows:
            old = r["values"][col]
            r["values"][col] = asset
            print("  row %s col%d %r -> %r" % (r["id"], col, old, asset))
        d.m_Script = ld.encode().decode("utf-8", "surrogateescape")
        d.save()
        done = True
    if not done:
        raise SystemExit("no bo_head row in " + src)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    open(dst, "wb").write(env.file.save(packer="original"))
    print("  list -> %s (%d B)" % (dst, os.path.getsize(dst)))
    return dst


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--list", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--asset", default="cf_anmShapeHead_00")
    ap.add_argument("--delta", required=True, help="json: {bone: [dpx,dpy,dpz, drx,dry,drz, dsx,dsy,dsz]}")
    a = ap.parse_args()

    delta = json.load(open(a.delta, encoding="utf-8"))
    delta = {k: v for k, v in delta.items() if not k.startswith("_")}
    print("delta bones: %d" % len(delta))
    bdst = os.path.join(a.out_dir, os.path.basename(a.bundle))
    ldst = os.path.join(a.out_dir, os.path.basename(a.list))
    patch_bundle(a.bundle, bdst, a.asset, delta)
    patch_list(a.list, ldst, a.asset)


if __name__ == "__main__":
    main()