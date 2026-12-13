# -*- coding: utf-8 -*-
"""Reorder a mesh's blendshape channels into the channel order of a reference bundle.

Why: HC drives face pieces by channel *index* in some paths (a pattern table baked from the stock
mesh), so a mod mesh whose channels were authored in a different order receives the wrong delta at a
given index even though every channel *name* exists. This tool makes the order identical, moving the
frame data with the channel, so index N means the same thing on both meshes.

What it does, per selected mesh:
  * reads the channel list of the same-named mesh in --ref;
  * rebuilds the shape frame pool in reference order (channel -> its frames -> its vertices), so no
    frame data is lost, deduplicated or shared differently;
  * rewrites frameIndex/frameCount per channel and reorders fullWeights (the per-channel default
    weight) to match, taking the reference weight for the same channel name when available;
  * writes the bundle and verifies by re-reading: channel name list must equal the reference, and
    every channel must still carry exactly the same frame payload (vertex index + delta multiset) as
    before the rewrite;
  * is idempotent: a mesh already in reference order is left untouched and reported as such, and a
    second pass over the output writes no different bytes in the channel block.

usage:
  py tools/bs_channel_reorder.py --bundle in.unity3d --ref oo_base.unity3d --out out.unity3d \
     [--mesh cf_O_eyelash_up]... [--all] [--dry-run] [--report r.json]
"""
import argparse
import copy
import io
import json
import os
import sys

import UnityPy

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "ab"))

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")


def _tree(obj):
    return obj.read_typetree()


def mesh_map(path):
    """name -> (object, typetree) for every Mesh that carries shape channels."""
    env = UnityPy.load(path)
    out = {}
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        try:
            t = _tree(o)
        except Exception:
            continue
        nm = t.get("m_Name", "")
        if t.get("m_Shapes", {}).get("channels"):
            out[nm] = (o, t)
    return env, out


def channel_payload(t, ch):
    """Frame payload of one channel as a comparable structure (index + delta per vertex)."""
    sh = t["m_Shapes"]
    verts = sh["vertices"]
    shapes = sh["shapes"]
    i0 = ch["frameIndex"]
    cnt = ch.get("frameCount", 1)
    frames = []
    for f in shapes[i0:i0 + cnt]:
        v0 = f["firstVertex"]
        n = f["vertexCount"]
        vs = []
        for v in verts[v0:v0 + n]:
            p = v["vertex"]
            vs.append((int(v["index"]), round(p["x"], 7), round(p["y"], 7), round(p["z"], 7)))
        frames.append(tuple(sorted(vs)))
    return tuple(frames)


def reorder_tree(t, ref_channels, ref_weights=None, verbose=True):
    """Rebuild the shape pool of `t` in reference channel order. Returns (changed, info)."""
    sh = t["m_Shapes"]
    chans = sh["channels"]
    shapes = sh["shapes"]
    verts = sh["vertices"]
    weights = sh.get("fullWeights") or []
    names = [c["name"] for c in chans]
    ref_names = [c["name"] for c in ref_channels]
    if names == ref_names:
        return False, {"reason": "already in reference order"}
    if sorted(names) != sorted(ref_names):
        raise SystemExit("channel name sets differ: %s vs %s"
                         % (sorted(set(names) - set(ref_names)), sorted(set(ref_names) - set(names))))

    new_verts, new_shapes, new_chans, new_weights = [], [], [], []
    for ci, rc in enumerate(ref_channels):
        old_i = names.index(rc["name"])
        ch = chans[old_i]
        i0 = ch["frameIndex"]
        cnt = ch.get("frameCount", 1)
        first_shape = len(new_shapes)
        for f in shapes[i0:i0 + cnt]:
            v0 = f["firstVertex"]
            n = f["vertexCount"]
            first_vert = len(new_verts)
            new_verts.extend(verts[v0:v0 + n])
            nf = dict(f)
            nf["firstVertex"] = first_vert
            new_shapes.append(nf)
        nc = dict(ch)
        nc["frameIndex"] = first_shape
        nc["frameCount"] = cnt
        new_chans.append(nc)
        if ref_weights is not None and old_i < len(weights):
            new_weights.append(ref_weights[ci] if ci < len(ref_weights) else weights[old_i])
        elif old_i < len(weights):
            new_weights.append(weights[old_i])

    sh["vertices"] = new_verts
    sh["shapes"] = new_shapes
    sh["channels"] = new_chans
    if weights:
        sh["fullWeights"] = new_weights
    info = {"from": names, "to": [c["name"] for c in new_chans],
            "channels": len(new_chans), "frames": len(new_shapes), "vertices": len(new_verts)}
    if verbose:
        print("  reorder: %d channels, %d frames, %d vertex records"
              % (len(new_chans), len(new_shapes), len(new_verts)))
    return True, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--out")
    ap.add_argument("--mesh", action="append", default=[])
    ap.add_argument("--all", action="store_true", help="all meshes whose order differs from --ref")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report")
    a = ap.parse_args()

    ref_env, ref = mesh_map(a.ref)
    env, mod = mesh_map(a.bundle)
    targets = list(a.mesh)
    if a.all:
        targets = [nm for nm in mod
                   if nm in ref and [c["name"] for c in mod[nm][1]["m_Shapes"]["channels"]]
                   != [c["name"] for c in ref[nm][1]["m_Shapes"]["channels"]]]
        print("auto targets: %s" % targets)
    if not targets:
        raise SystemExit("no mesh selected (pass --mesh or --all)")

    rep = {"bundle": a.bundle, "ref": a.ref, "meshes": {}}
    changed_any = False
    for nm in targets:
        if nm not in mod:
            print("SKIP %s: not in bundle" % nm)
            continue
        if nm not in ref:
            print("SKIP %s: not in reference" % nm)
            continue
        obj, t = mod[nm]
        rref = ref[nm][1]["m_Shapes"]
        before = {c["name"]: channel_payload(t, c) for c in t["m_Shapes"]["channels"]}
        print("== %s" % nm)
        changed, info = reorder_tree(t, rref["channels"], rref.get("fullWeights"))
        rep["meshes"][nm] = {"changed": changed, **info}
        if not changed:
            continue
        # content check: every channel must still carry the same payload
        after = {c["name"]: channel_payload(t, c) for c in t["m_Shapes"]["channels"]}
        bad = [k for k in before if before[k] != after.get(k)]
        rep["meshes"][nm]["payload_identical"] = not bad
        rep["meshes"][nm]["payload_bad_channels"] = bad
        if bad:
            raise SystemExit("%s: channel payload changed for %s" % (nm, bad))
        if not a.dry_run:
            obj.save_typetree(t)
        changed_any = changed_any or not a.dry_run

    if a.dry_run or not changed_any:
        print("DRY-RUN / nothing to write")
    else:
        if not a.out:
            raise SystemExit("--out is required to write")
        data = env.file.save(packer="lz4")
        with open(a.out, "wb") as f:
            f.write(data)
        print("WROTE %s (%d B)" % (a.out, len(data)))
        # verify the written bundle
        _, chk = mesh_map(a.out)
        ok = True
        for nm, m in rep["meshes"].items():
            if not m.get("changed"):
                continue
            got = [c["name"] for c in chk[nm][1]["m_Shapes"]["channels"]]
            want = [c["name"] for c in ref[nm][1]["m_Shapes"]["channels"]]
            m["verify_order_matches_ref"] = got == want
            if got != want:
                ok = False
                print("VERIFY FAIL %s" % nm)
        rep["verify_ok"] = ok
        print("VERIFY %s" % ("ok" if ok else "FAILED"))
        # idempotency: second pass over the output must find nothing to do
        _, again = mesh_map(a.out)
        idem = True
        for nm, m in rep["meshes"].items():
            if not m.get("changed"):
                continue
            t2 = copy.deepcopy(again[nm][1])
            ch, _ = reorder_tree(t2, ref[nm][1]["m_Shapes"]["channels"], None, verbose=False)
            m["idempotent"] = not ch
            idem = idem and not ch
        rep["idempotent"] = idem
        print("IDEMPOTENT %s" % ("ok" if idem else "FAILED"))

    if a.report:
        json.dump(rep, open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("report " + a.report)


if __name__ == "__main__":
    main()
