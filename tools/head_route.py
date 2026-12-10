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


def seal_boundary(env, depth=0.004, y_max=0.05, uv=(0.76, 0.60), name="cf_O_face"):
    """Give the open border of the face plate a thin inward lip.

    The plate's own edge is a bare border: where it fails to touch the neighbouring sheet (the jaw's
    underside, the nape) the gap runs straight through the head and prints as a hard dark line under
    the chin. Extruding the border a few millimetres toward the head's centre and stitching the two
    rims together turns every such slit into a closed, skin-coloured surface.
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
    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    edge = {}
    for k in range(0, len(idx), 3):
        a, b, c = idx[k], idx[k + 1], idx[k + 2]
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            edge[key] = edge.get(key, 0) + 1
    adj = {}
    for e, k in edge.items():
        if k != 1:
            continue
        adj.setdefault(e[0], []).append(e[1])
        adj.setdefault(e[1], []).append(e[0])
    loops, done = [], set()
    for s in sorted(adj):
        if s in done:
            continue
        loop, cur, prev = [s], s, None
        done.add(s)
        while True:
            nxt = [v for v in adj[cur] if v != prev and v not in done]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            done.add(cur)
            loop.append(cur)
        loops.append(loop)
    use = []
    for lp in loops:
        m = len(lp)
        low = [P[v, 1] < y_max for v in lp]
        if not any(low):
            continue
        if all(low):
            if len(lp) >= 8 and np.ptp(P[np.array(lp), 0]) > 0.04:
                use.append(lp)
            continue
        # keep the contiguous runs of low vertices (the jaw's edge inside the plate's big outline)
        k = 0
        while k < m:
            if not low[k]:
                k += 1
                continue
            j = k
            run = []
            while low[j % m] and len(run) < m:
                run.append(lp[j % m])
                j += 1
            k = j + 1
            if len(run) >= 8 and np.ptp(P[np.array(run), 0]) > 0.04:
                use.append(run)
    if not use:
        print("SEAL-EDGE> no border run below y=%.3f" % y_max)
        return 0
    centre = P.mean(0)
    streams = {s: [data[offs[s] + i * strides[s]: offs[s] + (i + 1) * strides[s]] for i in range(n)]
               for s in sorted(strides)}
    added = 0
    tris = []
    for lp in use:
        twin = []
        for v in lp:
            d = P[v] - centre
            norm = float(np.linalg.norm(d)) or 1.0
            pos = P[v] - d / norm * depth
            for s in streams:
                streams[s].append(streams[s][v])
            i = len(streams[pos_ch["stream"]]) - 1
            row = bytearray(streams[pos_ch["stream"]][i])
            struct.pack_into("<3f", row, pos_ch["offset"], *pos)
            streams[pos_ch["stream"]][i] = bytes(row)
            row = bytearray(streams[uv_ch["stream"]][i])
            struct.pack_into("<2f", row, uv_ch["offset"], *uv)
            streams[uv_ch["stream"]][i] = bytes(row)
            twin.append(i)
            added += 1
        m = len(lp)
        for k in range(m - 1):
            a, b = lp[k], lp[k + 1]
            c, d = twin[k + 1], twin[k]
            tris += [a, b, c, a, c, d, a, c, b, a, d, c]
    buf = bytearray()
    for s in sorted(streams):
        while len(buf) % 16:
            buf.append(0)
        for r in streams[s]:
            buf.extend(r)
    vd["m_DataSize"] = bytes(buf)
    vd["m_VertexCount"] = n + added
    last = t["m_SubMeshes"][-1]
    if last["firstByte"] // 4 + last["indexCount"] != len(idx):
        sys.exit("SEAL-EDGE> last submesh is not the tail of the index buffer")
    idx.extend(tris)
    last["indexCount"] += len(tris)
    t["m_IndexBuffer"] = list(struct.pack("<%dI" % len(idx), *idx))
    obj.save_typetree(t)
    print("SEAL-EDGE> %d loop(s) (%s verts), %d lip verts, %d tris"
          % (len(use), "/".join(str(len(lp)) for lp in use), added, len(tris) // 3))
    return added


def weld_seams(env, dist=0.003, name="cf_O_face"):
    """Snap the boundary vertices of neighbouring pieces onto each other.

    The head is stitched from separate sheets, so wherever two sheets meet they leave a hairline gap:
    on screen that prints as a crack with the unlit backside showing through (a red zig-zag beside the
    ear, a rectangle on the nape). Welding boundary vertices that sit within `dist` of a different
    piece closes those cracks without changing the silhouette.
    """
    try:
        from scipy.spatial import cKDTree
    except ImportError:                          # fall back to a brute-force radius search
        def cKDTree(data):
            d = np.asarray(data, np.float64)

            class _T(object):
                def query_ball_point(self, x, r):
                    dd = ((d - np.asarray(x, np.float64)) ** 2).sum(-1)
                    return np.nonzero(dd <= r * r)[0].tolist()

            return _T()

    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(ch, n)
    data = bytearray(bytes(vd["m_DataSize"]))
    pos_ch = ch[0]
    P = np.array([struct.unpack_from("<3f", data, offs[0] + i * strides[0]) for i in range(n)])
    ib = bytes(t["m_IndexBuffer"])
    total = sum(s["indexCount"] for s in t["m_SubMeshes"])
    idx = np.frombuffer(ib, dtype="<u4" if len(ib) != 2 * total else "<u2", count=total).astype(np.int64)
    T = idx.reshape(-1, 3)

    edge = {}
    for a, b, c in T:
        for u, v in ((a, b), (b, c), (c, a)):
            key = (min(u, v), max(u, v))
            edge[key] = edge.get(key, 0) + 1
    border = sorted({v for e, k in edge.items() if k == 1 for v in e})
    if not border:
        print("WELD> no boundary vertices")
        return 0

    parent = np.arange(n)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b, c in T:
        for u, v in ((a, b), (b, c)):
            ra, rb = find(u), find(v)
            if ra != rb:
                parent[rb] = ra

    bp = P[border]
    tree = cKDTree(bp)
    group = {}
    merged = 0
    for i, v in enumerate(border):
        for j in tree.query_ball_point(bp[i], dist):
            w = border[j]
            if find(v) == find(w):
                continue
            key = min(v, w)
            group.setdefault(key, set()).update((v, w))
            merged += 1
    for verts in group.values():
        target = P[sorted(verts)].mean(0)
        for v in verts:
            o = offs[pos_ch["stream"]] + v * strides[pos_ch["stream"]] + pos_ch["offset"]
            struct.pack_into("<3f", data, o, *target)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)
    print("WELD> %d boundary verts, %d cross-piece pairs within %.1f mm, %d groups snapped"
          % (len(border), merged, dist * 1000, len(group)))
    return len(group)


def drop_pieces(env, y_max=0.05, z_max=0.03, name="cf_O_face"):
    """Delete whole connected pieces whose bounding box lies under y_max and behind z_max.

    The source head ships with its own neck stump (three pieces: nape, neck top, neck back). Inside
    the game the body already has a neck, so the stump sits next to it out of alignment and prints
    as a second neck. Those pieces are completely below the jaw line and behind the face, so the box
    test isolates them without touching the jaw's own underside.
    """
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(ch, n)
    raw = bytes(vd["m_DataSize"])
    P = np.array([struct.unpack_from("<3f", raw, offs[0] + i * strides[0]) for i in range(n)])
    ib = bytes(t["m_IndexBuffer"])
    submeshes = t["m_SubMeshes"]
    total = sum(s["indexCount"] for s in submeshes)
    wide = len(ib) != 2 * total
    idx = np.frombuffer(ib, dtype="<u4" if wide else "<u2", count=total).astype(np.int64)
    T = idx.reshape(-1, 3)

    parent = np.arange(n)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b, c in T:
        for u, v in ((a, b), (b, c)):
            ra, rb = find(u), find(v)
            if ra != rb:
                parent[rb] = ra
    members = {}
    for v in range(n):
        members.setdefault(find(v), []).append(v)
    doomed = set()
    for verts in members.values():
        Q = P[np.array(verts)]
        if Q[:, 1].max() < y_max and Q[:, 2].max() < z_max:
            doomed.update(verts)
    if not doomed:
        print("DROP> nothing below y=%.3f behind z=%.3f" % (y_max, z_max))
        return 0

    keep = np.array([not (a in doomed and b in doomed and c in doomed) for a, b, c in T])
    new_idx = T[keep].reshape(-1)
    sub_order = np.repeat(np.arange(len(submeshes)), [s["indexCount"] // 3 for s in submeshes])
    new_sub = sub_order[keep]
    buf = bytearray()
    fmt = "<I" if wide else "<H"
    starts = {}
    for si in range(len(submeshes)):
        tri = new_idx.reshape(-1, 3)[new_sub == si]
        buf += np.asarray(tri.reshape(-1), dtype="<u4" if wide else "<u2").tobytes()
        starts[si] = len(tri)
    # rebuild ranges in submesh order
    pos = 0
    vert_lo, vert_hi = 0, 0
    for si, s in enumerate(submeshes):
        tri = new_idx.reshape(-1, 3)[new_sub == si]
        if len(tri):
            vert_lo = int(tri.min())
            vert_hi = int(tri.max()) + 1
        s["firstByte"] = pos * 12
        s["indexCount"] = len(tri) * 3
        s["firstVertex"] = vert_lo
        s["vertexCount"] = max(0, vert_hi - vert_lo)
        pos += len(tri)
    t["m_IndexBuffer"] = bytes(buf)
    obj.save_typetree(t)
    dropped = int((~keep).sum())
    print("DROP> removed %d pieces (y<%.3f, z<%.3f): %d verts, %d tris; mesh now %d tris"
          % (len(members), y_max, z_max, len(doomed), dropped, len(T) - dropped))
    return dropped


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


def scale_group(env, slot, sx=1.0, sy=None, sz=None, name="cf_O_face"):
    """Scale one group about its own bounding-box centre (used to fit the tooth card to the mouth)."""
    sy = sx if sy is None else sy
    sz = sx if sz is None else sz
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
    P = np.array([struct.unpack_from("<3f", data, offs[0] + i * strides[0]) for i in range(n)])
    c = P[sorted(verts)].mean(0)
    for i in verts:
        o = offs[pos_ch["stream"]] + i * strides[pos_ch["stream"]] + pos_ch["offset"]
        x, y, z = P[i]
        struct.pack_into("<3f", data, o, c[0] + (x - c[0]) * sx, c[1] + (y - c[1]) * sy,
                         c[2] + (z - c[2]) * sz)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)
    return len(verts)


def recolor_group(env, slot, uv, name="cf_O_face"):
    """Point every vertex of one group at a single texel.

    The mouth's cavity is a cup the flat skin material cannot shade, so it prints as a salmon sheet
    that reads as a foreign object inside the mouth. Flattening it onto a dark texel of the same
    atlas turns it back into a cavity; the group's own painted detail is invisible at that size.
    """
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(ch, n)
    data = bytearray(bytes(vd["m_DataSize"]))
    uv_ch = next(c for c in ch if c["dimension"] == 2 and c["format"] == 0)
    idx = struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"]))
    s = t["m_SubMeshes"][slot]
    start = s["firstByte"] // 4
    verts = {idx[start + k] for k in range(s["indexCount"])}
    for i in verts:
        o = offs[uv_ch["stream"]] + i * strides[uv_ch["stream"]] + uv_ch["offset"]
        struct.pack_into("<2f", data, o, uv[0], uv[1])
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)
    return len(verts)


def neck_taper(env, radius=0.02, axis_z=None, below=-0.02, reach=0.075, z_max=0.03,
               lift=0.0, z_min=-1.0, slots=None, name="cf_O_face"):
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
    allowed = None
    if slots:
        allowed = set()
        for si in slots:
            s = t["m_SubMeshes"][si]
            start = s["firstByte"] // 4
            allowed.update(idx[start:start + s["indexCount"]])
    sel = [v for v in range(n)
           if (allowed is None or v in allowed)
           and P[v, 1] < below and z_min < P[v, 2] < z_max
           and np.hypot(P[v, 0], P[v, 2] - axis_z) < reach]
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


def fill_holes(env, y_max=0.02, z_max=0.05, min_verts=5, atlas=None, name="cf_O_face"):
    """Close the openings left in the head's underside with skin-coloured fans.

    The source mesh is stitched from eleven painted pieces, and around the throat the seams leave
    real holes: with the body's neck behind them they read as a dark notch under the jaw. Every
    border loop that lies wholly below y_max and behind z_max gets a fan through a centre vertex,
    painted with the same plain skin texel the flat materials use. The z bound matters: the mouth's
    aperture is an open border loop too, and a fan across it prints a pale sheet inside the mouth
    that hides the cavity and the teeth.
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
        if len(loop) >= min_verts and P[loop, 1].max() < y_max and P[loop, 2].max() < z_max:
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


def match_underside(env, darken=1.0, y_max=0.02, z_max=0.045, atlas=None, ramp=None,
                    name="cf_O_face"):
    """Repaint the jaw's underside with the tone of the chin right in front of it.

    The chin's front and its underside come from different atlas islands, so with flat (unlit)
    materials the seam between them prints as a hard V-shaped tone step under the jaw where the
    game shows one soft curve. Painting the underside with the tone sampled just above the seam
    makes the step disappear; darken < 1 adds back a little of the shadow the flat material drops.

    With ramp=(U, V_BRIGHT, V_DARK, AXIS_Z) the underside instead samples a vertical slice of the
    cheek's own painted shading, bright at the jaw's rim and darker toward the neck, by how deep the
    vertex sits. That keeps the surface from reading as a flat board: an unlit material has no
    shading of its own, so the gradient has to come from the atlas.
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
    if ramp is not None and sel:
        u0, v_bright, v_dark, axis_z = ramp
        rad = np.array([float(np.hypot(P[v, 0], P[v, 2] - axis_z)) for v in sel])
        lo, hi = float(rad.min()), float(rad.max())
        span = (hi - lo) or 1e-6
        for v, rr in zip(sel, rad):
            frac = 1.0 - (rr - lo) / span          # 1 at the neck, 0 at the jaw's rim
            off = offs[uv_ch["stream"]] + v * strides[uv_ch["stream"]] + uv_ch["offset"]
            struct.pack_into("<2f", data, off, u0, v_bright + frac * (v_dark - v_bright))
        vd["m_DataSize"] = bytes(data)
        obj.save_typetree(t)
        print("SHADE> %d underside verts on a ramp u=%.3f v %.2f->%.2f about z=%+.3f (r %.3f..%.3f)"
              % (len(sel), u0, v_bright, v_dark, axis_z, lo, hi))
        return
    for v in sel:
        off = offs[uv_ch["stream"]] + v * strides[uv_ch["stream"]] + uv_ch["offset"]
        struct.pack_into("<2f", data, off, *flat)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)
    print("SHADE> %d underside verts -> uv=(%.3f, %.3f) colour=%s (chin %s x %.2f)"
          % (len(sel), flat[0], flat[1], img[int((1 - flat[1]) * h), int(flat[0] * w)],
             target.round().astype(int), darken))


def seal_neck(env, radius=0.026, axis_z=-0.032, tone=0.88, y_max=0.0, atlas=None,
              slots=None, name="cf_O_face"):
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
    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    allowed = None
    if slots:
        allowed = set()
        for si in slots:
            s = t["m_SubMeshes"][si]
            start = s["firstByte"] // 4
            allowed.update(idx[start:start + s["indexCount"]])
    ring = [v for v in range(n)
            if (allowed is None or v in allowed)
            and P[v, 1] < y_max
            and abs(float(np.hypot(P[v, 0], P[v, 2] - axis_z)) - radius) < 0.002]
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


def push_all(env, dz=0.0, name="cf_O_face"):
    """Slide every vertex of the head along +Z (a rigid move of the whole head)."""
    obj = _mesh_tree(env, name)
    t = _tree(obj)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(ch, n)
    data = bytearray(bytes(vd["m_DataSize"]))
    pos_ch = ch[0]
    for i in range(n):
        o = offs[pos_ch["stream"]] + i * strides[pos_ch["stream"]] + pos_ch["offset"]
        x, y, z = struct.unpack_from("<3f", data, o)
        struct.pack_into("<3f", data, o, x, y, z + dz)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)
    print("PUSH> all %d verts moved z %+.1f mm" % (n, dz * 1000))


def align_neck(env, dz=0.029, scale=0.83, y_zero=0.030, y_full=-0.010, axis_z=0.0,
               y_max=0.05, z_max=0.03, name="cf_O_face"):
    """Slide the source model's own neck onto the body's neck.

    The source head ships with a neck of its own: a back panel, a lower panel and a nape card.
    Measured against the body's neck the assembly sits dz behind it (the body's neck is centred on
    z~0, the model's on z~-0.03) and is `scale` too wide, which is why it prints as a second neck
    standing next to the game's. Moving the panels onto the body's neck - fading the move out
    towards the card's top, which has to stay on the skull - turns them into the neck's own back
    surface, which is exactly the part the body leaves open.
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
    ib = bytes(t["m_IndexBuffer"])
    total = sum(s["indexCount"] for s in t["m_SubMeshes"])
    idx = np.frombuffer(ib, dtype="<u4" if len(ib) != 2 * total else "<u2", count=total).astype(np.int64)
    T = idx.reshape(-1, 3)

    parent = np.arange(n)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b, c in T:
        for u, v in ((a, b), (b, c)):
            ra, rb = find(u), find(v)
            if ra != rb:
                parent[rb] = ra
    members = {}
    for v in range(n):
        members.setdefault(find(v), []).append(v)
    sel = set()
    for verts in members.values():
        Q = P[np.array(verts)]
        if Q[:, 1].max() < y_max and Q[:, 2].max() < z_max:
            sel.update(verts)
    if not sel:
        print("ALIGN> no neck pieces below y=%.3f behind z=%.3f" % (y_max, z_max))
        return
    sel = sorted(sel)
    ys = P[sel, 1]
    span = (y_zero - y_full) or 1e-6
    w = np.clip((y_zero - ys) / span, 0.0, 1.0)
    w = w * w * (3.0 - 2.0 * w)
    f = 1.0 + (scale - 1.0) * w
    new = P[sel].copy()
    new[:, 0] *= f
    new[:, 2] = axis_z + (new[:, 2] - axis_z) * f + dz * w
    for v, p in zip(sel, new):
        o = offs[pos_ch["stream"]] + v * strides[pos_ch["stream"]] + pos_ch["offset"]
        struct.pack_into("<3f", data, o, *p)
    vd["m_DataSize"] = bytes(data)
    obj.save_typetree(t)
    print("ALIGN> %d neck verts moved dz=%+.1f mm, scale %.3f about z=%+.3f "
          "(y %+.3f full, %+.3f none); z now %+.3f..%+.3f"
          % (len(sel), dz * 1000, scale, axis_z, y_full, y_zero,
             P[sel, 2].min() + 0.0, new[:, 2].max()))


def neck_plug(env, y_top=0.014, y_bot=-0.050, axis_z=0.003, over=0.005, arc=240.0,
              cols=41, rings=5, base_r=0.0315, front_r=0.0065,
              uv_u=0.76, v_top=0.62, v_bot=0.80, name="cf_O_face"):
    """Close the body's neck mouth with a skin-coloured funnel that hides inside the jaw.

    The game's body ends in an open tube at the *back* of the neck (rim around y=+0.005,
    z=-0.02) and the source head's underside stops just short of it, so low and three-quarter
    cameras look straight down that tube: the dark wedge under the jaw. The game's own head
    closes the same spot with its throat funnel, so this adds the equivalent piece: an arc
    that starts just above the neck's rim, overhangs it by a few mm, and spirals down inside
    the neck's own wall, where nothing can see it. The front 120 degrees is left out on
    purpose - that is where the mouth cavity sits, and a patch there prints as a pale sheet
    behind the teeth.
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

    # geometry: rings from just above the neck's rim down inside its wall
    ang = np.radians(np.linspace(-arc / 2.0, arc / 2.0, cols))      # 0 = straight back
    prof = base_r + front_r * (0.5 + 0.5 * np.cos(np.pi - ang))     # wide at the front
    dk = np.linspace(over, -0.006, rings)
    yk = np.linspace(y_top, y_bot, rings)
    half = (cols - 1) / 2.0
    t_end = np.abs(np.arange(cols) - half) / half                   # 0 mid, 1 at the arc's ends
    win = np.clip((1.0 - t_end) / 0.45, 0.0, 1.0)
    win = win * win * (3.0 - 2.0 * win)                             # smoothstep
    rows = []
    for rr, yy in zip(dk, yk):
        r = prof + rr * win + (-0.007) * (1.0 - win)                # ends sink into the neck's wall
        rows.append(np.stack([r * np.sin(ang), np.full(cols, yy), axis_z - r * np.cos(ang)], 1))
    pts = [np.array([0.0, y_top, axis_z]), np.array([0.0, y_bot, axis_z])] + \
          [p for row in rows for p in row]
    pts = np.array(pts)
    NT, NB = 0, 1

    def vid(k, j):
        return 2 + k * cols + j

    tris = []
    for j in range(cols - 1):
        tris.append((NT, vid(0, j), vid(0, j + 1)))
        tris.append((NB, vid(rings - 1, j + 1), vid(rings - 1, j)))
    for k in range(rings - 1):
        for j in range(cols - 1):
            a, b, c, d = vid(k, j), vid(k, j + 1), vid(k + 1, j + 1), vid(k + 1, j)
            tris.append((a, b, c))
            tris.append((a, c, d))
    for j in (0, cols - 1):                              # side walls close the arc
        for k in range(rings - 1):
            tris.append((NT, vid(k, j), vid(k + 1, j)))
        tris.append((NT, vid(rings - 1, j), NB))
    tris = tris + [(c, b, a) for a, b, c in tris]         # both windings: never see through

    # vertex rows: clone the neck's nearest existing vertex so the weights are the head's own
    near = [v for v in range(n) if P[v, 1] < 0.03 and abs(P[v, 2] - axis_z) < 0.06
            and abs(P[v, 0]) < 0.06]
    tpl = min(near, key=lambda v: abs(P[v, 1] - 0.01) + abs(P[v, 2] - axis_z)) if near else 0
    streams = {}
    for s in sorted(strides):
        streams[s] = [data[offs[s] + i * strides[s]: offs[s] + (i + 1) * strides[s]] for i in range(n)]
    for i, p in enumerate(pts):
        for s in streams:
            streams[s].append(streams[s][tpl])
        frac = (y_top - p[1]) / (y_top - y_bot)
        row = bytearray(streams[pos_ch["stream"]][n + i])
        struct.pack_into("<3f", row, pos_ch["offset"], *p)
        streams[pos_ch["stream"]][n + i] = bytes(row)
        row = bytearray(streams[uv_ch["stream"]][n + i])
        struct.pack_into("<2f", row, uv_ch["offset"], uv_u,
                         v_top + max(-0.2, min(1.2, frac)) * (v_bot - v_top))
        streams[uv_ch["stream"]][n + i] = bytes(row)
    buf = bytearray()
    for s in sorted(streams):
        while len(buf) % 16:
            buf.append(0)
        for r in streams[s]:
            buf.extend(r)
    vd["m_DataSize"] = bytes(buf)
    vd["m_VertexCount"] = n + len(pts)

    idx = list(struct.unpack("<%dI" % (len(t["m_IndexBuffer"]) // 4), bytes(t["m_IndexBuffer"])))
    last = t["m_SubMeshes"][-1]
    if last["firstByte"] // 4 + last["indexCount"] != len(idx):
        sys.exit("PLUG> last submesh is not the tail of the index buffer")
    for tri in tris:
        idx.extend(n + i for i in tri)
    last["indexCount"] += 3 * len(tris)
    t["m_IndexBuffer"] = list(struct.pack("<%dI" % len(idx), *idx))
    obj.save_typetree(t)
    print("PLUG> %d verts, %d tris: arc %.0f deg, cols %d, rings %d, radius %.3f..%.3f, "
          "y %+.3f..%+.3f (over %+.1f mm), uv u=%.2f v %.2f->%.2f"
          % (len(pts), len(tris), arc, cols, rings, prof.min() + dk.min(), prof.max() + dk.max(),
             y_top, y_bot, over * 1000, uv_u, v_top, v_bot))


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
    ap.add_argument("--seal-boundary", default=None, metavar="MM[:Y_MAX]",
                    help="extrude the face plate's open border a few mm inward and stitch it, so a "
                         "slit between two sheets cannot be seen through")
    ap.add_argument("--weld-seams", type=float, default=None, metavar="MM",
                    help="snap boundary vertices of neighbouring pieces onto each other, closing the "
                         "hairline cracks between the stitched sheets of the head")
    ap.add_argument("--drop-pieces", default=None, metavar="Y_MAX:Z_MAX",
                    help="delete whole connected pieces lying under y_max and behind z_max (the "
                         "source head's own neck stump, which prints as a second neck inside the game)")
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
    ap.add_argument("--scale-group", action="append", default=[], metavar="NAME=SX[:SY[:SZ]]",
                    help="scale one group about its own centre (fits the tooth card to the mouth)")
    ap.add_argument("--recolor-group", action="append", default=[], metavar="NAME=U,V",
                    help="flatten one group onto a single atlas texel (used for the mouth cavity)")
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
    ap.add_argument("--neck-taper", action="append", default=[],
                    help="RADIUS[:AXIS_Z[:BELOW[:REACH[:Z_MAX[:LIFT[:Z_MIN]]]]]] in metres: pull the "
                         "jaw underside / nape in under the body's neck radius so the neck covers it")
    ap.add_argument("--fill-holes", default=None, metavar="Y_MAX[:Z_MAX]",
                    help="fan-fill every open loop of the head below this y and behind z_max "
                         "(default 0.05, which keeps the mouth's aperture open); the throat seams "
                         "leave holes that print as a dark notch under the jaw")
    ap.add_argument("--underside-ramp", default=None, metavar="U:V0:V1:AXIS_Z[:Y_MAX[:Z_MAX]]",
                    help="paint the jaw underside with a vertical slice of the cheek's own painted "
                         "shading (flat materials have no shading of their own); the y/z bounds keep "
                         "the repaint off the jaw's sides, where its border prints as a step")
    ap.add_argument("--underside-match", type=float, default=None, metavar="DARKEN",
                    help="repaint the jaw underside with the chin's tone (DARKEN < 1 adds shadow); "
                         "the two islands otherwise meet in a hard V step under the chin")
    ap.add_argument("--neck-seal", default=None,
                    metavar="RADIUS[:AXIS_Z[:TONE[:Y_MAX]]]",
                    help="RADIUS[:AXIS_Z[:TONE[:Y_MAX]]]: close the tapered neck ring with a solid "
                         "cap painted as shadowed skin, so no camera can see into the head's interior")
    ap.add_argument("--push-all", type=float, default=None, metavar="MM",
                    help="move the whole head along +Z (forward); only for testing the claim that the "
                         "head position should be defined by the model's neck")
    ap.add_argument("--align-neck", default=None,
                    metavar="DZ[:SCALE[:Y_ZERO[:Y_FULL[:AXIS_Z[:Y_MAX[:Z_MAX]]]]]]",
                    help="slide the source model's own neck pieces onto the body's neck: DZ in metres, "
                         "SCALE shrinks them to the body's radius, the fade runs from Y_ZERO (unmoved, "
                         "stays on the skull) to Y_FULL (fully moved); Y_MAX/Z_MAX pick the pieces")
    ap.add_argument("--neck-plug", default=None, metavar="Y_TOP:Y_BOT[:AXIS_Z[:OVER[:ARC]]]",
                    help="add a skin funnel that closes the body neck's open mouth (the dark "
                         "wedge under the jaw): arc of the neck's back, overhanging its rim and "
                         "sinking into its wall")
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
    if a.drop_pieces:
        y_txt, _, z_txt = a.drop_pieces.partition(":")
        drop_pieces(env, y_max=float(y_txt), z_max=float(z_txt or 0.03))
    if a.weld_seams:
        weld_seams(env, dist=a.weld_seams / 1000.0)
    if a.seal_boundary:
        d_txt, _, y_txt = a.seal_boundary.partition(":")
        seal_boundary(env, depth=float(d_txt) / 1000.0, y_max=float(y_txt or 0.05))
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
        ntris = _tree(_mesh_tree(env, "cf_O_face"))["m_SubMeshes"][slot]["indexCount"] // 3
        if ntris > 100:
            split = split_submesh(env, slot, 100)   # 眼睛1(40) + 眼睛2(60), then 皮肤
            slots[slot:slot + 1] = [mats["hz_hide"], slots[slot]]
            print("ROUTE> split slot %d -> 眼睛1+2 (transparent) + remainder (%d tris)" % (slot, split))
        else:
            slots[slot] = mats["hz_hide"]
            print("ROUTE> slot %d is eyes only (%d tris) -> transparent" % (slot, ntris))
    if a.flip_u:
        mirror_uv(env)
        print("ROUTE> cf_O_face UV0 mirrored (u -> 1-u)")
    if a.mirror_x:
        mirror_x(env)
        print("ROUTE> cf_O_face mirrored in X (positions + normals)")
    for spec in a.scale_group:
        gname, _, val = spec.partition("=")
        if gname not in FACE_SLOTS:
            sys.exit("--scale-group %r is not one of %s (NAME=SX[:SY[:SZ]])" % (gname, FACE_SLOTS))
        factors = [float(v) for v in val.split(":")]
        done = scale_group(env, FACE_SLOTS.index(gname) + (1 if a.prepend_empty else 0), *factors)
        print("ROUTE> %s scaled by %s about its centre, %d verts" % (gname, factors, done))
    for spec in a.recolor_group:
        gname, _, uvt = spec.partition("=")
        if gname not in FACE_SLOTS:
            sys.exit("--recolor-group %r is not one of %s (NAME=U,V)" % (gname, FACE_SLOTS))
        u0, v0 = [float(x) for x in uvt.split(",")]
        done = recolor_group(env, FACE_SLOTS.index(gname) + (1 if a.prepend_empty else 0), (u0, v0))
        print("ROUTE> %s flattened to uv=(%.3f, %.3f), %d verts" % (gname, u0, v0, done))
    for spec in a.push_group:
        gname, _, val = spec.partition("=")
        if gname not in FACE_SLOTS:
            sys.exit("--push-group %r is not one of %s (NAME=MM)" % (gname, FACE_SLOTS))
        push_group(env, FACE_SLOTS.index(gname) + (1 if a.prepend_empty else 0), float(val) / 1000.0)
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

    t_sub = _tree(_mesh_tree(env, "cf_O_face"))["m_SubMeshes"]
    for spec in a.neck_taper:
        parts = [float(x) for x in spec.split(":")]
        keys = ("axis_z", "below", "reach", "z_max", "lift", "z_min")
        kw = dict(zip(keys, parts[1:]))
        all_slots = kw.pop("z_min", 0.0) == -999.0   # 7th field -999 = act on every slot
        neck_taper(env, radius=parts[0], slots=None if all_slots else [1, len(t_sub) - 1], **kw)

    if a.fill_holes is not None:
        y_max, _, z_txt = a.fill_holes.partition(":")
        fill_holes(env, y_max=float(y_max), z_max=float(z_txt or 0.05),
                   atlas=Image.open(face_png).convert("RGB"))

    if a.underside_ramp:
        ramp = [float(x) for x in a.underside_ramp.split(":")]
        kw = {}
        if len(ramp) > 4:
            kw["y_max"] = ramp[4]
        if len(ramp) > 5:
            kw["z_max"] = ramp[5]
        match_underside(env, atlas=Image.open(face_png).convert("RGB"), ramp=tuple(ramp[:4]), **kw)
    elif a.underside_match is not None:
        match_underside(env, darken=a.underside_match,
                        atlas=Image.open(face_png).convert("RGB"))

    if a.neck_seal:
        parts = [float(x) for x in a.neck_seal.split(":")]
        seal_neck(env, radius=parts[0], slots=[1, len(t_sub) - 1],
                  **dict(zip(("axis_z", "tone", "y_max"), parts[1:])),
                  atlas=Image.open(face_png).convert("RGB"))

    if a.push_all:
        push_all(env, dz=a.push_all / 1000.0)

    if a.align_neck:
        parts = [float(x) for x in a.align_neck.split(":")]
        keys = ("dz", "scale", "y_zero", "y_full", "axis_z", "y_max", "z_max")
        align_neck(env, **dict(zip(keys, parts)))

    if a.neck_plug:
        parts = [float(x) for x in a.neck_plug.split(":")]
        neck_plug(env, **dict(zip(("y_top", "y_bot", "axis_z", "over", "arc"), parts)))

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