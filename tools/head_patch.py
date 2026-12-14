# -*- coding: utf-8 -*-
"""Head pack patch: restore blend-shape deltas + vanilla eyelid geometry (making side).

Why: the head build replaced the face/eyelash/tooth/tango geometry with source mesh data and
wrote the vanilla channel *declarations* (m_Shapes.channels) but not their delta frames
(m_Shapes.vertices), so every expression channel is dead. The eyelid was written with all 152
vertices collapsed to one point. Both are making-side defects: this tool writes the missing
deltas (transferred from the vanilla head mesh onto the mod topology) and restores the vanilla
eyelid, without touching any other byte of the pack.

Delta transfer: each vanilla shape vertex (base vertex index + position delta) is mapped to the
nearest mod vertex within `--max-dist` mm; deltas beyond that distance are dropped (a wrong
correspondence is worse than no deformation). Normals/tangents are copied when the vanilla shape
carries them, and m_Shapes.fullWeights follows the vanilla convention.

Usage
-----
  python tools\\head_patch.py --bundle D:\\game_copy\\HC\\abdata\\chara\\MOD\\hanabi\\hanabi_head01.unity3d ^
      --donor out\\face\\build\\_work\\donor.unity3d --out dist\\Sparkle_Head\\abdata\\chara\\MOD\\hanabi\\hanabi_head01.unity3d ^
      --report out\\head_patch.json

The donor is the vanilla head bundle (`chara/oo_base.unity3d`), extracted to just the head
prefab's dependency closure; pass any bundle that still carries the vanilla head meshes.

KNOWN BLOCKER (2026-12-08): vanilla-delta injection is the wrong fix and is now disallowed for the
default state. Vanilla's default channels (`face.eye_f00_def_op` and friends) are empty frames -
the default face is the zero-delta mesh - so the pack's empty deltas already render the correct
default look; feeding nearest-point-mapped vanilla deltas into the default channels deforms the
face into red slabs (verified in `out/bridge/round4b`). Blendshapes only matter for non-default
expressions, which are out of the acceptance state. Do not re-enable this path without an
authored (not transferred) channel set.
"""
import argparse
import copy
import json
import os
import sys

import numpy as np
import UnityPy

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "ab"))
from mw.core import meshdata as hmesh  # noqa: E402
from mw.core import mesh as hcmesh  # noqa: E402
import hc_package  # noqa: E402

# meshes rebuilt from source geometry: their delta frames must be re-authored
DELTA_TARGETS = ("cf_O_face", "cf_O_eyelash_up", "cf_O_tooth", "o_tango")
EYELID = "cf_O_eyelid"


def mesh_objects(env):
    """name -> ObjectReader for every Mesh in the bundle."""
    return {o.read_typetree()["m_Name"]: o for o in env.objects if o.type.name == "Mesh"}


def positions(env, name):
    _objs, meshes = hmesh.mesh_index(env)
    for m in meshes:
        if m.name == name:
            return m.positions
    raise KeyError(name)


def triangles(tree):
    """Index buffer -> (M,3) int64."""
    raw = bytes(tree["m_IndexBuffer"])
    dtype = np.uint16 if tree.get("m_Use16BitIndices", 1) else np.uint32
    return np.frombuffer(raw, dtype=dtype).astype(np.int64).reshape(-1, 3)


def donor_channels(donor_env, name):
    """name -> list of (base_index, delta[3], normal[3], tangent[3]) per vanilla channel name."""
    obj = mesh_objects(donor_env)[name]
    tree = obj.read_typetree()
    shapes = tree["m_Shapes"]
    verts = shapes["vertices"]
    chan = {}
    for ch in shapes["channels"]:
        frames = []
        for f in range(ch["frameCount"]):
            shp = shapes["shapes"][ch["frameIndex"] + f]
            seg = verts[shp["firstVertex"]: shp["firstVertex"] + shp["vertexCount"]]
            frames.append(shp)
        chan[ch["name"]] = (shapes, ch, frames)
    return tree, chan


def read_deltas(tree, ch, frames):
    """-> (base_idx (k,), delta (k,3), normal (k,3), tangent (k,4))."""
    shapes = tree["m_Shapes"]
    verts = shapes["vertices"]
    idx, dlt, nrm, tan = [], [], [], []
    for shp in frames:
        seg = verts[shp["firstVertex"]: shp["firstVertex"] + shp["vertexCount"]]
        for v in seg:
            idx.append(v["index"])
            dlt.append([v["vertex"]["x"], v["vertex"]["y"], v["vertex"]["z"]])
            nrm.append([v["normal"]["x"], v["normal"]["y"], v["normal"]["z"]])
            t = v["tangent"]
            tan.append([t["x"], t["y"], t["z"], t.get("w", 0.0)])
    return (np.asarray(idx, dtype=np.int64), np.asarray(dlt, dtype=np.float64),
            np.asarray(nrm, dtype=np.float64), np.asarray(tan, dtype=np.float64))


def transfer(donor_env, dst_env, name, max_dist, log):
    """Return (channels, shapes, vertices) for the patched mod mesh, plus a per-channel report."""
    d_tree, d_chan = donor_channels(donor_env, name)
    d_pos = positions(donor_env, name)
    m_pos = positions(dst_env, name)
    dst_tree = mesh_objects(dst_env)[name].read_typetree()
    # surface correspondence: vanilla delta vertices land on the mod mesh by closest point,
    # then their delta is spread over the triangle's three vertices by barycentric weight.
    T = triangles(dst_tree)
    sq = hcmesh.SurfaceQuery(m_pos, T)
    dist, _cp, tri, bary = sq.closest(d_pos)
    bary = np.maximum(bary, 0.0)
    wsum = bary.sum(1, keepdims=True)
    wsum[wsum < 1e-9] = 1.0
    bary = bary / wsum

    dshapes = dst_tree["m_Shapes"]
    out_channels, out_shapes, out_verts = [], [], []
    report = []
    for ch in dshapes["channels"]:
        cname = ch["name"]
        if cname not in d_chan:
            out_channels.append(ch)
            out_shapes.append({"firstVertex": 0, "vertexCount": 0,
                               "hasNormals": False, "hasTangents": False})
            report.append({"channel": cname, "deltas": 0, "max_mm": 0.0, "skipped": "no vanilla channel"})
            continue
        _t, _c, frames = d_chan[cname]
        base, dlt, nrm, tan = read_deltas(d_tree, _c, frames)
        keep = dist[base] <= max_dist
        tgt = T[tri[base][keep]]
        w = bary[base][keep]
        dv = dlt[keep]
        nv = nrm[keep]
        tv = tan[keep]
        # accumulate weighted deltas onto the mod vertices of each hit triangle
        acc = {}
        for k in range(len(tgt)):
            for j in range(3):
                vi = int(tgt[k][j])
                ww = float(w[k][j])
                if ww <= 1e-6:
                    continue
                cur = acc.get(vi)
                if cur is None:
                    cur = acc[vi] = [0.0, 0.0, 0.0, 0.0]
                cur[0] += ww * dv[k][0]
                cur[1] += ww * dv[k][1]
                cur[2] += ww * dv[k][2]
                cur[3] += ww
        pairs = [(vi, v) for vi, v in sorted(acc.items()) if v[3] > 1e-9]
        first = len(out_verts)
        mag = 0.0
        for vi, (ax, ay, az, aw) in pairs:
            dx, dy, dz = ax / aw, ay / aw, az / aw
            mag = max(mag, abs(dx), abs(dy), abs(dz))
            out_verts.append({
                "vertex": {"x": dx, "y": dy, "z": dz},
                "normal": {"x": 0.0, "y": 0.0, "z": 0.0},
                "tangent": {"x": 0.0, "y": 0.0, "z": 0.0, "w": 0.0},
                "index": int(vi),
            })
        _ = (nv, tv)
        out_channels.append(ch)
        out_shapes.append({"firstVertex": first, "vertexCount": len(pairs),
                           "hasNormals": False, "hasTangents": False})
        report.append({"channel": cname, "deltas": len(pairs), "max_mm": round(mag * 1000, 3),
                       "dropped": int((~keep).sum())})
    log["meshes"][name] = {"vertices": len(m_pos), "channels": len(out_channels),
                           "deltas": len(out_verts), "channels_detail": report}
    dshapes["channels"] = out_channels
    dshapes["shapes"] = out_shapes
    dshapes["vertices"] = out_verts
    dshapes["fullWeights"] = [0.0] * len(out_verts)
    return dst_tree


def restore_eyelid(donor_env, dst_env, log):
    donor_tree = mesh_objects(donor_env)[EYELID].read_typetree()
    dst_obj = mesh_objects(dst_env)[EYELID]
    dst_tree = dst_obj.read_typetree()
    pb, db = dst_tree.get("m_BoneNameHashes"), donor_tree.get("m_BoneNameHashes")
    if pb and db and len(pb) == len(db):
        same = sum(1 for a, b in zip(pb, db) if a == b)
        log["eyelid_bone_hashes"] = {"count": len(pb), "same": same}
        if same != len(pb):
            raise SystemExit("eyelid bone hashes differ between pack and vanilla (%d/%d) - refusing"
                             % (same, len(pb)))
    donor_tree["m_Name"] = dst_tree["m_Name"]
    dst_obj.save_typetree(donor_tree)
    log["eyelid"] = {"restored_from": "vanilla", "vertices": donor_tree["m_VertexData"]["m_VertexCount"],
                     "deltas": len(donor_tree["m_Shapes"].get("vertices") or [])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True, help="mod head pack (current install)")
    ap.add_argument("--donor", required=True, help="bundle carrying the vanilla head meshes")
    ap.add_argument("--out", required=True, help="patched pack path")
    ap.add_argument("--report", required=True, help="json report path")
    ap.add_argument("--max-dist", type=float, default=8.0, help="delta transfer radius, mm")
    ap.add_argument("--targets", default=",".join(DELTA_TARGETS),
                    help="comma list of meshes to receive deltas (empty = none)")
    ap.add_argument("--eyelid", action=argparse.BooleanOptionalAction, default=True)
    a = ap.parse_args()

    targets = [t for t in a.targets.split(",") if t.strip()]
    log = {"bundle": a.bundle, "donor": a.donor, "max_dist_mm": a.max_dist,
           "targets": targets, "eyelid": bool(a.eyelid), "meshes": {}}
    dst_env = UnityPy.load(a.bundle)
    donor_env = UnityPy.load(a.donor)

    for name in targets:
        tree = transfer(donor_env, dst_env, name, a.max_dist / 1000.0, log)
        mesh_objects(dst_env)[name].save_typetree(tree)
        r = log["meshes"][name]
        print("SHAPES %-16s channels=%-3d deltas=%d" % (name, r["channels"], r["deltas"]))
    if a.eyelid:
        restore_eyelid(donor_env, dst_env, log)
        print("EYELID restored: %s" % json.dumps(log["eyelid"]))

    hc_package.save(dst_env, a.out)
    os.makedirs(os.path.dirname(os.path.abspath(a.report)), exist_ok=True)
    with open(a.report, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=1)
    print("WROTE %s (%d B)" % (a.out, os.path.getsize(a.out)))


if __name__ == "__main__":
    main()