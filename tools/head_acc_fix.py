# -*- coding: utf-8 -*-
"""Neutralise the hidden face-accessory duplicates of the head pack.  Nothing in here is a visual
fix; it only removes data a broken earlier pass invented.

What the offline audit established (out/scratch/SRC_ACC_AUDIT.md):

  * **All visible face art is in cf_O_face.**  The build split the source mesh's material slots into
    cf_O_face submeshes (tools/head_fix.py:add_src_face, tools/head_route.py:FACE_SLOTS/GROUP_MAT),
    so the brows, lash line, teeth, tongue and sclera that the player sees are faces of cf_O_face and
    are animated by cf_O_face's own channels.

  * **The accessory meshes are duplicates that head_route hides.**  tools/head_route.py:DUPES routes
    cf_O_mayuge / cf_O_eyelash_up / cf_O_eyelid / cf_O_tooth / o_tango / cf_O_canine (and the tear
    meshes) to material `hz_hide` and can set m_Enabled=0.  In the delivered bundle all twelve
    accessory renderers read `m_Enabled=False` + `hz_hide`.  Editing their frames therefore cannot
    change what is rendered, and clearing them must never be reported as a fix.

  * **The previous version of this tool was wrong.**  It filled each accessory's frames with the
    deltas of the *nearest cf_O_face vertex* (MAYUGE_MAP / MOUTH_MAP / fill_accessory).  The audit
    showed the accessory meshes are the same source regions, offset by the k=0.98 head normalisation
    the accessories never went through, so the lookup landed on neighbouring shells: every
    cf_O_eyelash_up vertex resolved into the source 表情 block (emotion decals, authored to stay put
    for every eye key -> 0 movement) while cf_O_mayuge resolved into the lash/lid shells and got
    579 verts / 14.66 mm of blink motion that belongs to the eyelid (vanilla brows: 2.59 mm), and
    cf_O_canine resolved entirely into lip skin (10.62 mm vs vanilla 0.68 mm).  That route is gone.

What this tool does, with the evidence for each:

  1. **Zero the synthetic shape frames of the hidden accessory copies** (cf_O_eyelash_up,
     cf_O_mayuge, cf_O_tooth, o_tango, cf_O_canine).  Their source regions are deformed inside
     cf_O_face, so a copy that moves on its own would double-draw; the only defensible frame content
     for a permanently hidden duplicate is no frames at all.  Idempotent: already-empty meshes are
     reported as such.
  2. **cf_O_eyelid single-bone collapse** -- kept.  The delivered mesh is 152 coincident vertices
     (zero area) still carrying multi-bone weights, so bone animation fans them into spikes if the
     game re-enables the renderer.  Binding every vertex to its dominant bone with weight 1 makes the
     fan-out impossible.  Skipped unless the mesh really is coincident, so a live eyelid mesh is
     never destroyed.  `--no-eyelid` skips it.
  3. **`--hide-namida`** -- disable the cf_O_namida_* renderers, which sample an atlas region the
     source paints red and so read as red streaks when re-enabled.

Usage:
  python tools/head_acc_fix.py --bundle <head pack> --out <new pack> --report <report.json>
                               [--no-eyelid] [--hide-namida]
"""
import argparse
import json
import os
import sys

import numpy as np
import UnityPy

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "face"))
from meshio import Lay, CH_POS, CH_W, CH_WI  # noqa: E402

# cf_O_face submeshes carry these regions; the standalone copies are hidden duplicates.
ACC_COPY = ["cf_O_eyelash_up", "cf_O_mayuge", "cf_O_tooth", "o_tango", "cf_O_canine"]
EYELID = "cf_O_eyelid"
NAMIDA = ("cf_O_namida_M", "cf_O_namida_S", "cf_O_namida_L")
COLLIDED_MM = 0.05          # a mesh whose AABB is thinner than this is the collapsed copy


def live_tree(obj):
    """Typetree of an object including edits already made to it (UnityPy re-reads the file)."""
    if obj.data is None:
        return obj.read_typetree()
    from UnityPy.streams import EndianBinaryReader
    obj.reader = EndianBinaryReader(memoryview(obj.data), endian=obj.reader.endian)
    obj.byte_start = 0
    obj.byte_size = len(obj.data)
    return obj.read_typetree()


def positions(t):
    vd = t["m_VertexData"]
    lay = Lay(vd["m_Channels"], vd["m_VertexCount"])
    return lay, bytearray(vd["m_DataSize"]), lay.read(bytearray(vd["m_DataSize"]), CH_POS)


def frame_state(t):
    """channel name -> (vertices in frame, peak mm) as the bundle stores it."""
    sh = t["m_Shapes"]
    out = {}
    for c in sh["channels"]:
        n = peak = 0
        for fr in sh["shapes"][c["frameIndex"]:c["frameIndex"] + c["frameCount"]]:
            for v in sh["vertices"][fr["firstVertex"]:fr["firstVertex"] + fr["vertexCount"]]:
                p = v["vertex"]
                n += 1
                peak = max(peak, (p["x"] ** 2 + p["y"] ** 2 + p["z"] ** 2) ** 0.5)
        out[c["name"]] = (n, round(peak * 1000.0, 3))
    return out


def zero_frames(t):
    """Empty every frame, keep the channel list so the game's weights still resolve."""
    sh = t["m_Shapes"]
    n_before = len(sh["vertices"])
    sh["vertices"] = []
    sh["shapes"] = [{"firstVertex": 0, "vertexCount": 0, "hasNormals": False, "hasTangents": False}
                    for _ in sh["channels"]]
    sh["fullWeights"] = [float(w) for w in (sh.get("fullWeights") or [])][:len(sh["channels"])]
    while len(sh["fullWeights"]) < len(sh["channels"]):
        sh["fullWeights"].append(100.0)
    for i, c in enumerate(sh["channels"]):
        c["frameIndex"] = i
        c["frameCount"] = 1
    return n_before


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--no-eyelid", action="store_true", help="leave cf_O_eyelid alone")
    ap.add_argument("--hide-namida", action="store_true", help="disable cf_O_namida_* renderers")
    a = ap.parse_args()

    env = UnityPy.load(a.bundle)
    rep = {"bundle": os.path.abspath(a.bundle),
           "scope": "hidden duplicate meshes only; cf_O_face untouched",
           "notice": ("可见表情几何全部在 cf_O_face 的 submesh 里；本工具处理的都是 head_route 已刷成 "
                      "hz_hide / m_Enabled=0 的冗余副本。清零它们的合成 shape 帧只是删除旧版"
                      "最近点转移写入的数据，不改变任何渲染结果，不能当作视觉修复。"),
           "meshes": {}, "warnings": []}

    go_name = {o.path_id: live_tree(o).get("m_Name")
               for o in env.objects if o.type.name == "GameObject"}
    mesh_of = {}
    for o in env.objects:
        if o.type.name == "Mesh":
            mesh_of.setdefault(live_tree(o)["m_Name"], []).append(o)
    mesh_pid = {o.path_id: n for n, objs in mesh_of.items() for o in objs}
    mat_name = {o.path_id: live_tree(o).get("m_Name") for o in env.objects if o.type.name == "Material"}
    rndr = []
    for o in env.objects:
        if o.type.name in ("SkinnedMeshRenderer", "MeshRenderer"):
            t = live_tree(o)
            gname = go_name.get((t.get("m_GameObject") or {}).get("m_PathID"), "?")
            rndr.append((o, t, gname, mesh_pid.get((t.get("m_Mesh") or {}).get("m_PathID")),
                         int(bool(t.get("m_Enabled", 1))),
                         [mat_name.get(x.get("m_PathID")) for x in t.get("m_Materials", [])]))

    for nm in ACC_COPY:
        if nm not in mesh_of:
            rep["meshes"][nm] = "absent"
            continue
        obj = mesh_of[nm][0]
        t = live_tree(obj)
        lay, buf, P = positions(t)
        before = frame_state(t)
        filled = {k: v for k, v in before.items() if v[0]}
        moved = zero_frames(t)
        obj.save_typetree(t)
        rend = [(r[4], r[5], r[2]) for r in rndr if r[3] == nm]
        rep["meshes"][nm] = {
            "verts": len(P), "submeshes": len(t["m_SubMeshes"]),
            "renderers": [{"go": g, "enabled": e, "materials": m} for e, m, g in rend],
            "channels": len(before),
            "frames_filled_before": len(filled),
            "frame_vertices_before": moved,
            "frame_vertices_after": 0,
            "synthetic_before": filled,
            "action": "frames zeroed" if moved else "already empty",
        }
        for e, m, g in rend:
            if e or any(x not in (None, "hz_hide") for x in m):
                rep["warnings"].append(
                    "%s: renderer %s enabled=%s materials=%s -> this copy may still be drawn; "
                    "clearing its frames DOES change the look and needs a source-render comparison"
                    % (nm, g, e, m))
        print("ZERO  %-18s channels=%2d filled=%2d frame_verts %d -> 0  renderers=%s"
              % (nm, len(before), len(filled), moved,
                 ", ".join("%s(en=%d,%s)" % (g, e, "/".join(str(x) for x in m)) for e, m, g in rend)))

    if not a.no_eyelid and EYELID in mesh_of:
        obj = mesh_of[EYELID][0]
        t = live_tree(obj)
        lay, buf, P = positions(t)
        ext = (P.max(0) - P.min(0)) * 1000.0
        ent = {"verts": len(P), "aabb_extent_mm": [round(float(x), 4) for x in ext],
               "frame_vertices_before": len(t["m_Shapes"]["vertices"])}
        if ext.max() > COLLIDED_MM:                      # a real eyelid, not the collapsed copy
            ent["action"] = "kept (mesh is not the coincident duplicate)"
            rep["warnings"].append("%s: extent %.2f mm -> not the collapsed copy, left untouched"
                                   % (EYELID, ext.max()))
        else:
            vd = t["m_VertexData"]
            nv = vd["m_VertexCount"]
            W = lay.read(buf, CH_W)
            WI = lay.read(buf, CH_WI)
            dom = WI[np.arange(nv), W.argmax(1)]
            bone = int(np.bincount(dom.astype(np.int64)).argmax())
            bones = int(len(t["m_Bindposes"]["bones"])) if t.get("m_Bindposes") else 0
            center = P.mean(0)
            lay.write(buf, CH_POS, np.tile(center, (nv, 1)))
            lay.write(buf, CH_W, np.tile(np.array([1.0, 0.0, 0.0, 0.0]), (nv, 1)))
            lay.write(buf, CH_WI, np.tile(np.array([bone, 0, 0, 0], dtype=np.int64), (nv, 1)))
            vd["m_DataSize"] = bytes(buf)
            ent.update({"frame_vertices_before": zero_frames(t), "bound_bone": bone,
                        "bones_in_mesh": bones, "center_mm": [round(float(x) * 1000, 2) for x in center],
                        "action": "collapsed to one point on bone %d, frames zeroed" % bone})
        obj.save_typetree(t)
        rend = [(r[4], r[5], r[2]) for r in rndr if r[3] == EYELID]
        ent["renderers"] = [{"go": g, "enabled": e, "materials": m} for e, m, g in rend]
        rep["meshes"][EYELID] = ent
        print("EYELID %-18s %s" % ("cf_O_eyelid", ent["action"]))
    elif a.no_eyelid:
        rep["meshes"][EYELID] = "skipped (--no-eyelid)"

    if a.hide_namida:
        off = []
        for o, t, gname, mname, _e, _m in rndr:
            if gname in NAMIDA or any(gname.startswith(x) for x in NAMIDA):
                t["m_Enabled"] = 0
                o.save_typetree(t)
                off.append(gname)
        rep["namida_disabled"] = off
        print("NAMIDA disabled=%s" % (",".join(off) or "none found"))

    data = env.file.save(packer="original")
    out_dir = os.path.dirname(os.path.abspath(a.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(a.out, "wb") as f:
        f.write(data)
    rep_out = os.path.abspath(a.report)
    if os.path.dirname(rep_out):
        os.makedirs(os.path.dirname(rep_out), exist_ok=True)

    # read-back: the written bundle must have empty frames on every touched mesh
    chk = UnityPy.load(a.out)
    cm = {}
    for o in chk.objects:
        if o.type.name == "Mesh":
            t = o.read_typetree()
            if t["m_Name"] in ACC_COPY + [EYELID]:
                sh = t["m_Shapes"]
                cm[t["m_Name"]] = (len(sh["vertices"]),
                                   sum(1 for c in sh["channels"]
                                       for fr in sh["shapes"][c["frameIndex"]:c["frameIndex"] + c["frameCount"]]
                                       if fr["vertexCount"]))
    rep["verify_frames"] = {"vertices": sum(v[0] for v in cm.values()),
                           "nonempty_frames": sum(v[1] for v in cm.values()),
                           "per_mesh": {k: {"frame_vertices": v[0], "nonempty_frames": v[1]}
                                        for k, v in sorted(cm.items())}}
    if rep["verify_frames"]["vertices"]:
        sys.exit("VERIFY FAILED: %d shape vertices survived in %s"
                 % (rep["verify_frames"]["vertices"], a.out))
    with open(rep_out, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    print("VERIFY frame vertices=%d non-empty frames=%d over %d copies"
          % (rep["verify_frames"]["vertices"], rep["verify_frames"]["nonempty_frames"], len(cm)))
    print("WROTE %s (%d B)  report %s" % (a.out, len(data), a.report))
    if rep["warnings"]:
        print("WARNINGS")
        for w in rep["warnings"]:
            print("  - " + w)


if __name__ == "__main__":
    main()
