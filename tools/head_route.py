# -*- coding: utf-8 -*-
"""Route the Hanabi source atlases onto the head package's face submeshes.

The head mesh carries the source model's eleven material groups, but each group has to be drawn
with the atlas it was painted for. This tool rebuilds that routing on an already-built package:

  * the source atlases are written into bundle textures of the same shape
    (脸.png -> cf_t_head, 表情.png -> cf_eyelash_up_03, 眼睛.png -> cf_eye_01);
  * four flat materials are cloned from `cf_m_hitomi_acs` (shader `lif_main_acs`, alpha clip,
    cull off) with every colour property forced to white, so the texture reaches the screen
    unmodified by the game's per-character tinting;
  * `cf_O_face`'s submeshes are re-pointed group by group;
  * every vanilla sub-object that the source mesh already contains (eyebrows, lashes, tooth,
    tongue, eyeballs, eyelid, tears) is given a fully transparent material, so the parts are not
    drawn twice and the game's rig stays intact.

Usage
-----
  python tools\\head_route.py --bundle out\\scratch\\h17.unity3d --out out\\scratch\\h40.unity3d
"""
import argparse
import io
import os
import struct
import sys

import numpy as np
from PIL import Image
import UnityPy

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "ab"))
import hc_package  # noqa: E402
import head_fix  # noqa: E402
from hc_write_mesh import layout as _layout  # noqa: E402

SRC_TEX = os.path.join(_HERE, "..", "out", "scratch", "src_tex")
SCRATCH = os.path.join(_HERE, "..", "out", "scratch")

# submesh order of cf_O_face after the source mesh split (see head_fix.add_src_face): the eleven
# source groups in authored order, with the last three merged because they share an atlas.
FACE_SLOTS = ["脸", "表情", "牙齿", "舌头", "口腔", "眉毛", "眼白", "眼睛", "眼睛1+2+皮肤"]
# group -> which flat material draws it
GROUP_MAT = {
    "脸": "hz_skin", "牙齿": "hz_skin", "舌头": "hz_skin", "口腔": "hz_skin",
    "眉毛": "hz_skin", "眼白": "hz_skin", "眼睛1": "hz_skin", "眼睛2": "hz_skin",
    "皮肤": "hz_skin", "表情": "hz_lash", "眼睛": "hz_eye",
    "眼睛1+2+皮肤": "hz_skin",
}
DUPES = ["cf_O_mayuge", "cf_O_eyelash_up", "cf_O_eyelid", "cf_O_tooth", "o_tango",
         "cf_O_hitomi_L", "cf_O_hitomi_R", "cf_O_namida_S", "cf_O_namida_M", "cf_O_namida_L",
         "cf_O_gag_eye_00", "cf_O_canine"]


def _tree(o):
    return head_fix._live_tree(o)


def readback(env):
    """Everything the round needs to verify before the game ever starts."""
    tex = {}
    for o in env.objects:
        if o.type.name != "Texture2D":
            continue
        t = _tree(o)
        tex[t["m_Name"]] = (t["m_Width"], t["m_Height"], t["m_TextureFormat"])
    mats = {}
    for o in env.objects:
        if o.type.name != "Material":
            continue
        t = _tree(o)
        slot = dict(t["m_SavedProperties"]["m_TexEnvs"])
        main = (slot.get("_Main_texture", {}).get("m_Texture") or {}).get("m_PathID")
        by_id = {x.path_id: x for x in env.objects if x.type.name == "Texture2D"}
        mats[t["m_Name"]] = (t["m_Shader"]["m_PathID"], by_id[main].read().m_Name if main in by_id else None)
    renderers = []
    go = {o.path_id: _tree(o).get("m_Name") for o in env.objects if o.type.name == "GameObject"}
    for o in env.objects:
        if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
            continue
        t = _tree(o)
        renderers.append((go.get((t["m_GameObject"] or {}).get("m_PathID"), "?"),
                          [mats.get(o2.read().m_Name, ("?", None))[1]
                           for o2 in (x for x in env.objects if x.type.name == "Material"
                                      and x.path_id in {m["m_PathID"] for m in t["m_Materials"]})]))
    return tex, mats, renderers


def _mesh_tree(env, name="cf_O_face"):
    for o in env.objects:
        if o.type.name == "Mesh" and _tree(o).get("m_Name") == name:
            return o
    sys.exit("no Mesh named %s" % name)


def prepend_submesh(env, block, name="cf_O_face"):
    """Insert one extra submesh at the front, keeping every existing block and its material order."""
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    blocks, subs = [list(block)], [dict(t["m_SubMeshes"][0])]
    for s in t["m_SubMeshes"]:
        start = s["firstByte"] // 4
        blocks.append(idx[start:start + s["indexCount"]])
        subs.append(dict(s))
    new_idx = []
    for i, b in enumerate(blocks):
        subs[i]["firstByte"] = 4 * len(new_idx)
        subs[i]["indexCount"] = len(b)
        new_idx.extend(b)
    t["m_IndexBuffer"] = list(struct.pack("<%dI" % len(new_idx), *new_idx))
    t["m_SubMeshes"] = subs
    obj.save_typetree(t)


def empty_submesh(env, slot, name="cf_O_face"):
    """Leave one degenerate (zero-area) triangle in a submesh so nothing is rasterised for it."""
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    subs = t["m_SubMeshes"]
    blocks = []
    for s in subs:
        start = s["firstByte"] // 4
        blocks.append(idx[start:start + s["indexCount"]])
    blocks[slot] = [0, 0, 0]
    new_idx, new_subs = [], []
    for i, b in enumerate(blocks):
        s = dict(subs[i])
        s["firstByte"] = 4 * len(new_idx)
        s["indexCount"] = len(b)
        new_idx.extend(b)
        new_subs.append(s)
    t["m_IndexBuffer"] = list(struct.pack("<%dI" % len(new_idx), *new_idx))
    t["m_SubMeshes"] = new_subs
    obj.save_typetree(t)


def mirror_uv(env, name="cf_O_face"):
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    data = bytearray(bytes(vd["m_DataSize"]))
    offs, strides = _layout(ch, n)
    uv_ch = next(c for c in ch if c["dimension"] == 2 and c["format"] == 0)
    for i in range(n):
        o = offs[uv_ch["stream"]] + i * strides[uv_ch["stream"]] + uv_ch["offset"]
        u, v = struct.unpack_from("<2f", data, o)
        struct.pack_into("<2f", data, o, 1.0 - u, v)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)


def reorder_submeshes(env, order, names):
    """Permute cf_O_face's submesh blocks so slot 0 can be a harmless group."""
    obj = None
    for o in env.objects:
        if o.type.name == "Mesh" and _tree(o).get("m_Name") == "cf_O_face":
            obj = o
            break
    if obj is None:
        sys.exit("no Mesh named cf_O_face")
    t = _tree(obj)
    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    subs = t["m_SubMeshes"]
    if len(subs) != len(names):
        sys.exit("cf_O_face has %d submeshes, the group table has %d" % (len(subs), len(names)))
    blocks = []
    for s in subs:
        start = s["firstByte"] // 4
        blocks.append(idx[start:start + s["indexCount"]])
    new_idx, new_subs = [], []
    for i in order:
        s = dict(subs[i])
        s["firstByte"] = 4 * len(new_idx)
        s["indexCount"] = len(blocks[i])
        new_idx.extend(blocks[i])
        new_subs.append(s)
    t["m_IndexBuffer"] = list(struct.pack("<%dI" % len(new_idx), *new_idx))
    t["m_SubMeshes"] = new_subs
    obj.save_typetree(t)


def split_submesh(env, slot, ntris_first, name="cf_O_face"):
    """Split one submesh into two blocks at a triangle boundary (materials follow on the caller side)."""
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    subs = t["m_SubMeshes"]
    blocks = []
    for s in subs:
        start = s["firstByte"] // 4
        blocks.append(idx[start:start + s["indexCount"]])
    cut = 3 * ntris_first
    if cut >= len(blocks[slot]):
        sys.exit("split at %d tris but slot %d has %d" % (ntris_first, slot, len(blocks[slot]) // 3))
    blocks[slot:slot + 1] = [blocks[slot][:cut], blocks[slot][cut:]]
    new_idx, new_subs = [], []
    for i, b in enumerate(blocks):
        s = dict(subs[min(i, len(subs) - 1)])
        s["firstByte"] = 4 * len(new_idx)
        s["indexCount"] = len(b)
        new_idx.extend(b)
        new_subs.append(s)
    t["m_IndexBuffer"] = list(struct.pack("<%dI" % len(new_idx), *new_idx))
    t["m_SubMeshes"] = new_subs
    obj.save_typetree(t)
    return len(blocks[slot + 1]) // 3


def mirror_x(env, name="cf_O_face"):
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    data = bytearray(bytes(vd["m_DataSize"]))
    offs, strides = _layout(ch, n)
    for c in (ch[0], next((c for c in ch if c["dimension"] == 3 and c is not ch[0]), None)):
        if c is None:
            continue
        for i in range(n):
            o = offs[c["stream"]] + i * strides[c["stream"]] + c["offset"]
            x, y, z = struct.unpack_from("<3f", data, o)
            struct.pack_into("<3f", data, o, -x, y, z)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)


def push_group(env, slot, dz, name="cf_O_face"):
    """Slide the vertices of one submesh along +Z (the face's outward normal in the package)."""
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    idx = struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"]))
    s = t["m_SubMeshes"][slot]
    start = s["firstByte"] // 4
    verts = {idx[start + k] for k in range(s["indexCount"])}
    data = bytearray(bytes(vd["m_DataSize"]))
    offs, strides = _layout(ch, n)
    pos_ch = ch[0]
    for i in verts:
        o = offs[pos_ch["stream"]] + i * strides[pos_ch["stream"]] + pos_ch["offset"]
        x, y, z = struct.unpack_from("<3f", data, o)
        struct.pack_into("<3f", data, o, x, y, z + dz)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)


def neck_taper(env, radius=0.02, axis_z=None, below=-0.02, reach=0.075, z_max=0.03,
               lift=0.0, name="cf_O_face"):
    """Shrink the head's neck opening so the body's neck fills it.

    The source mesh ends in an open stump whose hole (radius about 37 mm) is wider than the body's
    neck (32 mm), and its jaw underside flares out past the neck as well, so the neck fails to cover
    it: the stump's interior shows as a dark band under the jaw and the underside prints as a pale
    plate. Pulling that whole underside inside the neck's radius lets the neck cover it, which is
    how the game's own head is built (its lowest rim is a small funnel of about 20 mm).
    """
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(ch, n)
    data = bytearray(bytes(vd["m_DataSize"]))
    pos_ch = ch[0]
    P = np.array([struct.unpack_from("<3f", data, offs[0] + i * strides[0]) for i in range(n)])
    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    seen = {}
    for k in range(0, len(idx), 3):
        a, b, c = idx[k], idx[k + 1], idx[k + 2]
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            seen[key] = seen.get(key, 0) + 1
    rim = sorted({v for e, k in seen.items() if k == 1 for v in e if P[v, 1] < below})
    if axis_z is None:
        axis_z = float(np.median(P[rim, 2])) if rim else 0.0
    sel = [v for v in range(n)
           if P[v, 1] < below and P[v, 2] < z_max and np.hypot(P[v, 0], P[v, 2] - axis_z) < reach]
    if not sel:
        print("TAPER> no rim verts within %.3f of axis z=%.3f" % (reach, axis_z))
        return
    before = np.hypot(P[sel, 0], P[sel, 2] - axis_z)
    for v in sel:
        dx, dz = P[v, 0], P[v, 2] - axis_z
        r = float(np.hypot(dx, dz)) or 1e-6
        k = min(radius / r, 1.0)
        off = offs[pos_ch["stream"]] + v * strides[pos_ch["stream"]] + pos_ch["offset"]
        struct.pack_into("<3f", data, off, dx * k, P[v, 1] + lift, axis_z + dz * k)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)
    print("TAPER> %d rim verts, radius %.4f..%.4f -> %.3f about z=%+.4f (y %.4f..%.4f, lift %+.3f)"
          % (len(sel), before.min(), before.max(), radius, axis_z,
             P[sel, 1].min(), P[sel, 1].max(), lift))


def fill_holes(env, y_max=0.02, min_verts=5, atlas=None, name="cf_O_face"):
    """Close the openings left in the head's underside with skin-coloured fans.

    The source mesh is stitched from eleven painted pieces, and around the throat the seams leave
    real holes: with the body's neck behind them they read as a dark notch under the jaw. Every
    border loop that lies wholly below y_max gets a fan through a centre vertex, painted with the
    same plain skin texel the flat materials use.
    """
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(ch, n)
    data = bytes(vd["m_DataSize"])
    pos_ch = ch[0]
    uv_ch = next(c for c in ch if c["dimension"] == 2 and c["format"] == 0)
    P = np.array([struct.unpack_from("<3f", data, offs[0] + i * strides[0]) for i in range(n)])
    UV = np.array([struct.unpack_from("<2f", data, offs[uv_ch["stream"]]
                                     + i * strides[uv_ch["stream"]] + uv_ch["offset"])
                   for i in range(n)])
    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    seen = {}
    for k in range(0, len(idx), 3):
        a, b, c = idx[k], idx[k + 1], idx[k + 2]
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            seen[key] = seen.get(key, 0) + 1
    adj = {}
    for e, cnt in seen.items():
        if cnt != 1:
            continue
        adj.setdefault(e[0], []).append(e[1])
        adj.setdefault(e[1], []).append(e[0])
    loops, done = [], set()
    for start in sorted(adj):
        if start in done:
            continue
        loop, cur, prev = [start], start, None
        done.add(start)
        while True:
            nxt = [v for v in adj[cur] if v != prev and v not in done]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            done.add(cur)
            loop.append(cur)
        if len(loop) >= min_verts and P[loop, 1].max() < y_max:
            loops.append(loop)
    if not loops:
        print("HOLES> nothing to fill below y=%.3f" % y_max)
        return
    flat_uv = (0.5, 0.5)
    if atlas is not None and atlas.size:
        img = np.asarray(atlas.convert("RGB"))
        h, w = img.shape[:2]
        cols = []
        for lp in loops:
            for v in lp:
                y = int(np.clip((1 - UV[v, 1]) * h, 0, h - 1))
                x = int(np.clip(UV[v, 0] * w, 0, w - 1))
                cols.append(img[y, x])
        want = np.median(np.array(cols), axis=0)
        band = img[int(h * 0.35):int(h * 0.85), int(w * 0.25):int(w * 0.75)]
        d = np.abs(band.astype(np.int16) - want.astype(np.int16)).sum(2)
        yy, xx = np.unravel_index(int(d.argmin()), d.shape)
        flat_uv = ((int(w * 0.25) + xx + 0.5) / w, 1.0 - (int(h * 0.35) + yy + 0.5) / h)
    streams = {}
    for s in sorted(strides):
        streams[s] = [data[offs[s] + i * strides[s]: offs[s] + (i + 1) * strides[s]] for i in range(n)]
    centres = []
    for lp in loops:
        c = P[lp].mean(0)
        centres.append(c)
        for s in streams:
            streams[s].append(streams[s][lp[0]])
    for j, c in enumerate(centres):
        i = n + j
        s = pos_ch["stream"]
        row = bytearray(streams[s][i])
        struct.pack_into("<3f", row, pos_ch["offset"], *c)
        streams[s][i] = bytes(row)
        s = uv_ch["stream"]
        row = bytearray(streams[s][i])
        struct.pack_into("<2f", row, uv_ch["offset"], *flat_uv)
        streams[s][i] = bytes(row)
    buf = bytearray()
    for s in sorted(streams):
        while len(buf) % 16:
            buf.append(0)
        for r in streams[s]:
            buf.extend(r)
    vd["m_DataSize"] = bytes(buf)
    vd["m_VertexCount"] = n + len(loops)
    tris = []
    for j, lp in enumerate(loops):
        m = len(lp)
        for i in range(m):
            a, b = lp[i], lp[(i + 1) % m]
            tris += [a, b, n + j]
    last = t["m_SubMeshes"][-1]
    if last["firstByte"] // 4 + last["indexCount"] != len(idx):
        sys.exit("HOLES> last submesh is not the tail of the index buffer")
    idx.extend(tris)
    last["indexCount"] += len(tris)
    t["m_IndexBuffer"] = list(struct.pack("<%dI" % len(idx), *idx))
    obj.save_typetree(t)
    print("HOLES> filled %d loop(s) (%s verts) with fans, uv=(%.3f, %.3f)"
          % (len(loops), "/".join(str(len(lp)) for lp in loops), flat_uv[0], flat_uv[1]))


def match_underside(env, darken=1.0, y_max=0.02, z_max=0.045, atlas=None, name="cf_O_face"):
    """Repaint the jaw's underside with the tone of the chin right in front of it.

    The chin's front and its underside come from different atlas islands, so with flat (unlit)
    materials the seam between them prints as a hard V-shaped tone step under the jaw where the
    game shows one soft curve. Painting the underside with the tone sampled just above the seam
    makes the step disappear; darken < 1 adds back a little of the shadow the flat material drops.
    """
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(ch, n)
    data = bytearray(bytes(vd["m_DataSize"]))
    pos_ch = ch[0]
    uv_ch = next(c for c in ch if c["dimension"] == 2 and c["format"] == 0)
    P = np.array([struct.unpack_from("<3f", data, offs[0] + i * strides[0]) for i in range(n)])
    UV = np.array([struct.unpack_from("<2f", data, offs[uv_ch["stream"]]
                                     + i * strides[uv_ch["stream"]] + uv_ch["offset"])
                   for i in range(n)])
    img = np.asarray(atlas.convert("RGB"))
    h, w = img.shape[:2]

    def texel(uv):
        y = int(np.clip((1 - uv[1]) * h, 0, h - 1))
        x = int(np.clip(uv[0] * w, 0, w - 1))
        return img[y, x]

    front = [v for v in range(n) if -0.005 < P[v, 1] < 0.03 and P[v, 2] > z_max]
    if not front:
        print("SHADE> no chin verts to sample")
        return
    target = np.median(np.array([texel(UV[v]) for v in front]), axis=0) * darken
    band = img[int(h * 0.30):int(h * 0.90), int(w * 0.20):int(w * 0.80)]
    d = np.abs(band.astype(np.int16) - target.astype(np.int16)).sum(2)
    yy, xx = np.unravel_index(int(d.argmin()), d.shape)
    flat = ((int(w * 0.20) + xx + 0.5) / w, 1.0 - (int(h * 0.30) + yy + 0.5) / h)
    sel = [v for v in range(n) if P[v, 1] < y_max and P[v, 2] < z_max]
    for v in sel:
        off = offs[uv_ch["stream"]] + v * strides[uv_ch["stream"]] + uv_ch["offset"]
        struct.pack_into("<2f", data, off, *flat)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)
    print("SHADE> %d underside verts -> uv=(%.3f, %.3f) colour=%s (chin %s x %.2f)"
          % (len(sel), flat[0], flat[1], img[int((1 - flat[1]) * h), int(flat[0] * w)],
             target.round().astype(int), darken))


def seal_neck(env, radius=0.026, axis_z=-0.032, tone=0.88, y_max=0.0, atlas=None,
              name="cf_O_face"):
    """Close the head's neck opening with a solid cap painted as shadowed skin.

    Even with the rim pulled inside the neck, three-quarter and low cameras can still catch a sliver
    of the shell's interior under the jaw, which reads as a hole straight into the head. A fan across
    the opening turns whatever shows there into a continuous skin surface: the underside of the jaw
    seen in shadow, which is what the game's own head shows.
    """
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(ch, n)
    data = bytes(vd["m_DataSize"])
    pos_ch = ch[0]
    uv_ch = next(c for c in ch if c["dimension"] == 2 and c["format"] == 0)
    P = np.array([struct.unpack_from("<3f", data, offs[0] + i * strides[0]) for i in range(n)])
    UV = np.array([struct.unpack_from("<2f", data, offs[uv_ch["stream"]]
                                     + i * strides[uv_ch["stream"]] + uv_ch["offset"])
                   for i in range(n)])
    ring = [v for v in range(n)
            if P[v, 1] < y_max and abs(float(np.hypot(P[v, 0], P[v, 2] - axis_z)) - radius) < 0.002]
    if len(ring) < 6:
        print("SEAL> only %d rim verts at r=%.3f, not sealing" % (len(ring), radius))
        return
    ring.sort(key=lambda v: np.arctan2(P[v, 2] - axis_z, P[v, 0]))
    img = np.asarray(atlas.convert("RGB"))
    h, w = img.shape[:2]
    front = [v for v in range(n) if -0.005 < P[v, 1] < 0.03 and P[v, 2] > 0.045]
    base = np.median(np.array([img[int(np.clip((1 - UV[v, 1]) * h, 0, h - 1)),
                                  int(np.clip(UV[v, 0] * w, 0, w - 1))] for v in front]), axis=0)
    want = base * tone
    band = img[int(h * 0.30):int(h * 0.90), int(w * 0.15):int(w * 0.85)]
    d = np.abs(band.astype(np.int16) - want.astype(np.int16)).sum(2)
    yy, xx = np.unravel_index(int(d.argmin()), d.shape)
    flat = ((int(w * 0.15) + xx + 0.5) / w, 1.0 - (int(h * 0.30) + yy + 0.5) / h)
    centre = np.array([0.0, float(np.median(P[ring, 1])) + 0.004, axis_z])
    streams = {}
    for s in sorted(strides):
        streams[s] = [data[offs[s] + i * strides[s]: offs[s] + (i + 1) * strides[s]] for i in range(n)]
    for s in streams:
        streams[s].append(streams[s][ring[0]])
    row = bytearray(streams[pos_ch["stream"]][n])
    struct.pack_into("<3f", row, pos_ch["offset"], *centre)
    streams[pos_ch["stream"]][n] = bytes(row)
    row = bytearray(streams[uv_ch["stream"]][n])
    struct.pack_into("<2f", row, uv_ch["offset"], *flat)
    streams[uv_ch["stream"]][n] = bytes(row)
    buf = bytearray()
    for s in sorted(streams):
        while len(buf) % 16:
            buf.append(0)
        for r in streams[s]:
            buf.extend(r)
    vd["m_DataSize"] = bytes(buf)
    vd["m_VertexCount"] = n + 1
    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    tris = []
    for i in range(len(ring)):
        a, b = ring[i], ring[(i + 1) % len(ring)]
        tris += [a, b, n]                     # one winding
        tris += [a, n, b]                     # and the other: never see through the cap
    last = t["m_SubMeshes"][-1]
    if last["firstByte"] // 4 + last["indexCount"] != len(idx):
        sys.exit("SEAL> last submesh is not the tail of the index buffer")
    idx.extend(tris)
    last["indexCount"] += len(tris)
    t["m_IndexBuffer"] = list(struct.pack("<%dI" % len(idx), *idx))
    obj.save_typetree(t)
    print("SEAL> capped %d rim verts at r=%.3f (centre y=%+.4f z=%+.4f), texel colour=%s (chin %s x %.2f)"
          % (len(ring), radius, centre[1], axis_z, want.round().astype(int), base.round().astype(int), tone))


def uv_debug(env, tex_name):
    """R = u, G = v, B = 40: read the sampled UV straight off the screen."""
    obj = None
    for o in env.objects:
        if o.type.name == "Texture2D" and _tree(o).get("m_Name") == tex_name:
            obj = o
            break
    if obj is None:
        sys.exit("no Texture2D named %s" % tex_name)
    t = _tree(obj)
    w, h = t["m_Width"], t["m_Height"]
    u = (np.arange(w, dtype=np.float32) + 0.5) / w
    v = (np.arange(h, dtype=np.float32) + 0.5) / h
    img = np.zeros((h, w, 3), np.uint8)
    img[..., 0] = (u[None, :] * 255).astype(np.uint8)
    img[..., 1] = (v[:, None] * 255).astype(np.uint8)
    img[..., 2] = 40
    p = os.path.join(SCRATCH, "uvdebug_%s.png" % tex_name)
    Image.fromarray(img).save(p)
    hc_package.process_textures(env, _cab_of(env), [], pngs=["%s=%s" % (tex_name, p)])


def _cab_of(env):
    bf = list(env.files.values())[0]
    cab = [k for k in bf.files if k.startswith("CAB-") and not k.endswith(".resS")]
    return cab[0][:-len(".unity3d")] if cab else "CAB-head"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tex-dir", default=SRC_TEX)
    ap.add_argument("--eye-size", type=int, default=512)
    ap.add_argument("--no-hide-dupes", action="store_true")
    ap.add_argument("--skin-texture", default="cf_t_head")
    ap.add_argument("--hide-slot", action="append", default=[], type=int,
                    help="draw cf_O_face submesh N with the transparent material (diagnostics)")
    ap.add_argument("--shadow-power", type=float, default=None,
                    help="write _Shadow_power on the four flat materials (0 = no toon shadow)")
    ap.add_argument("--light-cancel", type=float, default=None,
                    help="write _LightCancel on the four flat materials (1 = unlit)")
    ap.add_argument("--no-line", action="store_true",
                    help="zero the outline pass (_Line_width / _Line_widthS / _Line_texture_onoff) so "
                         "the shader stops stroking every mesh edge")
    ap.add_argument("--no-shadow-cast", action="store_true",
                    help="set m_CastShadows=0 on every renderer (the floating lash/brow strips "
                         "otherwise print their shadow onto the nose bridge)")
    ap.add_argument("--first-group", default=None,
                    help="move this group's submesh to slot 0; the game replaces slot 0 of "
                         "cf_O_face with its own runtime face material, so the face must not sit there")
    ap.add_argument("--prepend-empty", action="store_true",
                    help="insert a degenerate submesh at slot 0 instead of moving a group there; the game "
                         "replaces slot 0 with its own face material, so the real groups all shift up by one")
    ap.add_argument("--empty-first", action="store_true",
                    help="collapse slot 0 to a degenerate triangle so the runtime face material draws nothing")
    ap.add_argument("--flip-u", action="store_true",
                    help="mirror UV0 horizontally (u -> 1-u) on cf_O_face")
    ap.add_argument("--uv-debug-tex", default=None,
                    help="write a u/v colour chart into this texture (diagnostics)")
    ap.add_argument("--hide-eye1-2", action="store_true",
                    help="split 眼睛1+2 off the last submesh and draw them transparent; they sample the "
                         "face atlas' eye-white circle and sit in front of the iris, so they paint a "
                         "white ring over it")
    ap.add_argument("--mirror-x", action="store_true",
                    help="negate X in positions and normals. The Blender (right-handed) front view and "
                         "the game's left-handed camera mirror each other, so an unmirrored package is a "
                         "mirror image of the source model")
    ap.add_argument("--push-group", action="append", default=[],
                    help="NAME=MM: slide one group's vertices along +Z (forward). The sclera ring sits "
                         "~1.7 mm in front of the iris disc, so it crops the iris to the ring's hole")
    ap.add_argument("--no-mips", action="store_true",
                    help="write the atlases without a mip chain (mip 1). A broken mip chain blurs the "
                         "face: thick liner, round pupil, washed skin")
    ap.add_argument("--keep-eye-alpha", action="store_true",
                    help="keep the eye atlas' alpha (it is below the 0.5 cutoff over most of the iris)")
    ap.add_argument("--disable-dupes", action="store_true",
                    help="set m_Enabled=0 on the duplicate sub-objects; the game re-assigns some of "
                         "their materials (rendEyebrow) so a transparent material is not enough")
    ap.add_argument("--neck-taper", default=None,
                    help="RADIUS[:AXIS_Z[:BELOW[:REACH[:Z_MAX[:LIFT]]]]] in metres: pull the jaw "
                         "underside in under the body's neck radius so the neck covers it")
    ap.add_argument("--fill-holes", type=float, default=None, metavar="Y_MAX",
                    help="fan-fill every open loop of the head below this y (the throat seams "
                         "leave holes that print as a dark notch under the jaw)")
    ap.add_argument("--underside-match", type=float, default=None, metavar="DARKEN",
                    help="repaint the jaw underside with the chin's tone (DARKEN < 1 adds shadow); "
                         "the two islands otherwise meet in a hard V step under the chin")
    ap.add_argument("--neck-seal", default=None,
                    help="RADIUS[:AXIS_Z[:TONE]]: close the tapered neck ring with a solid cap "
                         "painted as shadowed skin, so no camera can see into the head's interior")
    a = ap.parse_args()

    face_png = os.path.join(a.tex_dir, "脸.png")
    lash_png = os.path.join(a.tex_dir, "表情.png")
    eye_png = os.path.join(a.tex_dir, "眼睛.png")
    for p in (face_png, lash_png, eye_png):
        if not os.path.exists(p):
            sys.exit("missing source atlas %s" % p)

    eye_img = Image.open(eye_png).convert("RGBA")
    eye_img = eye_img.resize((a.eye_size, a.eye_size), Image.LANCZOS)
    if not a.keep_eye_alpha:
        # the flat materials clip at _AlphaCutoff=0.5 and the eye atlas' alpha only covers the
        # middle of the iris, so the clip eats the iris ring and leaves the sclera showing through
        eye_img.putalpha(Image.new("L", eye_img.size, 255))
    eye_scaled = os.path.join(SCRATCH, "eye_%d.png" % a.eye_size)
    eye_img.save(eye_scaled)

    env = UnityPy.load(a.bundle)
    bf = list(env.files.values())[0]
    cab = [k for k in bf.files if k.startswith("CAB-") and not k.endswith(".resS")]
    cab = cab[0][:-len(".unity3d")] if cab else "CAB-head"

    for name, new in (("hz_skin", "hz_skin"), ("hz_lash", "hz_lash"),
                      ("hz_eye", "hz_eye"), ("hz_hide", "hz_hide")):
        if any(o.type.name == "Material" and _tree(o).get("m_Name") == new for o in env.objects):
            sys.exit("package already carries %r; rebuild from a clean source bundle" % new)
        head_fix.clone_material(env, "cf_m_hitomi_acs=%s" % new, neutralise=True)

    for mat, tex in (("hz_skin", a.skin_texture), ("hz_lash", "cf_eyelash_up_03"),
                     ("hz_eye", "cf_eye_01"), ("hz_hide", "cf_black_makeup")):
        head_fix.bind_material_texture(env, "%s=_Main_texture=%s" % (mat, tex))

    pngs = ["%s=%s" % (a.skin_texture, face_png),
            "cf_eyelash_up_03=%s" % lash_png,
            "cf_eye_01=%s" % eye_scaled]
    hc_package.process_textures(env, cab, ["cf_black_makeup=00000000"], pngs=pngs,
                                png_mips=not a.no_mips)

    # re-point cf_O_face: nine submeshes, one material each
    mats = {}
    for o in env.objects:
        if o.type.name == "Material":
            mats[_tree(o).get("m_Name")] = o.path_id
    for n in ("hz_skin", "hz_lash", "hz_eye", "hz_hide"):
        if n not in mats:
            sys.exit("material %s missing after clone" % n)
    for name in ("hz_skin", "hz_lash", "hz_eye") if (a.shadow_power is not None
                                                      or a.light_cancel is not None) else ():
        for o in env.objects:
            if o.type.name != "Material" or _tree(o).get("m_Name") != name:
                continue
            t = _tree(o)
            fl = dict(t["m_SavedProperties"]["m_Floats"])
            want = {}
            if a.shadow_power is not None:
                want["_Shadow_power"] = a.shadow_power
            if a.light_cancel is not None:
                want["_LightCancel"] = a.light_cancel
            props = t["m_SavedProperties"]["m_Floats"]
            for k, v in want.items():
                if k in fl:
                    for i, (pk, _) in enumerate(props):
                        if pk == k:
                            props[i] = (pk, v)
                else:
                    props.append((k, v))
            o.save_typetree(t)
            print("FLOAT> %s %s" % (name, want))
    if a.no_line:
        for o in env.objects:
            if o.type.name != "Material":
                continue
            t = _tree(o)
            if not (t.get("m_Name") or "").startswith("hz_"):
                continue
            props = t["m_SavedProperties"]["m_Floats"]
            for i, (pk, _) in enumerate(props):
                if pk in ("_Line_width", "_Line_widthS", "_Line_widthSS", "_LineWidthS", "_LineWidthSS",
                          "_Line_texture_onoff", "_Line_power", "_LineColorIntensity1",
                          "_LineColorIntensity2", "_LineColorIntensity3"):
                    props[i] = (pk, 0.0)
            o.save_typetree(t)
            print("NOLINE> %s" % t["m_Name"])
    if a.no_shadow_cast:
        n = 0
        for o in env.objects:
            if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
                continue
            t = _tree(o)
            t["m_CastShadows"] = 0
            o.save_typetree(t)
            n += 1
        print("NOSHADOW> %d renderers set to cast nothing" % n)
    slots = [mats[GROUP_MAT[g]] for g in FACE_SLOTS]
    xhidden = set(a.hide_slot)
    slots = [mats["hz_hide"] if i in xhidden else p for i, p in enumerate(slots)]
    if a.first_group:
        if a.first_group not in FACE_SLOTS:
            sys.exit("--first-group %r is not one of %s" % (a.first_group, FACE_SLOTS))
        order = [FACE_SLOTS.index(a.first_group)] + [i for i in range(len(FACE_SLOTS))
                                                    if i != FACE_SLOTS.index(a.first_group)]
        slots = [slots[i] for i in order]
        reorder_submeshes(env, order, FACE_SLOTS)
        print("ROUTE> submesh order -> %s" % ", ".join(FACE_SLOTS[i] for i in order))
    if a.prepend_empty:
        prepend_submesh(env, [0, 0, 0])
        slots.insert(0, mats["hz_hide"])
        print("ROUTE> degenerate submesh prepended; %d real groups shifted to slot 1..%d"
              % (len(FACE_SLOTS), len(FACE_SLOTS)))
    if a.empty_first:
        empty_submesh(env, 0)
        print("ROUTE> slot 0 submesh emptied (runtime face material gets a degenerate triangle)")
    if a.hide_eye1_2:
        slot = len(FACE_SLOTS) - 1 + (1 if a.prepend_empty else 0)
        split = split_submesh(env, slot, 100)      # 眼睛1(40) + 眼睛2(60), then 皮肤(178)
        slots[slot:slot + 1] = [mats["hz_hide"], slots[slot]]
        print("ROUTE> split slot %d -> 眼睛1+2 (transparent) + 皮肤 (%d tris)" % (slot, split))
    if a.flip_u:
        mirror_uv(env)
        print("ROUTE> cf_O_face UV0 mirrored (u -> 1-u)")
    if a.mirror_x:
        mirror_x(env)
        print("ROUTE> cf_O_face mirrored in X (positions + normals)")
    for spec in a.push_group:
        gname, _, val = spec.partition("=")
        if gname not in FACE_SLOTS:
            sys.exit("--push-group %r is not one of %s" % (gname, FACE_SLOTS))
        push_group(env, FACE_SLOTS.index(gname), float(val) / 1000.0)
        print("ROUTE> %s pushed %s mm along +Z" % (gname, val))
    hit = 0
    go_names = {o.path_id: _tree(o).get("m_Name") for o in env.objects if o.type.name == "GameObject"}
    for o in env.objects:
        if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
            continue
        t = _tree(o)
        name = go_names.get((t["m_GameObject"] or {}).get("m_PathID"))
        if name != "cf_O_face":
            continue
        if len(t["m_Materials"]) != len(slots):
            print("ROUTE> cf_O_face material array %d -> %d (submesh split)"
                  % (len(t["m_Materials"]), len(slots)))
        t["m_Materials"] = [{"m_FileID": 0, "m_PathID": p} for p in slots]
        o.save_typetree(t)
        hit += 1
    if hit != 1:
        sys.exit("cf_O_face: %d renderers matched, expected 1" % hit)
    print("ROUTE> cf_O_face: %d slots -> %s"
          % (len(slots), ", ".join("%s=%s" % (g, "hz_hide" if i in xhidden else GROUP_MAT[g])
                                 for i, g in enumerate(FACE_SLOTS))))

    if not a.no_hide_dupes:
        hidden = []
        for o in env.objects:
            if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
                continue
            t = _tree(o)
            name = go_names.get((t["m_GameObject"] or {}).get("m_PathID"))
            if name not in DUPES:
                continue
            t["m_Materials"] = [{"m_FileID": 0, "m_PathID": mats["hz_hide"]}]
            o.save_typetree(t)
            hidden.append(name)
        print("ROUTE> transparent: %s" % ", ".join(hidden))

    if a.uv_debug_tex:
        uv_debug(env, a.uv_debug_tex)
        print("ROUTE> uv chart written into %s" % a.uv_debug_tex)

    if a.disable_dupes:
        off = []
        for o in env.objects:
            if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
                continue
            t = _tree(o)
            name = go_names.get((t["m_GameObject"] or {}).get("m_PathID"))
            if name not in DUPES:
                continue
            t["m_Enabled"] = 0
            o.save_typetree(t)
            off.append(name)
        print("ROUTE> disabled: %s" % ", ".join(off))

    if a.neck_taper:
        parts = [float(x) for x in a.neck_taper.split(":")]
        neck_taper(env, radius=parts[0],
                   **dict(zip(("axis_z", "below", "reach", "z_max", "lift"), parts[1:])))

    if a.fill_holes is not None:
        fill_holes(env, y_max=a.fill_holes, atlas=Image.open(face_png).convert("RGB"))

    if a.underside_match is not None:
        match_underside(env, darken=a.underside_match,
                        atlas=Image.open(face_png).convert("RGB"))

    if a.neck_seal:
        parts = [float(x) for x in a.neck_seal.split(":")]
        seal_neck(env, radius=parts[0], **dict(zip(("axis_z", "tone"), parts[1:])),
                  atlas=Image.open(face_png).convert("RGB"))

    hc_package.save(env, a.out)
    print("WROTE %s (%d B)" % (a.out, os.path.getsize(a.out)))

    tex, mats2, renderers = readback(UnityPy.load(a.out))
    print("VERIFY> textures %s" % {k: tex[k] for k in
                                   (a.skin_texture, "cf_eyelash_up_03", "cf_eye_01") if k in tex})
    for n in ("hz_skin", "hz_lash", "hz_eye", "hz_hide"):
        print("VERIFY> %s shader=%s main=%s" % (n, mats2[n][0], mats2[n][1]))
    for name, texs in renderers:
        if name in ("cf_O_face",) or name in DUPES:
            print("VERIFY> %-16s %s" % (name, texs))


if __name__ == "__main__":
    main()