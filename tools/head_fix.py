# -*- coding: utf-8 -*-
"""Pack-level material/texture fixes for the Hanabi head (making side, never touches the game).

Two rules learned from the bridge runs drive this tool:

1. The game rebuilds the *eye* material at runtime through `lif_main_eye`, so a pack-side eye
   texture only reaches the screen once the material stops being an eye material - hence
   `--eye-shader lif_main_acs`. The same applies to the other decal layers, which is what
   `--flat-shader  SUBSTR=SHADER` is for.
2. The face material carries runtime decal slots (lip / lip line / nose / cheek). The mod points
   all of them at `cf_black_makeup`, a 16x16 black tile; zeroing that tile's pixels (alpha 0)
   removes those overlays in one edit so the baked face atlas shows through instead.

Usage
-----
  python tools\\head_fix.py --bundle out\\scratch\\hanabi_head01_orig.unity3d --out out\\scratch\\fixed.unity3d ^
      --src-face out\\scratch\\src_head.npz ^
      --eye-atlas out\\scratch\\src_tex\\脸.png --eye-png out\\scratch\\src_tex\\眼睛.png --eye-size 1024 ^
      --flat-shader hitomi=lif_main_acs --flat-shader eyelash_up=lif_main_acs ^
      --flat-shader mayuge=lif_main_acs --clear-texture cf_black_makeup

  `--src-face` swaps the base head's geometry for the source face mesh (real eye holes, the source UV
  layout, so the Hanabi face atlas lands on the surface it was painted for). The source mesh is one
  object with eleven material groups, each painted for its own atlas, so the replacement is split back
  into one submesh per group and the renderer gets one material slot per submesh - see
  `_SRC_FACE_GROUPS`. It is geometry-only and composes with the texture-side flags (`--eye-png`,
  `--eye-size`, `--iris-half`, `--iris-offset`, `--flat-shader`, `--clear-texture`); the
  geometry-editing flags (`--cut-eyes`, `--liner`, `--brow-arc`, `--lash-wing`, `--fix-normals`,
  `--drop-inward`, `--snap`, `--cut-box`) then act on the replaced mesh and were not tuned for it.
"""
import argparse
import copy
import fnmatch
import io
import os
import sys

from PIL import Image, ImageDraw
import UnityPy

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "ab"))
import hc_package  # noqa: E402

IRIS_HALF = 0.39          # default UV half-extent of the iris disc
SCRATCH = os.path.join(_HERE, "..", "out", "scratch")


def _live_tree(obj):
    """Read obj's typetree from its *edited* bytes.

    UnityPy's read_typetree() always re-reads the saved file, so a flag that already edited this
    object lives only in obj.data: the reader has to be pointed back at those bytes first, or the
    next flag would silently work on (and save) the pristine copy.
    """
    if obj.data is None:
        return obj.read_typetree()
    from UnityPy.streams import EndianBinaryReader
    obj.reader = EndianBinaryReader(memoryview(obj.data), endian=obj.reader.endian)
    obj.byte_start = 0
    obj.byte_size = len(obj.data)
    return obj.read_typetree()


def build_eye_atlas(eye, size, iris_half=0.13, ring=(None, None), sclera=(255, 255, 255),
                    offset=(0.0, 0.0)):
    """Eye texture: white sclera, the source iris disc in the middle, optional black lash ring.

    The pack's eyeball mesh paints its whole visible cap with this texture, so the sclera has to be
    white and the iris small - the source's iris is a small disc with white around it. `ring` is
    (inner, outer) in the same 0..0.5 UV units; the ring is what the source draws with the `眉毛`
    mesh (black eyeliner + lashes) which sits buried inside the head in the pack.
    """
    base = Image.new("RGBA", (size, size), sclera + (255,))
    side = max(2, int(round(2 * iris_half * size)))
    disc = Image.open(eye).convert("RGBA").resize((side, side), Image.LANCZOS)
    off_x = int(round((size - side) / 2.0 + offset[0] * size))
    off_y = int(round((size - side) / 2.0 + offset[1] * size))
    base.paste(disc, (off_x, off_y), disc)
    inner, outer = ring
    if inner is not None:
        d = ImageDraw.Draw(base)
        c = size / 2.0
        d.ellipse([c - outer * size, c - outer * size, c + outer * size, c + outer * size],
                  outline=(0, 0, 0, 255), width=max(2, int(outer * size - inner * size)))
    return base


def shader_by_name(env, name):
    for o in env.objects:
        if o.type.name != "Shader":
            continue
        t = o.read_typetree()
        parsed = (t.get("m_ParsedForm") or {}).get("m_Name")
        if parsed == name or t.get("m_Name") == name:
            return o
    return None


def cut_eye_holes(env, rx, ry, zmin):
    """Delete the face triangles that cover the eyes so the eyeballs are seen through them.

    The pack's `cf_O_face` welds down to a single 972-vertex outer boundary and has no eye holes at
    all (vanilla has almond loops ~55x20 mm), so the eyeball geometry has to poke through the skin:
    every in-game eye reads as a slit. This removes the triangles whose centroid falls inside an
    ellipse of half-axes (rx, ry) around each eyeball centre, in front of z > zmin.
    """
    import struct
    sys.path.insert(0, os.path.join(_HERE, "ab"))
    from hc_write_mesh import layout

    def mesh(name):
        for o in env.objects:
            if o.type.name != "Mesh":
                continue
            if o.read_typetree()["m_Name"] == name:
                return o, _live_tree(o)
        return None, None

    centres = []
    for nm in ("cf_O_hitomi_L", "cf_O_hitomi_R"):
        _o, t = mesh(nm)
        c = t["m_LocalAABB"]["m_Center"]
        centres.append((c["x"], c["y"], c["z"], t["m_LocalAABB"]["m_Extent"]["z"]))

    obj, t = mesh("cf_O_face")
    if t is None:
        sys.exit("cf_O_face not in bundle")
    vd = t["m_VertexData"]
    n = vd["m_VertexCount"]
    offs, strides = layout(vd["m_Channels"], n)
    buf = bytes(vd["m_DataSize"])
    P = [struct.unpack_from("<3f", buf, offs[0] + i * strides[0]) for i in range(n)]
    ib = bytes(t["m_IndexBuffer"])
    wide = t.get("m_IndexFormat", 0) == 1 or len(ib) > 2 * 65535
    code = "<%dI" % (len(ib) // 4) if wide else "<%dH" % (len(ib) // 2)
    idx = struct.unpack_from(code, ib)
    tris = [tuple(idx[i:i + 3]) for i in range(0, len(idx), 3)]

    def covered(p):
        if p[2] < zmin:
            return False
        for cx, cy, cz, ez in centres:
            if ((p[0] - cx) / rx) ** 2 + ((p[1] - cy) / ry) ** 2 <= 1.0:
                return True
        return False

    def tri_covered(t3):
        c = [(P[t3[0]][k] + P[t3[1]][k] + P[t3[2]][k]) / 3.0 for k in range(3)]
        return covered(c)

    keep = [t3 for t3 in tris if not tri_covered(t3)]
    print("EYES> face tris %d -> %d (cut %d)" % (len(tris), len(keep), len(tris) - len(keep)))
    flat = [i for t3 in keep for i in t3]
    fmt = "<%dI" % len(flat) if wide else "<%dH" % len(flat)
    t["m_IndexBuffer"] = list(struct.pack(fmt, *flat))
    sm = t["m_SubMeshes"][0]
    sm["indexCount"] = 3 * len(keep)
    sm["firstByte"] = 0
    t["m_SubMeshes"] = [sm]
    obj.save_typetree(t)

    # UV0 = the 2-dimension float channel; the hole rim drawn into the face texture is what makes
    # the eyeliner, because the pack's liner/lash decal meshes sit buried inside the head.
    uv_ch = next(i for i, c in enumerate(t["m_VertexData"]["m_Channels"])
                 if c["dimension"] == 2 and c["format"] == 0)
    c = t["m_VertexData"]["m_Channels"][uv_ch]
    uv = [struct.unpack_from("<2f", buf, offs[c["stream"]] + i * strides[c["stream"]] + c["offset"])
          for i in range(n)]
    edges = {}
    for t3 in keep:
        for a, b in ((t3[0], t3[1]), (t3[1], t3[2]), (t3[2], t3[0])):
            k = (min(a, b), max(a, b))
            edges[k] = edges.get(k, 0) + 1
    adj = {}
    for (a, b), cnt in edges.items():
        if cnt != 1:
            continue
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    loops, seen = [], set()
    for s in adj:
        if s in seen:
            continue
        stack, comp = [s], []
        while stack:
            u = stack.pop()
            if u in seen:
                continue
            seen.add(u)
            comp.append(u)
            stack.extend(adj[u])
        pts = [P[i] for i in comp]
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        if not any((cx - c[0]) ** 2 + (cy - c[1]) ** 2 < 0.03 ** 2 for c in centres):
            continue
        # walk the boundary so the stroke follows the rim instead of zig-zagging across it
        cur, prev, order = comp[0], None, []
        while True:
            order.append(cur)
            nxt = [v for v in adj[cur] if v != prev and v in set(comp)]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            if cur == order[0]:
                break
        loops.append([uv[i] for i in order])
    print("EYES> rim loops: %s" % [len(l) for l in loops])
    return loops


def draw_liner(env, loops, width_px, tex_name="t_head", fit="ring"):
    """Stroke the hole rims into the face atlas: that is where the eyeliner has to live."""
    tex_obj = None
    for o in env.objects:
        if o.type.name != "Texture2D":
            continue
        if tex_name in (o.read_typetree().get("m_Name") or ""):
            tex_obj = o
            break
    if tex_obj is None:
        sys.exit("face atlas %r not in bundle" % tex_name)
    tname = tex_obj.read_typetree().get("m_Name")
    img = tex_obj.read().image.convert("RGBA")
    d = ImageDraw.Draw(img)
    side = img.width
    for loop in loops:
        if len(loop) < 8:
            continue
        if fit == "poly":
            pts = [(((u * 0.5 + 0.5) % 1.0) * side, (1.0 - ((v * 0.5 + 0.5) % 1.0)) * side)
                   for u, v in loop]
            d.line(pts + [pts[0]], fill=(12, 8, 10, 255), width=width_px, joint="curve")
            continue
        # smooth ellipse fitted to the hole rim: the rim itself is a triangle-soup jag, so stroking it
        # directly gives blocky liner - a fitted ring reads as a clean eye line instead
        us = [(u * 0.5 + 0.5) % 1.0 for u, v in loop]
        vs = [(v * 0.5 + 0.5) % 1.0 for u, v in loop]
        cu = sum(us) / len(us)
        cv = sum(vs) / len(vs)
        ru = max(1e-4, sum(abs(u - cu) for u in us) / len(us))
        rv = max(1e-4, sum(abs(v - cv) for v in vs) / len(vs))
        box = [((cu - ru) * side, (1.0 - (cv + rv)) * side), ((cu + ru) * side, (1.0 - (cv - rv)) * side)]
        d.ellipse([box[0][0], box[0][1], box[1][0], box[1][1]], outline=(12, 8, 10, 255), width=width_px)
    tmp = os.path.join(SCRATCH, "face_liner.png")
    img.save(tmp)
    print("LINER> %d rim loop(s) stroked into %s (width %d px)" % (len(loops), tname, width_px))
    return "%s=%s" % (tname, tmp)


def drop_inward_faces(env):
    """Delete front-facing-region triangles whose winding points into the head."""
    import struct
    obj, t, P, tris, wide = _read_face(env)
    import numpy as _np
    A = _np.array([P[a] for a, b, c in tris])
    B = _np.array([P[b] for a, b, c in tris])
    C = _np.array([P[c] for a, b, c in tris])
    cen = (A + B + C) / 3.0
    n = _np.cross(B - A, C - A)
    ctr = (_np.array(P).min(0) + _np.array(P).max(0)) / 2.0
    dot = (n * (cen - ctr)).sum(1)
    front = cen[:, 2] > 0.05
    kill = front & (dot < 0)
    keep = [t3 for t3, k in zip(tris, kill) if not k]
    print("INWARD> front tris %d, dropped %d, kept %d" % (front.sum(), kill.sum(), len(keep)))
    flat = [i for t3 in keep for i in t3]
    t["m_IndexBuffer"] = list(struct.pack("<%d%s" % (len(flat), "I" if wide else "H"), *flat))
    sm = t["m_SubMeshes"][0]
    sm["indexCount"] = 3 * len(keep)
    sm["firstByte"] = 0
    t["m_SubMeshes"] = [sm]
    obj.save_typetree(t)


def snap_face_positions(env, step):
    """Snap the face's vertex positions onto a grid: hairline cracks (unwelded duplicates) close."""
    import struct
    sys.path.insert(0, os.path.join(_HERE, "ab"))
    from hc_write_mesh import layout as _layout
    obj, t = _face_mesh(env)
    vd = t["m_VertexData"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(vd["m_Channels"], n)
    buf = bytearray(bytes(vd["m_DataSize"]))
    moved = 0
    for i in range(n):
        o = offs[0] + i * strides[0]
        p = struct.unpack_from("<3f", buf, o)
        q = tuple(round(v / step) * step for v in p)
        if q != p:
            moved += 1
            struct.pack_into("<3f", buf, o, *q)
    vd["m_DataSize"] = bytes(buf)
    obj.save_typetree(t)
    print("SNAP> cf_O_face %d/%d verts snapped to %.3f mm" % (moved, n, step * 1000))


def shift_mesh(env, subs, dz):
    """Translate a mesh along z so a buried decal (brow / lash) clears the skin."""
    import struct
    sys.path.insert(0, os.path.join(_HERE, "ab"))
    from hc_write_mesh import layout as _layout
    hit = 0
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        t = o.read_typetree()
        if subs not in (t.get("m_Name") or "") or t["m_Name"] == "cf_O_face":
            continue
        t = _live_tree(o)
        vd = t["m_VertexData"]
        n = vd["m_VertexCount"]
        offs, strides = _layout(vd["m_Channels"], n)
        buf = bytearray(bytes(vd["m_DataSize"]))
        for i in range(n):
            o2 = offs[0] + i * strides[0]
            p3 = struct.unpack_from("<3f", buf, o2)
            struct.pack_into("<3f", buf, o2, p3[0], p3[1], p3[2] + dz)
        vd["m_DataSize"] = bytes(buf)
        o.save_typetree(t)
        hit += 1
        print("SHIFT> %s z += %.3f m" % (t["m_Name"], dz))
    if not hit:
        sys.exit("no mesh matched %r" % subs)


PX_REF = 2400.0     # px per metre used only to print mesh moves in the reviewer's pixel scale
TAPER_W = 0.2200    # 1 W in metres: the reviewer's 396 screen px at the 0.75 screen/geometry ratio


def _sim_fit(P, Q):
    """s, R, t with Q ~= s * (R @ P) + t (Umeyama, no reflection)."""
    import numpy as _np

    Pm, Qm = P.mean(0), Q.mean(0)
    Pc, Qc = P - Pm, Q - Qm
    U, S, Vt = _np.linalg.svd(Qc.T @ Pc)
    d = _np.sign(_np.linalg.det(U @ Vt))
    D = _np.diag([1.0, 1.0, d])
    R = U @ D @ Vt
    s = float((S * _np.array([1.0, 1.0, d])).sum() / (Pc ** 2).sum())
    return s, R, Qm - s * (R @ Pm)


def _boundary_loops(tris):
    """Vertex loops of the open boundary of a triangle set."""
    from collections import Counter, defaultdict

    e = Counter()
    for a, b, c in tris:
        for u, v in ((a, b), (b, c), (c, a)):
            e[(min(u, v), max(u, v))] += 1
    adj = defaultdict(list)
    for (u, v), k in e.items():
        if k == 1:
            adj[u].append(v)
            adj[v].append(u)
    loops, seen = [], set()
    for s in sorted(adj):
        if s in seen:
            continue
        stack, comp = [s], []
        seen.add(s)
        while stack:
            u = stack.pop()
            comp.append(u)
            for w in adj[u]:
                if w not in seen:
                    seen.add(w)
                    stack.append(w)
        loops.append(sorted(comp))
    return loops


def _smooth01(t):
    import numpy as _np

    t = _np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def warp_face_meshes(env, labels, specs):
    """j / e / a: chin drop, brow drop and eye-aperture opening, quoted in the source reference frame.

    `labels` is the npz written by tools/head_src_export.py for the mesh this bundle was built from,
    so its vertex/triangle order is the bundle's own: the group labels decide which vertices are lip,
    skin, brow and teeth, and a similarity fit between its positions and the bundle's current vertices
    recovers the frame every displacement is quoted in (npz frame: up = +z, metres).

    Specs (`--mesh-warp`, repeatable):
      chin:DZ:Z_SLIT    shift the 脸+皮肤 vertices below Z_SLIT along -z, falloff zero at Z_SLIT and
                        full at the chin tip; the mouth slit loop is held at exactly zero
      brow:DZ           shift every 眉毛 vertex, and the standalone cf_O_mayuge ribbon, along -z
      ap:OUT:IN[:BAND]  open both eye apertures: upper rim up, lower rim down, by OUT at the temple
                        end and IN at the nose end, tapering to zero over the outer BAND of the width
      taper:SUP:SMID:STIP[:Z0]
                        scale x by a z-dependent factor below Z0: 1.000 at Z0, SUP/SMID/STIP at
                        25/50/75 % of the way down to the chin tip, held at STIP from there to the
                        tip; z and y are untouched, the mouth slit loop is held at exactly zero.
                        A taper deliberately cannot reach above Z0 - the lip band sits there.
    """
    import struct
    import numpy as _np

    sys.path.insert(0, os.path.join(_HERE, "ab"))
    from hc_write_mesh import layout

    z = _np.load(labels, allow_pickle=True)
    V = _np.asarray(z["V"], _np.float64)
    tris = _np.asarray(z["T"], _np.int64).reshape(-1, 3)
    TM = _np.asarray(z["TM"], _np.int64).reshape(-1)
    mats = [str(m).strip() for m in z["mats"]]

    obj, t, P, tris_b, wide = _read_face(env)
    P = _np.asarray(P, _np.float64)
    if len(P) != len(V):
        sys.exit("--mesh-warp: cf_O_face has %d verts, %s labels %d" % (len(P), labels, len(V)))
    if sorted(map(tuple, tris_b)) != sorted(map(tuple, tris.tolist())):
        sys.exit("--mesh-warp: cf_O_face topology differs from %s" % labels)
    s, R, tr = _sim_fit(V, P)
    resid = float(_np.abs(s * (V @ R.T) + tr - P).max())
    print("WARP> frame fit %s -> cf_O_face: s=%.6f, max residual %.2e m" % (os.path.basename(labels), s, resid))
    if resid > 1e-3:
        sys.exit("--mesh-warp: fit residual %.4f m is too large for a rigid+sale frame" % resid)

    def gidx(*names):
        for nm in names:
            if nm in mats:
                return mats.index(nm)
        return None

    g_face, g_skin, g_brow = gidx("脸", "face"), gidx("皮肤"), gidx("眉毛")
    if g_face is None or g_brow is None:
        sys.exit("--mesh-warp: %s needs the 脸 and 眉毛 groups (has %s)" % (labels, mats))
    keep_g = [g for g in (gidx("牙齿"), gidx("舌头"), gidx("口腔")) if g is not None]
    vg = [set() for _ in range(len(V))]
    for gi in range(len(mats)):
        for i in _np.unique(tris[TM == gi].reshape(-1)):
            vg[int(i)].add(gi)

    dw = _np.zeros((len(V), 3))
    ap_rep, chin_rep, brow_rep, taper_rep = {}, {}, {}, {}
    slit_keep = set()
    for spec in specs:
        kind, _, rest = spec.partition(":")
        vals = [float(x) for x in rest.split(":")] if rest else []
        if kind == "chin":
            if len(vals) not in (1, 2):
                sys.exit("--mesh-warp chin wants chin:DZ[:Z_SLIT], got %r" % spec)
            dz, z_slit = vals[0], (vals[1] if len(vals) == 2 else 1.207)
            loops = _boundary_loops(tris[TM == g_face])
            slit = None
            for lp in loops:
                p = V[lp]
                if (30 <= len(lp) <= 50 and abs(p[:, 2].mean() - z_slit) < 0.004
                        and _np.abs(p[:, 0]).max() < 0.03):
                    slit = lp
            sel = [i for i in range(len(V))
                   if V[i, 2] < z_slit and (g_face in vg[i] or (g_skin is not None and g_skin in vg[i]))]
            if slit is not None:
                slit_keep = set(slit)
                sel = [i for i in sel if i not in slit_keep]
            sel = _np.asarray(sel, _np.int64)
            zmin = float(V[sel, 2].min())
            fall = _smooth01((z_slit - V[sel, 2]) / (z_slit - zmin))
            dw[sel, 2] += dz * fall
            chin_rep = dict(verts=int(len(sel)), dz=dz, z_slit=z_slit, z_tip=zmin,
                            slit_verts=(len(slit) if slit is not None else 0),
                            group_counts={mats[g]: int(sum(1 for i in sel if g in vg[int(i)]))
                                          for g in sorted({g for i in sel for g in vg[int(i)]})},
                            max_shift=float(_np.abs(dz)))
            print("WARP> chin: %d verts below z=%.3f (groups %s), falloff 0 at z=%.3f, tip z=%.3f, "
                  "dz %.4f m at the tip, mouth slit %d verts held" %
                  (len(sel), z_slit, {mats[g]: n for g, n in
                                      sorted({g: sum(1 for i in sel if g in vg[int(i)]) for g in
                                              {g for i in sel for g in vg[int(i)]}}.items())},
                   z_slit, zmin, dz, (len(slit) if slit is not None else 0)))
        elif kind == "brow":
            if len(vals) != 1:
                sys.exit("--mesh-warp brow wants brow:DZ, got %r" % spec)
            bsel = _np.asarray([i for i in range(len(V)) if g_brow in vg[i]], _np.int64)
            dw[bsel, 2] += vals[0]
            brow_rep = dict(verts=int(len(bsel)), dz=vals[0])
            print("WARP> brow: %d verts in group %s, dz %+.4f m" % (len(bsel), mats[g_brow], vals[0]))
        elif kind == "ap":
            if len(vals) not in (2, 3):
                sys.exit("--mesh-warp ap wants ap:OUT:IN[:BAND], got %r" % spec)
            out_amt, in_amt = vals[0], vals[1]
            band = vals[2] if len(vals) == 3 else 0.25
            loops = _boundary_loops(tris[TM == g_face])
            cand = [lp for lp in loops
                    if 25 <= len(lp) <= 80
                    and 0.030 < float(V[lp, 0].max() - V[lp, 0].min()) < 0.060
                    and 0.020 < abs(float(V[lp, 0].mean())) < 0.060]
            if len(cand) != 2:
                sys.exit("--mesh-warp ap: expected 2 eye loops in group %s, found %d (%s)"
                         % (mats[g_face], len(cand), [len(c) for c in cand]))
            for lp in cand:
                x = V[lp, 0]
                outer_is_lo = float(x.mean()) < 0
                x_out = float(x.min() if outer_is_lo else x.max())
                x_in = float(x.max() if outer_is_lo else x.min())
                u = (x - x_out) / (x_in - x_out)
                f_out = _smooth01(1.0 - u / band)
                f_in = _smooth01(1.0 - (1.0 - u) / band)
                zz = V[lp, 2]
                mid = 0.5 * (float(zz.min()) + float(zz.max()))
                amt = out_amt * f_out + in_amt * f_in
                dw[lp, 2] += _np.where(zz > mid, amt, -amt)
                ap_rep["x%+.4f" % float(x.mean())] = dict(
                    verts=int(len(lp)), outer="min-x" if outer_is_lo else "max-x",
                    width=float(abs(x_in - x_out)), out_amt=out_amt, in_amt=in_amt, band=band)
                print("WARP> aperture %+.4f: %d rim verts, outer end x=%+.4f, inner x=%+.4f, "
                      "opening +%.4f m at the temple end / +%.4f m at the nose end"
                      % (float(x.mean()), len(lp), x_out, x_in, 2 * out_amt, 2 * in_amt))
        elif kind == "taper":
            if len(vals) not in (3, 4):
                sys.exit("--mesh-warp taper wants taper:SUP:SMID:STIP[:Z0], got %r" % spec)
            s_up, s_mid, s_tip = vals[0], vals[1], vals[2]
            z0 = vals[3] if len(vals) == 4 else 1.207
            loops = _boundary_loops(tris[TM == g_face])
            slit = None
            for lp in loops:
                p = V[lp]
                if (30 <= len(lp) <= 50 and abs(p[:, 2].mean() - 1.207) < 0.004
                        and _np.abs(p[:, 0]).max() < 0.03):
                    slit = lp
            sel = [i for i in range(len(V))
                   if V[i, 2] < z0 and (g_face in vg[i] or (g_skin is not None and g_skin in vg[i]))]
            if slit is not None:
                slit_keep = set(slit)
                sel = [i for i in sel if i not in slit_keep]
            sel = _np.asarray(sel, _np.int64)
            ztip = float(V[sel, 2].min())
            span = z0 - ztip
            a_t = _np.array([0.0, 0.25, 0.50, 0.75, 1.0])
            a_s = _np.array([1.0, s_up, s_mid, s_tip, s_tip])

            def _s_at(uu):
                uu = _np.asarray(uu, _np.float64)
                out = _np.ones_like(uu)
                for j in range(len(a_t) - 1):
                    m = (uu >= a_t[j]) & (uu <= a_t[j + 1])
                    out[m] = a_s[j] + (a_s[j + 1] - a_s[j]) * _smooth01(
                        (uu[m] - a_t[j]) / (a_t[j + 1] - a_t[j]))
                return out

            u = (z0 - V[sel, 2]) / span
            dw[sel, 0] += V[sel, 0] * (_s_at(u) - 1.0)
            rows = []
            for fr in (0.10, 0.35, 0.60, 0.85, 1.00):
                zz = z0 - fr * span
                m0 = (V[:, 2] >= zz - 0.0015) & (V[:, 2] <= zz + 0.0015)
                if m0.sum() < 2:
                    continue
                w0 = float(V[m0, 0].max() - V[m0, 0].min())
                rows.append((zz, w0, w0 * float(_s_at([fr])[0])))
            taper_rep = dict(verts=int(len(sel)), z0=z0, z_tip=ztip,
                             s=[s_up, s_mid, s_tip],
                             max_dx=float(_np.abs(dw[sel, 0]).max()),
                             slit_verts=(len(slit) if slit is not None else 0),
                             rows=rows)
            print("WARP> taper: %d verts below z=%.4f, x-scale 1.000 at %.4f -> %.3f / %.3f / %.3f at "
                  "25/50/75%%, %.3f held to the tip z=%.4f, max |dx| %.4f m = %.1f px, mouth slit %d held"
                  % (len(sel), z0, z0, s_up, s_mid, s_tip, s_tip, ztip,
                     taper_rep["max_dx"], taper_rep["max_dx"] * PX_REF,
                     (len(slit) if slit is not None else 0)))
            for zz, w0, w1 in rows:
                print("WARP>   row z %.4f  width %.4f -> %.4f u  /  %.3f -> %.3f W (W=0.2200 u)"
                      % (zz, w0, w1, w0 / TAPER_W, w1 / TAPER_W))
        else:
            sys.exit("--mesh-warp: unknown move %r (chin / brow / ap / taper)" % kind)

    # ---- keep-sets must not move at all
    keep = _np.zeros(len(V), bool)
    for gi in keep_g:
        keep[_np.unique(tris[TM == gi].reshape(-1))] = True
    if slit_keep:
        keep[sorted(slit_keep)] = True
    moved = _np.abs(dw).sum(1) > 0
    bad = _np.where(keep & moved)[0]
    print("WARP> keep-set (teeth/tongue/cavity/mouth slit) %d verts, moved %d" % (int(keep.sum()), len(bad)))
    if len(bad):
        sys.exit("--mesh-warp: %d protected vertices would move (%s)" % (len(bad), bad[:8].tolist()))
    zmax = float(_np.abs(dw[:, 2]).max())
    print("WARP> z displacement %.4f m at every vertex%s"
          % (zmax, "" if zmax else " (lateral-only move)"))
    print("WARP> per group  (moved / kept / max move in px at %.0f px per metre)" % PX_REF)
    for gi, nm in enumerate(mats):
        vs = _np.unique(tris[TM == gi].reshape(-1))
        mv = _np.abs(dw[vs]).max() * PX_REF
        print("   %-4s verts %4d  moved %4d  kept %4d  max %6.1f px"
              % (nm, len(vs), int((_np.abs(dw[vs]).sum(1) > 0).sum()),
                 int((_np.abs(dw[vs]).sum(1) == 0).sum()), mv))

    # ---- apply
    dl = s * (dw @ R.T)
    newP = P + dl
    ch = t["m_VertexData"]["m_Channels"]
    n = t["m_VertexData"]["m_VertexCount"]
    offs, strides = layout(ch, n)
    pos_ch, nrm_ch, uv_ch, w_ch, i_ch = _vertex_channels(ch)
    buf = bytearray(bytes(t["m_VertexData"]["m_DataSize"]))

    def get_f(c, i):
        return struct.unpack_from("<%df" % c["dimension"], buf,
                                  offs[c["stream"]] + i * strides[c["stream"]] + c["offset"])

    N_old = _np.array([get_f(nrm_ch, i) for i in range(n)], _np.float64) if nrm_ch else None
    N_new, n_weld = _welded_normals(newP, tris.astype(_np.int64))
    if N_old is not None and float(_np.median((N_new * N_old).sum(1))) < 0:
        N_new = -N_new
    for i in range(n):
        struct.pack_into("<3f", buf, offs[pos_ch["stream"]] + i * strides[pos_ch["stream"]] + pos_ch["offset"],
                         *newP[i])
        if nrm_ch is not None:
            struct.pack_into("<3f", buf,
                             offs[nrm_ch["stream"]] + i * strides[nrm_ch["stream"]] + nrm_ch["offset"], *N_new[i])
    t["m_VertexData"]["m_DataSize"] = bytes(buf)
    lo, hi = newP.min(0), newP.max(0)
    t["m_LocalAABB"] = {"m_Center": {"x": float((lo[0] + hi[0]) / 2), "y": float((lo[1] + hi[1]) / 2),
                                     "z": float((lo[2] + hi[2]) / 2)},
                        "m_Extent": {"x": float((hi[0] - lo[0]) / 2), "y": float((hi[1] - lo[1]) / 2),
                                     "z": float((hi[2] - lo[2]) / 2)}}
    obj.save_typetree(t)
    print("WARP> cf_O_face: %d/%d verts moved, normals recomputed (%d welded), aabb %s"
          % (int(moved.sum()), n, n_weld,
             "x %.3f..%.3f y %.3f..%.3f z %.3f..%.3f" % (lo[0], hi[0], lo[1], hi[1], lo[2], hi[2])))

    # ---- the standalone brow ribbon shares the same local frame
    d_may = None
    if brow_rep:
        d_may = s * (R @ _np.array([0.0, 0.0, brow_rep["dz"]]))
        hit = 0
        for o in env.objects:
            if o.type.name != "Mesh":
                continue
            tt = _live_tree(o)
            if (tt.get("m_Name") or "") != "cf_O_mayuge":
                continue
            vd = tt["m_VertexData"]
            m = vd["m_VertexCount"]
            o2, s2 = layout(vd["m_Channels"], m)
            b = bytearray(bytes(vd["m_DataSize"]))
            p2 = _np.array([struct.unpack_from("<3f", b, o2[0] + i * s2[0]) for i in range(m)], _np.float64)
            p2 += d_may
            for i in range(m):
                struct.pack_into("<3f", b, o2[0] + i * s2[0], *p2[i])
            vd["m_DataSize"] = bytes(b)
            l2, h2 = p2.min(0), p2.max(0)
            tt["m_LocalAABB"] = {"m_Center": {"x": float((l2[0] + h2[0]) / 2),
                                              "y": float((l2[1] + h2[1]) / 2),
                                              "z": float((l2[2] + h2[2]) / 2)},
                                 "m_Extent": {"x": float((h2[0] - l2[0]) / 2),
                                              "y": float((h2[1] - l2[1]) / 2),
                                              "z": float((h2[2] - l2[2]) / 2)}}
            o.save_typetree(tt)
            hit += 1
            print("WARP> cf_O_mayuge: %d verts, local delta (%+.5f, %+.5f, %+.5f) m"
                  % (m, d_may[0], d_may[1], d_may[2]))
        if not hit:
            sys.exit("--mesh-warp brow: cf_O_mayuge not in bundle (the brow would only move once)")

    world_after = (newP - tr) @ R / s
    import hashlib

    keep_idx = _np.where(keep)[0]
    nam = {}
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        tt = o.read_typetree()
        nm = tt.get("m_Name") or ""
        if nm.startswith("cf_O_namida"):
            nam[nm] = (tt["m_VertexData"]["m_VertexCount"],
                       hashlib.sha256(tt["m_VertexData"]["m_DataSize"]).hexdigest()[:16])
    audit = dict(s=s, R=R.tolist(), tr=[float(x) for x in tr], chin=chin_rep, brow=brow_rep, aperture=ap_rep,
                 taper=taper_rep,
                 z_tip_before=float(V[:, 2].min()), z_tip_after=float(world_after[:, 2].min()),
                 head_before=float(V[:, 2].max() - V[:, 2].min()),
                 head_after=float(world_after[:, 2].max() - world_after[:, 2].min()),
                 keep_idx=[int(x) for x in keep_idx],
                 keep_hash=hashlib.sha256(P[keep].tobytes()).hexdigest()[:16],
                 keep_counts={mats[g]: int((keep & _np.isin(_np.arange(len(V)),
                                                           _np.unique(tris[TM == g].reshape(-1)))).sum())
                              for g in keep_g},
                 namida=nam)
    if brow_rep:
        bsel = [i for i in range(len(V)) if g_brow in vg[i]]
        audit["brow_before"] = float(V[bsel, 2].mean())
        audit["brow_after"] = float(world_after[bsel, 2].mean())
        audit["brow_chin_before"] = float(V[bsel, 2].mean() - V[:, 2].min())
        audit["brow_chin_after"] = float(world_after[bsel, 2].mean() - world_after[:, 2].min())
    print("WARP> head height %.4f -> %.4f m (%.1f%%); chin tip z %.4f -> %.4f"
          % (audit["head_before"], audit["head_after"],
             100 * (audit["head_after"] / audit["head_before"] - 1),
             audit["z_tip_before"], audit["z_tip_after"]))
    return audit


def verify_warp(path, labels, audit):
    """Reload the written bundle: protected vertices bit-identical, tear meshes bit-identical."""
    import hashlib
    import numpy as _np

    env = UnityPy.load(path)
    obj, t, P, tris_b, wide = _read_face(env)
    P = _np.asarray(P, _np.float64)
    keep = _np.asarray(audit["keep_idx"], _np.int64)
    h = hashlib.sha256(P[keep].tobytes()).hexdigest()[:16]
    s, R, tr = audit["s"], _np.asarray(audit["R"]), _np.asarray(audit["tr"])
    world = (P - tr) @ R / s
    print("VERIFY> protected vertices %d: local hash %s vs %s (%s), world tip %.4f vs %.4f"
          % (len(keep), h, audit["keep_hash"], "match" if h == audit["keep_hash"] else "CHANGED",
             world[:, 2].min(), audit["z_tip_after"]))
    if h != audit["keep_hash"]:
        sys.exit("VERIFY> protected vertices changed")
    if abs(float(world[:, 2].min()) - audit["z_tip_after"]) > 1e-6:
        sys.exit("VERIFY> chin tip off by %.2e m" % (world[:, 2].min() - audit["z_tip_after"]))
    nam = {}
    may = None
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        tt = o.read_typetree()
        nm = tt.get("m_Name") or ""
        if nm.startswith("cf_O_namida"):
            nam[nm] = (tt["m_VertexData"]["m_VertexCount"],
                       hashlib.sha256(tt["m_VertexData"]["m_DataSize"]).hexdigest()[:16])
        if nm == "cf_O_mayuge":
            may = tt["m_VertexData"]["m_VertexCount"]
    same = nam == audit["namida"]
    print("VERIFY> tear meshes %s (%s); cf_O_mayuge %s verts"
          % (", ".join("%s n=%d %s" % (k, c, h2) for k, (c, h2) in sorted(nam.items())),
             "bit-identical" if same else "CHANGED", may))
    if not same:
        sys.exit("VERIFY> tear meshes changed")
    if audit.get("taper"):
        tp = audit["taper"]
        rows = []
        for zz, w0, w1 in tp["rows"]:
            m0 = (world[:, 2] >= zz - 0.0015) & (world[:, 2] <= zz + 0.0015)
            w = float(world[m0, 0].max() - world[m0, 0].min()) if m0.sum() > 1 else float("nan")
            rows.append("z %.4f %.4f->%.4f u" % (zz, w0, w))
        print("VERIFY> taper rows (reloaded): %s" % "; ".join(rows))
    print("VERIFY> head height now %.4f m, brow-chin %.4f m"
          % (float(world[:, 2].max() - world[:, 2].min()),
             float(audit.get("brow_chin_after", float("nan")))))
    zf = _np.load(labels, allow_pickle=True)
    V0 = _np.asarray(zf["V"], _np.float64)
    T0 = _np.asarray(zf["T"], _np.int64).reshape(-1, 3)
    M0 = _np.asarray(zf["TM"], _np.int64).reshape(-1)
    mats0 = [str(m).strip() for m in zf["mats"]]
    loops = _boundary_loops(T0[M0 == mats0.index("脸")])
    holes = [lp for lp in loops
             if 25 <= len(lp) <= 80 and 0.030 < float(V0[lp, 0].max() - V0[lp, 0].min()) < 0.060
             and 0.020 < abs(float(V0[lp, 0].mean())) < 0.060]

    def prof(P, lp):
        x, zz = P[lp, 0], P[lp, 2]
        bins = _np.linspace(float(x.min()), float(x.max()), 9)
        out = []
        for i in range(8):
            m = (x >= bins[i] - 1e-9) & (x <= bins[i + 1] + 1e-9)
            out.append(float(zz[m].max() - zz[m].min()) if m.sum() >= 2 else float("nan"))
        return _np.asarray(out)

    for lp in holes:
        b, a = prof(V0, lp), prof(world, lp)
        bx = float(V0[lp, 0].max() - V0[lp, 0].min())
        ax = float(world[lp, 0].max() - world[lp, 0].min())
        print("VERIFY> aperture %+.3f m: w %.1f -> %.1f px | profile before %s"
              % (float(V0[lp, 0].mean()), bx * PX_REF, ax * PX_REF,
                 " ".join("%.1f" % (v * PX_REF) for v in b)))
        print("                          after %s | ends %.2f/%.2f -> %.2f/%.2f"
              % (" ".join("%.1f" % (v * PX_REF) for v in a),
                 b[0] / b.max(), b[-1] / b.max(), a[0] / a.max(), a[-1] / a.max()))
    return True


def _face_mesh(env):
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        if o.read_typetree()["m_Name"] == "cf_O_face":
            return o, _live_tree(o)
    sys.exit("cf_O_face not in bundle")


def _read_face(env):
    import struct
    sys.path.insert(0, os.path.join(_HERE, "ab"))
    from hc_write_mesh import layout as _layout
    obj, t = _face_mesh(env)
    vd = t["m_VertexData"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(vd["m_Channels"], n)
    buf = bytes(vd["m_DataSize"])
    P = [struct.unpack_from("<3f", buf, offs[0] + i * strides[0]) for i in range(n)]
    ib = bytes(t["m_IndexBuffer"])
    wide = t.get("m_IndexFormat", 0) == 1 or len(ib) > 131070
    code = "<%d%s" % (len(ib) // (4 if wide else 2), "I" if wide else "H")
    idx = struct.unpack_from(code, ib)
    tris = [tuple(idx[i:i + 3]) for i in range(0, len(idx), 3)]
    return obj, t, P, tris, wide


def cut_face_box(env, box):
    """Delete face triangles whose centroid sits inside a box (a surgical probe / cleanup)."""
    import struct
    obj, t, P, tris, wide = _read_face(env)
    x0, x1, y0, y1, z0, z1 = box

    def inside(t3):
        c = [(P[t3[0]][k] + P[t3[1]][k] + P[t3[2]][k]) / 3.0 for k in range(3)]
        return x0 <= c[0] <= x1 and y0 <= c[1] <= y1 and z0 <= c[2] <= z1

    keep = [t3 for t3 in tris if not inside(t3)]
    print("BOX> face tris %d -> %d (cut %d)" % (len(tris), len(keep), len(tris) - len(keep)))
    flat = [i for t3 in keep for i in t3]
    t["m_IndexBuffer"] = list(struct.pack("<%d%s" % (len(flat), "I" if wide else "H"), *flat))
    sm = t["m_SubMeshes"][0]
    sm["indexCount"] = 3 * len(keep)
    sm["firstByte"] = 0
    t["m_SubMeshes"] = [sm]
    obj.save_typetree(t)


def fix_face_normals(env):
    """Recompute the face's vertex normals (area-weighted, welded by position)."""
    import struct
    sys.path.insert(0, os.path.join(_HERE, "ab"))
    from hc_write_mesh import layout

    obj = t = None
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        if o.read_typetree()["m_Name"] == "cf_O_face":
            obj, t = o, _live_tree(o)
            break
    if t is None:
        sys.exit("cf_O_face not in bundle")
    vd = t["m_VertexData"]
    n = vd["m_VertexCount"]
    ch = vd["m_Channels"]
    offs, strides = layout(ch, n)
    buf = bytearray(bytes(vd["m_DataSize"]))
    P = [struct.unpack_from("<3f", buf, offs[0] + i * strides[0]) for i in range(n)]
    ib = bytes(t["m_IndexBuffer"])
    wide = t.get("m_IndexFormat", 0) == 1 or len(ib) > 131070
    idx = struct.unpack_from("<%d%s" % (len(ib) // (4 if wide else 2), "I" if wide else "H"), ib)
    tris = [tuple(idx[i:i + 3]) for i in range(0, len(idx), 3)]

    welded = {}
    remap = []
    for i, p in enumerate(P):
        k = (round(p[0], 5), round(p[1], 5), round(p[2], 5))
        remap.append(welded.setdefault(k, len(welded)))
    acc = [[0.0, 0.0, 0.0] for _ in range(len(welded))]
    for a, b, c in tris:
        u = [P[b][k] - P[a][k] for k in range(3)]
        v = [P[c][k] - P[a][k] for k in range(3)]
        fn = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        for i in (a, b, c):
            w = remap[i]
            for k in range(3):
                acc[w][k] += fn[k]
    nrm = [None] * len(welded)
    for w, a in enumerate(acc):
        L = (a[0] ** 2 + a[1] ** 2 + a[2] ** 2) ** 0.5 or 1.0
        nrm[w] = (a[0] / L, a[1] / L, a[2] / L)
    pos3 = [c for c in ch if c["dimension"] == 3 and c["format"] == 0]
    if len(pos3) < 2:
        sys.exit("face mesh has no normal channel")
    nch = pos3[1]           # [0] is the position stream, [1] the normal stream
    for i in range(n):
        struct.pack_into("<3f", buf, offs[nch["stream"]] + i * strides[nch["stream"]] + nch["offset"],
                         *nrm[remap[i]])
    vd["m_DataSize"] = bytes(buf)
    obj.save_typetree(t)
    print("NORMALS> cf_O_face recomputed (%d verts, %d welded)" % (n, len(welded)))


BLACK_UV = (0.695 * 2.0 - 1.0, 0.770 * 2.0 - 1.0)   # raw UV of the face atlas' black liner texel


def _append_face_geometry(env, addp, newtris):
    """Append `addp` vertices and `newtris` triangles to cf_O_face; returns (n, n2, tris).

    Shared by `--brow-arc` and `--lash-wing`. The face is a skinned mesh, so the appended vertices
    are given: position, normal (0,0,1), the black-liner UV (BLACK_UV, so the stock face material
    paints them black without a new material) and the blend weight/index pair of the nearest
    original vertex (zeroed skinning would collapse them onto the rig origin). The vertex buffer is
    rebuilt stream by stream so the original vertices stay byte-for-byte; `newtris` index the
    appended block (0 == first appended vertex) and are shifted by the original vertex count.
    """
    import struct
    sys.path.insert(0, os.path.join(_HERE, "ab"))
    from hc_write_mesh import FMT_SIZE, layout as _layout

    obj, t = _face_mesh(env)
    vd = t["m_VertexData"]
    n = vd["m_VertexCount"]
    ch = vd["m_Channels"]
    offs, strides = _layout(ch, n)
    buf = bytes(vd["m_DataSize"])
    ib = bytes(t["m_IndexBuffer"])
    wide = t.get("m_IndexFormat", 0) == 1 or len(ib) > 131070
    pos_ch = ch[0]
    if pos_ch["format"] != 0 or pos_ch["dimension"] != 3:
        sys.exit("face mesh position channel is not 3 floats")
    pos3 = [c for c in ch if c["dimension"] == 3 and c["format"] == 0]
    if len(pos3) < 2:
        sys.exit("face mesh has no normal channel")
    nrm_ch = pos3[1]           # [0] is the position stream, [1] the normal stream
    uv_ch = next((c for c in ch if c["dimension"] == 2 and c["format"] == 0), None)
    if uv_ch is None:
        sys.exit("face mesh has no UV0 channel")

    n2 = n + len(addp)
    if not wide and n2 > 65535:
        sys.exit("appended geometry needs 32-bit indices (%d verts)" % n2)
    offs2, strides2 = _layout(ch, n2)
    last = max(strides2)
    nbuf = bytearray(offs2[last] + strides2[last] * n2)     # zero-filled: unset channels stay 0
    for s in strides2:
        o0, o1 = offs[s], offs2[s]
        nbuf[o1:o1 + strides[s] * n] = buf[o0:o0 + strides[s] * n]   # original verts, byte-for-byte
    # The face is skinned (every vertex's blend weights sum to 1), so zeroed skinning would collapse
    # the strips onto the rig origin. Channels 12/13 are blend weight / blend index, the same order
    # hc_write_mesh writes: the appended corners borrow them from the nearest forehead vertex.
    skin = [ch[i] for i in (12, 13) if i < len(ch) and ch[i]["dimension"] > 0]
    P3 = [struct.unpack_from("<3f", buf, offs[0] + j * strides[0]) for j in range(n)] if skin else []
    s0, s1, s2 = strides2[pos_ch["stream"]], strides2[nrm_ch["stream"]], strides2[uv_ch["stream"]]

    for i in range(n, n2):
        p = addp[i - n]
        struct.pack_into("<3f", nbuf, offs2[pos_ch["stream"]] + i * s0 + pos_ch["offset"], *p)
        struct.pack_into("<3f", nbuf, offs2[nrm_ch["stream"]] + i * s1 + nrm_ch["offset"], 0.0, 0.0, 1.0)
        struct.pack_into("<2f", nbuf, offs2[uv_ch["stream"]] + i * s2 + uv_ch["offset"], *BLACK_UV)
        if skin:
            d = min(range(n), key=lambda j: sum((P3[j][k] - p[k]) ** 2 for k in range(3)))
            for c in skin:
                o, q = (offs2[c["stream"]] + d * strides2[c["stream"]] + c["offset"],
                        offs2[c["stream"]] + i * strides2[c["stream"]] + c["offset"])
                nbuf[q:q + c["dimension"] * FMT_SIZE[c["format"]]] = \
                    nbuf[o:o + c["dimension"] * FMT_SIZE[c["format"]]]

    code = "<%d%s" % (len(ib) // (4 if wide else 2), "I" if wide else "H")
    idx = list(struct.unpack_from(code, ib))
    idx.extend(i + n for t3 in newtris for i in t3)   # newtris are local to the appended block
    t["m_IndexBuffer"] = list(struct.pack("<%d%s" % (len(idx), "I" if wide else "H"), *idx))
    sm = t["m_SubMeshes"][0]
    sm["indexCount"] = len(idx)
    sm["firstByte"] = 0
    sm["firstVertex"] = 0
    sm["vertexCount"] = n2
    t["m_SubMeshes"] = [sm]
    vd["m_DataSize"] = bytes(nbuf)
    vd["m_VertexCount"] = n2
    obj.save_typetree(t)
    return n, n2, len(idx) // 3


def add_brow_arcs(env, specs):
    """Append mirrored thin strips to cf_O_face that render as black brows on the forehead.

    The pack ships no brow geometry in front of the skin (`cf_O_mayuge` is buried inside the head),
    and the face atlas is near-black where the eye liner was drawn, so a strip whose every UV sits
    on that liner texel renders black with the stock face material. Each SPEC is
    (Y, Z_OFF, HALF_SPAN, THICK, ARCH): the arc's centre y is `Y + ARCH * sin(pi * s)`, it runs in x
    from HALF_SPAN*0.35 to HALF_SPAN (mirrored for -x, plus one for +x), sits at absolute z Z_OFF
    (just in front of the forehead skin at 0.085..0.095) and is THICK tall in y. Every other stream
    is written as zeros except blend weight/index, which come from the nearest forehead vertex (the
    face is a skinned mesh: a zero-weight vertex is skinned to the origin, not to the head).
    """
    import math

    SEG = 12                       # segments per arc strip
    addp, newtris = [], []
    for Y, Z_OFF, half_span, thick, arch in specs:
        if half_span <= 0 or thick <= 0:
            sys.exit("brow arc needs HALF_SPAN > 0 and THICK > 0, got %r" % ((Y, Z_OFF, half_span, thick, arch),))
        hh = thick / 2.0
        x_in, x_out = half_span * 0.35, half_span
        for sgn in (1.0, -1.0):
            b = len(addp)
            for k in range(SEG + 1):
                s = k / float(SEG)
                yc = Y + arch * math.sin(math.pi * s)
                addp.append((sgn * (x_in + (x_out - x_in) * s), yc + hh, Z_OFF))   # top
                addp.append((sgn * (x_in + (x_out - x_in) * s), yc - hh, Z_OFF))   # bottom
            for k in range(SEG):
                q = b + 2 * k      # top_k, bottom_k, top_k+1, bottom_k+1
                tri = [(q, q + 3, q + 2), (q, q + 1, q + 3)]
                # mirroring x flips the winding, so the -x arc has to swap its last two corners
                newtris.extend([(u, w, v) for u, v, w in tri] if sgn < 0 else tri)

    _, n2, ntris = _append_face_geometry(env, addp, newtris)
    print("BROW> appended %d arcs, +%d verts, +%d tris (total %d verts / %d tris)"
          % (2 * len(specs), len(addp), len(newtris), n2, ntris))


def add_lash_wings(env, specs):
    """Append one tapered eyeliner wing per SPEC to cf_O_face (short thick stroke, outer eye corner).

    The wings are the same trick as the brows: geometry in front of the skin whose UV sits on the
    atlas' black liner texel, skinned to the nearest face vertex, so they render black with the
    stock face material. Each SPEC is (SIDE, X_IN, X_OUT, Y_IN, Y_OUT, Z_OFF, THICK): a quad strip
    sampled with SEG segments from (X_IN, Y_IN) to (X_OUT, Y_OUT) in the x/y plane (SIDE 'R' takes
    +x, 'L' takes -x), THICK across at the inner end tapering to 35% at the outer tip, at constant
    z Z_OFF. The half-thickness is measured perpendicular to the stroke in the x/y plane.
    """
    import math

    SEG = 4                        # segments per wing
    TIP = 0.35                     # thickness at the outer tip, as a fraction of THICK
    addp, newtris = [], []
    for side, x_in, x_out, y_in, y_out, z_off, thick in specs:
        if side not in ("L", "R"):
            sys.exit("--lash-wing SIDE must be L or R, got %r" % (side,))
        if thick <= 0:
            sys.exit("--lash-wing needs THICK > 0, got %r" % (thick,))
        dx, dy = x_out - x_in, y_out - y_in
        span = math.hypot(dx, dy)
        if span <= 0 or dx <= 0:
            sys.exit("--lash-wing needs X_OUT > X_IN (SIDE only picks the x sign), got %r"
                     % ((side, x_in, x_out),))
        ux, uy = dx / span, dy / span
        px, py = -uy, ux          # in-plane normal of the stroke
        sgn = 1.0 if side == "R" else -1.0
        b = len(addp)
        for k in range(SEG + 1):
            s = k / float(SEG)
            hh = thick * (1.0 - (1.0 - TIP) * s) / 2.0      # full THICK inside, TIP*THICK at the tip
            cx, cy = x_in + dx * s, y_in + dy * s
            addp.append((sgn * (cx + px * hh), cy + py * hh, z_off))   # one edge
            addp.append((sgn * (cx - px * hh), cy - py * hh, z_off))   # the other edge
        for k in range(SEG):
            q = b + 2 * k
            newtris.extend([(q, q + 1, q + 3), (q, q + 3, q + 2)])
        # sgn multiplies x only: the 'L' wing is the 'R' wing mirrored, so the winding (and with it
        # cross(B-A, C-A).z) flips sign on the -x side exactly as a mirrored copy should.

    _, n2, ntris = _append_face_geometry(env, addp, newtris)
    print("LASH> appended %d wings, +%d verts, +%d tris (total %d verts / %d tris)"
          % (len(specs), len(addp), len(newtris), n2, ntris))


# ------------------------------------------------------------------- --src-face
# The pack's `cf_O_face` is the game's generic base head; the Hanabi textures belong to a *different*
# face mesh (real eye holes, its own UV layout, its own lip/tear art). Painting the base head with
# them puts every feature where the base head's UVs happen to sit. `--src-face` swaps the geometry for
# that mesh, so the art lands on the surface it was drawn for.
_R_UP = {
    "Z-up->Y-up": [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]],
    "Z-up->Y-up depth-mirrored": [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]],
    "Y-up as-exported": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
}


# The source mesh carries eleven material groups, and each was painted for its own atlas (the source
# model's material->image table: 脸/牙齿/舌头/口腔/眉毛/眼白/眼睛1/眼睛2 -> 脸.png, 眼睛 -> 眼睛.png,
# 表情 -> 表情.png, 皮肤 -> 衣服.png). Rendering all of it with the face material samples the wrong
# art, so every group gets the bundle material that already carries its atlas. The pack ships four of
# these parts as separate meshes with the *same* UV box and tri count, which is where the mapping
# comes from: 表情=cf_O_eyelash_up, 牙齿=cf_O_tooth, 舌头=o_tango, 眉毛=cf_O_mayuge.
#
# The *makeup* materials (lif_main_eyelash_up / lif_main_eyebrow / lif_main_eyelid) are deliberately
# not used even though they carry the right textures: their colour comes from material properties that
# the game writes per character at runtime (all white in this pack) and they ignore the depth buffer,
# so on a static renderer they paint their whole mask white over the face. The flat `lif_main_acs`
# variants sample the same texture with the texture's own colours and keep depth testing, which is
# what the eye slot proves (cf_m_hitomi_acs renders cf_eye_01 correctly inside the socket).
#   group  -> (atlas it was authored for, candidate material names in preference order, first one is
#             the exact carrier; the rest are fallbacks)
_SRC_FACE_GROUPS = {
    "脸": ("脸.png", ("cm_m_face_hanabi",)),
    "表情": ("表情.png", ("cf_m_lash_acs", "cm_m_eyelash_up_hanabi")),
    "牙齿": ("脸.png", ("cm_m_tooth_hanabi", "cm_m_face_hanabi")),
    "舌头": ("脸.png", ("cm_m_tango_hanabi", "cm_m_face_hanabi")),
    "口腔": ("脸.png", ("cm_m_tooth_hanabi", "cm_m_face_hanabi")),
    "眉毛": ("脸.png", ("cf_m_mayuge_acs", "cf_m_mayuge_hanabi", "cm_m_face_hanabi")),
    "眼白": ("脸.png", ("cm_m_face_hanabi",)),
    "眼睛": ("眼睛.png", ("cf_m_hitomi_acs", "cm_m_hitomi_L_hanabi")),
    "眼睛1": ("脸.png", ("cm_m_face_hanabi",)),
    "眼睛2": ("脸.png", ("cm_m_face_hanabi",)),
    "皮肤": ("衣服.png", ("cm_m_face_hanabi",)),
}
_SRC_FACE_APPROX = {
    "口腔": "the pack ships no mouth-cavity material; the tooth material shares its atlas",
    "眼睛": "no material carries 眼睛.png 1:1 (cf_eye_01 holds that art in its right half only)",
    "皮肤": "the bundle ships no 衣服.png (body) atlas",
}
_SRC_FACE_MAT = "cm_m_face_hanabi"
_MAIN_TEX_SLOTS = ("_Main_texture", "_MainTex", "_Create_jm_main_skin_head", "_Eyelid_texture",
                   "_eyebrow_texture", "_Eyelash_up_texture", "_Eye_mask")


def _fmt_aabb(P):
    lo, hi = P.min(0), P.max(0)
    return ("min (%.4f %.4f %.4f) max (%.4f %.4f %.4f) ext (%.1f %.1f %.1f) mm"
            % (lo[0], lo[1], lo[2], hi[0], hi[1], hi[2],
               1000 * (hi[0] - lo[0]), 1000 * (hi[1] - lo[1]), 1000 * (hi[2] - lo[2])))


def _load_src_face(path):
    """Read the npz written by tools/head_src_export.py: positions (metres), UV0, triangles, groups."""
    import numpy as _np
    z = _np.load(path, allow_pickle=True)
    missing = [k for k in ("V", "UV", "T") if k not in z.files]
    if missing:
        sys.exit("--src-face: %s carries no %s (keys: %s)"
                 % (path, ", ".join(missing), ", ".join(sorted(z.files))))
    V = _np.asarray(z["V"], _np.float64)
    UV = _np.asarray(z["UV"], _np.float64)
    tris = _np.asarray(z["T"], _np.int64)
    if tris.ndim == 1:
        tris = tris.reshape(-1, 3)
    if V.ndim != 2 or V.shape[1] != 3 or UV.shape != (len(V), 2) or tris.ndim != 2 or tris.shape[1] != 3:
        sys.exit("--src-face: unexpected array shapes V=%s UV=%s T=%s" % (V.shape, UV.shape, tris.shape))
    if tris.min() < 0 or tris.max() >= len(V):
        sys.exit("--src-face: %s has triangle indices outside 0..%d" % (path, len(V) - 1))
    # Per-triangle material group: the mesh is one object in the source but eleven materials, and the
    # pack has to split it back into one submesh per group to give each its own atlas.
    names = [str(m).strip() for m in z["mats"]] if "mats" in z.files else []
    tri_mat = _np.asarray(z["TM"], _np.int64).reshape(-1) if "TM" in z.files else _np.zeros(len(tris), _np.int64)
    if len(tri_mat) != len(tris):
        sys.exit("--src-face: TM has %d entries for %d triangles" % (len(tri_mat), len(tris)))
    if len(names) == 0 or tri_mat.max() >= len(names):
        sys.exit("--src-face: TM refers to material %d but mats has %d names" % (tri_mat.max(), len(names)))
    return V, UV, tris, tri_mat, names


def _welded_normals(P, tris):
    """Area-weighted vertex normals, welded by position (UV seams keep one smooth normal)."""
    import numpy as _np
    weld, remap = {}, _np.empty(len(P), _np.int64)
    for i, p in enumerate(P):
        remap[i] = weld.setdefault((round(float(p[0]), 6), round(float(p[1]), 6),
                                    round(float(p[2]), 6)), len(weld))
    acc = _np.zeros((len(weld), 3))
    A, B, C = P[tris[:, 0]], P[tris[:, 1]], P[tris[:, 2]]
    fn = _np.cross(B - A, C - A)
    for k in range(3):
        _np.add.at(acc, remap[tris[:, k]], fn)
    L = _np.linalg.norm(acc, axis=1, keepdims=True)
    return (acc / _np.maximum(L, 1e-20))[remap], len(weld)


def _vertex_channels(ch):
    """Locate position / normal / UV0 / blend-weight / blend-index in a vertex channel table.

    UnityPy's typetree exposes no channel semantics, only stream/offset/format/dimension, so the
    roles are read off the layout: channel 0 is the position (Unity writes it first), the second
    3-float channel is the normal, the first 2-float channel is UV0, and the skin pair is the
    4-component integer channel (blend index) plus the 4-float channel sharing its stream (blend
    weight). Returns (pos, nrm, uv0, weights, indices); a missing role is None.
    """
    pos = ch[0]
    nrm = next((c for c in ch[1:] if c["dimension"] == 3 and c["format"] == 0), None)
    uv0 = next((c for c in ch if c["dimension"] == 2 and c["format"] == 0), None)
    bidx = next((c for c in ch if c["dimension"] == 4 and c["format"] in (10, 11)), None)
    wts = None
    if bidx is not None:
        wts = next((c for c in ch if c["dimension"] == 4 and c["format"] == 0
                    and c["stream"] == bidx["stream"]), None)
    return pos, nrm, uv0, wts, bidx


def src_face_transform(V, base):
    """Fit s * R * v + t carrying the source head onto the pack's base head.

    The source export is Blender world space (Z-up, metres), the pack is HC head-local (Y-up). The
    candidate axis orders are scored by the median nearest-neighbour distance to the base head's own
    vertices, so a wrong axis order or a mirrored depth axis shows up instead of being assumed; the
    scale and offset are then refined on the nearest-neighbour pairs (the source is the same skull,
    reshaped, so most of the surface pairs up within a millimetre).
    """
    import numpy as _np
    try:
        from scipy.spatial import cKDTree as _Tree
    except ImportError:                                  # scipy is optional: brute force is enough here
        class _Tree(object):
            def __init__(self, data):
                self.d = _np.asarray(data, _np.float64)

            def query(self, x, k=1):
                x = _np.atleast_2d(x)
                d = _np.empty(len(x))
                j = _np.empty(len(x), int)
                for i in range(0, len(x), 256):
                    blk = x[i:i + 256]
                    dd = ((blk[:, None, :] - self.d[None, :, :]) ** 2).sum(-1)
                    j[i:i + 256] = dd.argmin(1)
                    d[i:i + 256] = _np.sqrt(dd[_np.arange(len(blk)), j[i:i + 256]])
                return d, j

            def query_ball_point(self, x, r):
                dd = ((self.d - _np.asarray(x, _np.float64)) ** 2).sum(-1)
                return _np.nonzero(dd <= r * r)[0].tolist()

    tree = _Tree(base)
    sub = V[::int(_np.ceil(len(V) / 2000.0))] if len(V) > 2000 else V
    lo_b, hi_b = base.min(0), base.max(0)
    c_b = (lo_b + hi_b) / 2.0
    best = None
    for name, Rm in _R_UP.items():
        Rm = _np.asarray(Rm, _np.float64)
        W = V @ Rm.T
        lo_s, hi_s = W.min(0), W.max(0)
        s = float(_np.median((hi_b - lo_b) / _np.maximum(hi_s - lo_s, 1e-9)))
        # x and z by AABB centre, y by crown: the two meshes share the top of the skull exactly, while
        # the source carries a little extra geometry under the chin that must not drag the head up
        t = _np.array([c_b[0] - s * (lo_s[0] + hi_s[0]) / 2.0,
                       hi_b[1] - s * hi_s[1],
                       c_b[2] - s * (lo_s[2] + hi_s[2]) / 2.0])
        d, _ = tree.query(s * (sub @ Rm.T) + t, k=1)
        print("SRCFACE> candidate %-26s s=%.5f -> nn p50 %.4f m, p95 %.4f m"
              % (name, s, _np.percentile(d, 50), _np.percentile(d, 95)))
        if best is None or float(_np.percentile(d, 50)) < best[0]:
            best = (float(_np.percentile(d, 50)), name, Rm, s, t)
    _, name, R, s, t = best
    # The source is the base head reshaped in place, so the skull vertices it kept are *identical*
    # in both meshes: the true registration is the one that reproduces those exactly. Refining on a
    # shrinking tolerance walks down onto them instead of averaging the reshaped face into the fit.
    for it, tol in enumerate((2e-3, 1e-3, 5e-4, 2e-4, 1e-4, 1e-4, 1e-4, 1e-4)):
        d, j = tree.query(s * (V @ R.T) + t, k=1)
        keep = d <= tol
        note = ""
        if keep.sum() < 200:            # nothing pairs up tightly: not the same head, fit the bulk
            keep = d <= _np.percentile(d, 70)
            note = " (no tight pairs, trimmed 70%)"
        A = V[keep] @ R.T
        B = base[j[keep]]
        am, bm = A.mean(0), B.mean(0)
        s2 = float(((A - am) * (B - bm)).sum() / max(((A - am) ** 2).sum(), 1e-20))
        t2 = bm - s2 * am
        if not 0.5 * s < s2 < 2.0 * s:
            print("SRCFACE> refine stopped: scale jumped %.5f -> %.5f" % (s, s2))
            break
        step = abs(s2 - s) + float(_np.abs(t2 - t).max())
        s, t = s2, t2
        print("SRCFACE> refine %d: %d/%d pairs at %.1e m, s=%.6f, t=(%.6f, %.6f, %.6f)%s"
              % (it, int(keep.sum()), len(d), tol, s, t[0], t[1], t[2], note))
        if step < 1e-9:
            break
    return name, s, R, t


def _bundle_materials(env):
    """name -> (path_id, typetree) for every Material in the bundle, plus a texture-name lookup."""
    mats, tex = {}, {}
    for o in env.objects:
        if o.type.name == "Texture2D":
            tex[o.path_id] = o.read_typetree().get("m_Name")
        elif o.type.name == "Material":
            t = o.read_typetree()
            mats[t.get("m_Name")] = (o.path_id, t)
    return mats, tex


def clone_material(env, spec, neutralise):
    """Duplicate the Material SRC under a new name; with neutralise, force every colour to white.

    spec is SRC=NEW.  Either way the copy keeps the source's shader, texture bindings and float
    properties (_LineWidthS, _AlphaClip, _AlphaCutoff, _Cull, _Dither ...).
    """
    src_name, _, new_name = spec.partition("=")
    if not new_name:
        sys.exit("--neutral-material %s: expected SRC=NEW" % spec)
    bf = list(env.files.values())[0]
    bf = list(bf.files.values())[0] if hasattr(bf, "files") else bf
    src = None
    for o in env.objects:
        if o.type.name == "Material" and _live_tree(o).get("m_Name") == src_name:
            src = o
            break
    if src is None:
        sys.exit("--neutral-material %s: no Material named %r in the bundle" % (spec, src_name))
    for o in env.objects:
        if o.type.name == "Material" and _live_tree(o).get("m_Name") == new_name:
            sys.exit("--neutral-material %s: a Material named %r already exists" % (spec, new_name))

    tree = copy.deepcopy(src.read_typetree())
    tree["m_Name"] = new_name
    changes = []
    if neutralise:
        for name, value in tree["m_SavedProperties"]["m_Colors"]:
            old = (value["r"], value["g"], value["b"], value["a"])
            if old != (1.0, 1.0, 1.0, 1.0):
                changes.append((name, old))
                value["r"] = value["g"] = value["b"] = value["a"] = 1.0

    used = {o.path_id for o in env.objects}
    new_id = 9021600827970165100
    while new_id in used:
        new_id += 1
    raw = src.get_raw_data()
    reader = UnityPy.streams.EndianBinaryReader(io.BytesIO(raw), endian="<")
    clone = UnityPy.files.ObjectReader(
        assets_file=bf, reader=reader, path_id=new_id, type_id=src.type_id,
        serialized_type=src.serialized_type, class_id=src.class_id, type=src.type,
        byte_start=0, byte_size=len(raw), is_destroyed=None, is_stripped=None, data=raw)
    data = clone.save_typetree(tree)
    # set_raw_data only caches the bytes; point the reader at them so later read_typetree calls see
    # the edited tree instead of the source material's serialized bytes
    clone.reader = UnityPy.streams.EndianBinaryReader(io.BytesIO(data), endian="<")
    clone.byte_start, clone.byte_size = 0, len(data)
    bf.objects[new_id] = clone
    if clone.read_typetree().get("m_Name") != new_name:
        sys.exit("--neutral-material %s: the clone does not read back as %r" % (spec, new_name))

    tex = {name: rec.get("m_Texture") or {}
           for name, rec in tree["m_SavedProperties"]["m_TexEnvs"]}
    tag = "NEUTRALMAT" if neutralise else "CLONEMAT"
    print("%s> %s -> %s (path_id %d, shader %s)"
          % (tag, src_name, new_name, new_id, (tree.get("m_Shader") or {}).get("m_PathID")))
    print("%s>   kept textures: %s"
          % (tag, ", ".join("%s=%s" % (k, tex.get(k, {}).get("m_PathID"))
                            for k in ("_Main_texture", "_Lamp"))))
    if neutralise:
        for name, old in changes:
            print("%s>   %-24s (%.3f,%.3f,%.3f,%.3f) -> (1,1,1,1)" % ((tag, name) + old))
        if not changes:
            print("%s>   every colour property was already (1,1,1,1)" % tag)
    return new_name


def bind_material_texture(env, spec):
    """spec is MAT=PATTERN=TEXTURE; PATTERN is an exact slot name or a *substr* glob."""
    mat_name, _, rest = spec.partition("=")
    pattern, _, tex_name = rest.partition("=")
    if not pattern:
        sys.exit("--material-tex %s: expected MAT=PATTERN=TEXTURE (empty TEXTURE unbinds)" % spec)
    tex_pid = 0
    if tex_name:
        for o in env.objects:
            if o.type.name == "Texture2D" and _live_tree(o).get("m_Name") == tex_name:
                tex_pid = o.path_id
                break
        if tex_pid == 0:
            sys.exit("--material-tex %s: no Texture2D named %r" % (spec, tex_name))
    hits = 0
    for o in env.objects:
        if o.type.name != "Material" or _live_tree(o).get("m_Name") != mat_name:
            continue
        tree = _live_tree(o)
        for slot, rec in tree["m_SavedProperties"]["m_TexEnvs"]:
            if not fnmatch.fnmatch(slot, pattern):
                continue
            old = (rec.get("m_Texture") or {}).get("m_PathID")
            rec["m_Texture"] = {"m_FileID": 0, "m_PathID": tex_pid}
            o.save_typetree(tree)
            hits += 1
            print("MATTEX> %s: %s %s -> %s" % (mat_name, slot, old, tex_name or "unbound"))
    if not hits:
        print("MATTEX> %s: no slot matched %r, nothing to bind" % (mat_name, pattern))


def set_material_color(env, spec, strict=False):
    """spec is MAT=PATTERN=R,G,B[,A]; PATTERN is an exact property name or a *substr* glob.

    strict=True compares the property name byte-for-byte (fnmatch folds case on Windows, so
    '_Piple_color_02' would otherwise also hit its '_piple_color_02' twin).
    """
    mat_name, _, rest = spec.partition("=")
    pattern, _, value = rest.partition("=")
    parts = [float(x) for x in value.split(",")]
    if not pattern or len(parts) not in (3, 4):
        sys.exit("--material-color %s: expected MAT=PATTERN=R,G,B[,A]" % spec)
    rgba = parts + [1.0] * (4 - len(parts))
    hits = 0
    for o in env.objects:
        if o.type.name != "Material" or _live_tree(o).get("m_Name") != mat_name:
            continue
        tree = _live_tree(o)
        for name, rec in tree["m_SavedProperties"]["m_Colors"]:
            if (name != pattern) if strict else (not fnmatch.fnmatch(name, pattern)):
                continue
            old = (rec["r"], rec["g"], rec["b"], rec["a"])
            rec["r"], rec["g"], rec["b"], rec["a"] = rgba
            o.save_typetree(tree)
            hits += 1
            print("MATCOL> %s: %s (%.3f,%.3f,%.3f,%.3f) -> (%.3f,%.3f,%.3f,%.3f)"
                  % ((mat_name, name) + old + tuple(rgba)))
    if not hits:
        sys.exit("--material-color %s: no colour property of %r matched %r"
                 % (spec, mat_name, pattern))


def _material_texture(t, tex):
    """The material's primary albedo texture name, by the pack's slot naming."""
    slots = {sv[0]: (sv[1].get("m_Texture") or {}).get("m_PathID")
             for sv in t.get("m_SavedProperties", {}).get("m_TexEnvs", [])}
    for slot in _MAIN_TEX_SLOTS:
        if slots.get(slot):
            return tex.get(slots[slot], "?")
    for slot in sorted(slots):
        if slots[slot]:
            return tex.get(slots[slot], "?")
    return "-"


# The three *_acs materials are recycled accessory materials, so their colour block still holds a
# character's accessory palette. `lif_main_acs` multiplies the albedo by `_Main_color_01..04` - the
# accessory's four colour slots, selected by the `_Main_color_mask` texture - and in this pack slot 01
# is (0.8019, 0.0643, 0.0643), a red. That ratio is exactly what reaches the screen: the pink iris art
# (211, 53, 131) lands as (169, 3, 8) before lighting, the near-white brow art (232, 205, 202) as
# (186, 13, 13). White slots make the multiply a pass-through, so the texture shows as authored.
# The makeup leftovers (eyelash / eyebrow colours, `_line_color`) carry the same defect and are
# whitened too. The entries stock `lif_main_acs` accessories all share - `_ShadowColor`,
# `_EmissionColor`, `_Sub_color_*`, `_Line_color`, `_Animation_vector`, `_DetailUV`,
# `_ShadowSetting`, `_Rim_color`, `_BaseColor`, `_Color` - cannot produce this ratio and stay as they
# are; `_Main_color_mask` is left alone because a white palette makes the mask unable to tint.
_SRC_FACE_NEUTRAL = ("_Main_color_01", "_Main_color_02", "_Main_color_03", "_Main_color_04",
                     "_Main_color", "_Color0",
                     "_Eyelash_color01", "_Eyelash_color02", "_Eyelash_color2", "_Eyelash_color3",
                     "_Eyebrow_color01", "_Eyebrow_color02", "_Eyebrow_color03",
                     "_eyebrow_color01", "_eyebrow_color02", "_eyebrow_color03",
                     "_line_color", "_Line_color1")


def _neutralise_tint(env, mats, names):
    """White out the accessory/makeup colour slots of the materials our submeshes use."""
    by_id = {o.path_id: o for o in env.objects if o.type.name == "Material"}
    for name in sorted(names):
        obj = by_id[mats[name][0]]
        t = _live_tree(obj)
        changed = []
        for key, val in t.get("m_SavedProperties", {}).get("m_Colors", []):
            if key not in _SRC_FACE_NEUTRAL:
                continue
            old = tuple(float(val[c]) for c in ("r", "g", "b", "a"))
            if old == (1.0, 1.0, 1.0, 1.0):
                continue
            for c in ("r", "g", "b", "a"):
                val[c] = 1.0
            changed.append((key, old))
        if changed:
            obj.save_typetree(t)
        for key, old in changed:
            print("MATCOL> %-22s %-20s (%.4f, %.4f, %.4f, %.4f) -> (1, 1, 1, 1)"
                  % ((name, key) + old))
        if not changed:
            print("MATCOL> %-22s (no tinting colour property left)" % name)


def _resolve_group_materials(mats, group_names, overrides=None):
    """group name -> bundle material name, preferring the material that carries the group's atlas."""
    picks, notes = {}, []
    for g in group_names:
        cands = _SRC_FACE_GROUPS[g][1]
        hit = next((c for c in cands if c in mats), None)
        if hit is None:
            picks[g] = _SRC_FACE_MAT if _SRC_FACE_MAT in mats else sorted(mats)[0]
            notes.append("%s: none of %s is in the bundle -> %s" % (g, "/".join(cands), picks[g]))
        else:
            picks[g] = hit
            why = _SRC_FACE_APPROX.get(g)
            if why:
                notes.append("%s: %s -> %s" % (g, why, hit))
            elif hit != cands[0]:
                notes.append("%s: %s missing -> %s" % (g, cands[0], hit))
    for g, m in sorted((overrides or {}).items()):
        if g not in picks:
            sys.exit("--src-face-mat: no source group named %r (have %s)"
                     % (g, "/".join(group_names)))
        if m not in mats:
            sys.exit("--src-face-mat: no material named %r in the bundle" % m)
        notes.append("%s: --src-face-mat override %s -> %s" % (g, picks[g], m))
        picks[g] = m
    return picks, notes


def add_src_face(env, npz_path, mat_overrides=None):
    """Replace cf_O_face's geometry with the source face mesh, keeping the pack's vertex layout.

    Only the vertex buffer, the index buffer, the vertex count, the submeshes, the AABBs and the
    renderer's material array change; every channel of the pack's own layout keeps its
    stream/offset/format/dimension. Per vertex: position from the source (after the inferred
    transform), normal recomputed welded area-weighted, UV0 from the source, the blend weight/index
    pair inherited from the nearest base-head vertex (a skinned vertex with zero weights collapses
    onto the rig origin), and every other channel keeps whatever the base head had - its constant
    there, its UV0 mirror, or zeros. Per triangle: the source material group decides the submesh, and
    each submesh gets the bundle material that carries the atlas that group was painted for; those
    materials are recycled accessory instances, so their leftover palette colours are whitened
    (see _SRC_FACE_NEUTRAL) or the shader tints every group red.
    """
    import struct
    import numpy as _np
    from scipy.spatial import cKDTree
    sys.path.insert(0, os.path.join(_HERE, "ab"))
    from hc_write_mesh import FMT_SIZE, layout

    V, src_uv, tris_src, tri_mat, mat_names = _load_src_face(npz_path)
    obj, t = _face_mesh(env)
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n_old = vd["m_VertexCount"]
    old = bytes(vd["m_DataSize"])
    offs, strides = layout(ch, n_old)
    pos_ch, nrm_ch, uv_ch, w_ch, i_ch = _vertex_channels(ch)
    if pos_ch["format"] != 0 or pos_ch["dimension"] != 3:
        sys.exit("cf_O_face: channel 0 is not the 3-float position stream")
    for need, what in ((nrm_ch, "normal"), (uv_ch, "UV0"), (w_ch, "blend weight"), (i_ch, "blend index")):
        if need is None:
            sys.exit("cf_O_face has no %s channel" % what)

    def csize(c):
        return c["dimension"] * FMT_SIZE[c["format"]]

    def cbytes(c, i):
        o = offs[c["stream"]] + i * strides[c["stream"]] + c["offset"]
        return old[o:o + csize(c)]

    def cfloats(c, i):
        return struct.unpack_from("<%df" % c["dimension"], old,
                                  offs[c["stream"]] + i * strides[c["stream"]] + c["offset"])

    P_old = _np.array([cfloats(pos_ch, i) for i in range(n_old)], _np.float64)
    N_old = _np.array([cfloats(nrm_ch, i) for i in range(n_old)], _np.float64)
    tris_old = t["m_SubMeshes"][0]["indexCount"] // 3
    print("SRCFACE> base head cf_O_face: %d verts / %d tris, aabb %s" % (n_old, tris_old, _fmt_aabb(P_old)))
    print("SRCFACE> source mesh      : %d verts / %d tris, aabb %s"
          % (len(V), len(tris_src), _fmt_aabb(V)))

    name, s, R, tr = src_face_transform(V, P_old)
    P_new = s * (V @ R.T) + tr
    print("SRCFACE> transform %s  s=%.6f  R=%s  t=(%.6f, %.6f, %.6f)"
          % (name, s, R.tolist(), tr[0], tr[1], tr[2]))
    print("SRCFACE> source mapped   : aabb %s" % _fmt_aabb(P_new))
    d, near = cKDTree(P_old).query(P_new, k=1)
    print("SRCFACE> mapped source vs base head: nn p50 %.4f m, p95 %.4f m, %d/%d within 1 mm, "
          "%d/%d within 1e-5 m (identical skull vertices)"
          % (_np.percentile(d, 50), _np.percentile(d, 95), int((d < 1e-3).sum()), len(d),
             int((d < 1e-5).sum()), len(d)))
    if _np.percentile(d, 50) > 0.02:
        print("SRCFACE> WARN: source surface is %.1f mm off the base head at the median; the inferred "
              "transform is weak and the art will not land where it was drawn"
              % (1000 * _np.percentile(d, 50)))

    N_new, n_weld = _welded_normals(P_new, tris_src)
    shared = d < 3e-3
    note = "kept"
    if shared.sum() > 32:
        dot = float(_np.median((N_new[shared] * N_old[near[shared]]).sum(1)))
        if dot < 0:
            N_new = -N_new
            note = "flipped"
        print("SRCFACE> normals: %d welded positions, %d/%d verts on the base head surface, median dot "
              "with its normals %+.2f (%s)" % (n_weld, int(shared.sum()), len(P_new), dot, note))
    else:
        print("SRCFACE> normals: %d welded positions (no overlap with the base head to check the sign)"
              % n_weld)

    # UV0 convention: this bundle stores texture coords verbatim *if* the shared vertices say so;
    # the probe measures it on the coincident vertices instead of trusting either convention.
    uv_old = _np.array([cfloats(uv_ch, i) for i in range(n_old)], _np.float64)
    cands = {"raw": src_uv, "uv*0.5+0.5": src_uv * 0.5 + 0.5, "uv*0.5": src_uv * 0.5}
    exact = d < 1e-5
    conv = "raw"
    if exact.sum() > 32:
        pick = None
        for nm, arr in cands.items():
            e = float(_np.median(_np.abs(arr - uv_old[near])[exact]))
            print("SRCFACE> uv probe %-11s median |duv| over %d coincident verts = %.4f"
                  % (nm, int(exact.sum()), e))
            if pick is None or e < pick[0]:
                pick = (e, nm)
        conv = pick[1]
    else:
        print("SRCFACE> uv probe: no coincident vertices, assuming the raw source UVs are the texcoords")
    UV_new = cands[conv]
    print("SRCFACE> UV0 stored %s (source uv %.4f..%.4f, %.4f..%.4f -> stored %.4f..%.4f, %.4f..%.4f)"
          % (conv, src_uv[:, 0].min(), src_uv[:, 0].max(), src_uv[:, 1].min(), src_uv[:, 1].max(),
             UV_new[:, 0].min(), UV_new[:, 0].max(), UV_new[:, 1].min(), UV_new[:, 1].max()))

    n_new = len(P_new)
    offs2, strides2 = layout(ch, n_new)
    last = max(strides2)
    nb = bytearray(offs2[last] + strides2[last] * n_new)     # zero-filled: unset channels stay 0

    def put(c, i, raw):
        o = offs2[c["stream"]] + i * strides2[c["stream"]] + c["offset"]
        nb[o:o + len(raw)] = raw

    for i in range(n_new):
        put(pos_ch, i, struct.pack("<3f", *P_new[i]))
        put(nrm_ch, i, struct.pack("<3f", *N_new[i]))
        put(uv_ch, i, struct.pack("<2f", *UV_new[i]))
        put(w_ch, i, cbytes(w_ch, near[i]))      # weights sum to 1 and stay in the bone range
        put(i_ch, i, cbytes(i_ch, near[i]))      # because they are the base head's own values

    uv0_bytes = [cbytes(uv_ch, i) for i in range(n_old)]
    skip = (pos_ch, nrm_ch, uv_ch, w_ch, i_ch)
    for idx, c in enumerate(ch):
        if c["dimension"] == 0 or any(c is x for x in skip):
            continue
        size = csize(c)
        vals = [cbytes(c, i) for i in range(n_old)]
        if len(set(vals)) == 1:
            what = "the base head's constant %s" % vals[0].hex()
            for i in range(n_new):
                put(c, i, vals[0])
        elif c["dimension"] == uv_ch["dimension"] and c["format"] == uv_ch["format"] and vals == uv0_bytes:
            what = "the source UVs (this channel mirrors UV0 in the base head)"
            for i in range(n_new):
                put(c, i, struct.pack("<2f", *UV_new[i]))
        else:
            what = "zeros"
        print("SRCFACE> channel %d (stream %d, %d x fmt %d): %s"
              % (idx, c["stream"], c["dimension"], c["format"], what))

    flat = [int(v) for v in tris_src.reshape(-1)]
    t["m_IndexBuffer"] = list(struct.pack("<%dI" % len(flat), *flat))
    if t.get("m_IndexFormat", 0) != 1:
        print("SRCFACE> index format %r -> 1 (32-bit)" % t.get("m_IndexFormat"))
    t["m_IndexFormat"] = 1
    lo, hi = P_new.min(0), P_new.max(0)
    aabb = {"m_Center": {"x": float((lo[0] + hi[0]) / 2.0), "y": float((lo[1] + hi[1]) / 2.0),
                         "z": float((lo[2] + hi[2]) / 2.0)},
            "m_Extent": {"x": float((hi[0] - lo[0]) / 2.0), "y": float((hi[1] - lo[1]) / 2.0),
                         "z": float((hi[2] - lo[2]) / 2.0)}}

    # Per-group submeshes: the index buffer keeps the authored triangle order, which already carries
    # the groups back to back, so each group becomes one contiguous index range with its own material.
    group_of_tri = [str(mat_names[m]) if 0 <= m < len(mat_names) else "?" for m in tri_mat]
    runs, i = [], 0
    while i < len(group_of_tri):
        j = i
        while j < len(group_of_tri) and group_of_tri[j] == group_of_tri[i]:
            j += 1
        runs.append([group_of_tri[i], i, j - i])
        i = j
    mats, tex = _bundle_materials(env)
    picks, notes = _resolve_group_materials(mats, sorted({r[0] for r in runs}),
                                            mat_overrides)
    merged = []
    for g, start, count in runs:
        name = picks[g]
        # an explicit --src-face-mat group keeps its own submesh, so an A/B stays comparable
        pinned = (mat_overrides or {}).get(g) is not None or (
            merged and (mat_overrides or {}).get(merged[-1]["groups"][-1]) is not None)
        if (not pinned) and merged and merged[-1]["mat"] == name \
                and merged[-1]["start"] + merged[-1]["count"] == start:
            merged[-1]["count"] += count
            merged[-1]["groups"].append(g)
        else:
            merged.append({"mat": name, "start": start, "count": count, "groups": [g]})

    print("SRCMAT> %-5s %5s  %-12s %-24s %-20s %s"
          % ("group", "tris", "atlas", "material", "texture", "submesh"))
    per_group = {}
    for g, _, count in runs:
        per_group[g] = per_group.get(g, 0) + count
    for k, sm in enumerate(merged):
        for g in sm["groups"]:
            print("SRCMAT> %-5s %5d  %-12s %-24s %-20s %d"
                  % (g, per_group[g], _SRC_FACE_GROUPS.get(g, ("?",))[0], sm["mat"],
                     _material_texture(mats[sm["mat"]][1], tex), k))
    for n in notes:
        print("SRCMAT> fallback: %s" % n)
    _neutralise_tint(env, mats, set(picks.values()) - {_SRC_FACE_MAT})
    tpl = t["m_SubMeshes"][0]
    submeshes = []
    for sm in merged:
        sub = dict(tpl)
        sub["indexCount"] = 3 * sm["count"]
        sub["firstByte"] = 12 * sm["start"]          # 4-byte indices: 12 bytes per triangle
        sub["firstVertex"] = 0
        sub["vertexCount"] = n_new
        if "localAABB" in sub:
            sub["localAABB"] = dict(aabb)
        submeshes.append(sub)
    t["m_SubMeshes"] = submeshes
    t["m_LocalAABB"] = aabb
    vd["m_DataSize"] = bytes(nb)
    vd["m_VertexCount"] = n_new
    obj.save_typetree(t)

    slots = [{"m_FileID": 0, "m_PathID": mats[sm["mat"]][0]} for sm in merged]
    for o in env.objects:
        if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
            continue
        rt = _live_tree(o)
        if (rt.get("m_Mesh") or {}).get("m_PathID") == obj.path_id:
            rt["m_Materials"] = [dict(m) for m in slots]
            o.save_typetree(rt)
    print("SRCMAT> cf_O_face: %d submeshes / %d material slots, index ranges %s"
          % (len(submeshes), len(slots),
             ", ".join("%d+%d" % (3 * sm["start"], 3 * sm["count"]) for sm in merged)))
    print("SRCFACE> cf_O_face: %d verts / %d tris -> %d verts / %d tris, %d B vertex data, aabb %s"
          % (n_old, tris_old, n_new, len(flat) // 3, len(nb), _fmt_aabb(P_new)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--eye-png", default=None, help="source iris art (眼睛.png)")
    ap.add_argument("--iris-half", type=float, default=0.13,
                    help="UV half-extent of the iris disc inside the eye texture (0..0.5)")
    ap.add_argument("--ring", default=None, metavar="INNER,OUTER",
                    help="draw the source eyeliner ring at these UV radii (0..0.5)")
    ap.add_argument("--eye-tex", default="cf_eye_01", help="bundle texture the eye material samples")
    ap.add_argument("--iris-offset", default="0,0", metavar="DX,DY",
                    help="shift the iris disc inside the eye texture (UV units, +y up)")
    ap.add_argument("--eye-size", type=int, default=1024)
    ap.add_argument("--flat-shader", action="append", default=[],
                    help="MATNAME_SUBSTR=SHADER, repoint every material whose name contains the "
                         "substring (repeatable)")
    ap.add_argument("--src-face-mat", action="append", default=[], metavar="GROUP=MATERIAL",
                    help="force one source group onto this bundle material (repeatable)")
    ap.add_argument("--src-face", default=None, metavar="PATH.NPZ",
                    help="replace cf_O_face's geometry with the source face mesh from "
                         "tools/head_src_export.py (positions/UV0/triangles, metres); the transform "
                         "from the source space onto the pack's head is inferred and printed")
    ap.add_argument("--cut-eyes", default=None, metavar="RX,RY,ZMIN",
                    help="delete face triangles inside an ellipse (mm) around each eyeball so the "
                         "eyeballs show through (the pack's face has no eye holes at all)")
    ap.add_argument("--face-tex", default="t_head", help="name fragment of the face atlas texture")
    ap.add_argument("--liner-fit", default="poly", choices=["poly", "ring"],
                    help="poly: stroke the hole rim itself (jagged but hugging the hole); "
                         "ring: smooth ellipse fitted to the rim")
    ap.add_argument("--liner", type=int, default=0, metavar="WIDTH_PX",
                    help="stroke the cut eye rims into the face texture as the eyeliner (px width)")
    ap.add_argument("--fix-normals", action="store_true",
                    help="recompute cf_O_face vertex normals (welded by position); the pack's normals "
                         "make the matcap shader draw dark streaks across the nose bridge")
    ap.add_argument("--drop-inward", action="store_true",
                    help="delete front-face triangles whose normal points back into the head (the dark "
                         "hairline slivers across the nose bridge are back-facing geometry)")
    ap.add_argument("--snap", type=float, default=0.0, metavar="MM",
                    help="snap face vertex positions to a grid of this size (closes hairline cracks)")
    ap.add_argument("--cut-box", default=None, metavar="X0,X1,Y0,Y1,Z0,Z1",
                    help="delete face triangles whose centroid falls inside this box (metres)")
    ap.add_argument("--mesh-labels", default=None, metavar="PATH.NPZ",
                    help="source-face npz that carries the group labels for --mesh-warp")
    ap.add_argument("--mesh-warp", action="append", default=[], metavar="MOVE",
                    help="chin:DZ[:Z_SLIT] | brow:DZ | ap:OUT:IN[:BAND] | taper:SUP:SMID:STIP[:Z0] - mesh-layer moves in the "
                         "source frame (needs --mesh-labels)")
    ap.add_argument("--shift-mesh", action="append", default=[], metavar="SUBS,DZ",
                    help="move every vertex of the mesh whose name contains SUBS by DZ along z "
                         "(metres); buried decal meshes come out in front of the skin (repeatable)")
    ap.add_argument("--brow-arc", action="append", default=[], metavar="Y,Z_OFF,HALF_SPAN,THICK,ARCH",
                    help="append a mirrored pair of thin strips to cf_O_face at these metres so they "
                         "render as black brow arcs on the forehead (every UV sits on the atlas' black "
                         "liner texel); ARCH may be negative (repeatable)")
    ap.add_argument("--lash-wing", action="append", default=[],
                    metavar="SIDE,X_IN,X_OUT,Y_IN,Y_OUT,Z_OFF,THICK",
                    help="append one tapered black eyeliner wing (quad strip, 4 segments) to "
                         "cf_O_face, slanting from (X_IN, Y_IN) to (X_OUT, Y_OUT) in x/y at "
                         "constant z Z_OFF; SIDE is L or R (+x / -x), THICK tapers to 35%% at the "
                         "tip (repeatable, one wing per flag)")
    ap.add_argument("--disable-renderer", action="append", default=[],
                    help="set m_Enabled=false on the renderer of the GameObject with this name and "
                         "change nothing else (repeatable)")
    ap.add_argument("--null-mesh", action="append", default=[],
                    help="cut the mesh off the renderer on the GameObject with this name and disable "
                         "it, so no runtime material assignment can draw it (repeatable)")
    ap.add_argument("--neutral-material", action="append", default=[], metavar="SRC=NEW",
                    help="duplicate this Material under a new name with every colour property "
                         "forced to (1,1,1,1) (repeatable)")
    ap.add_argument("--clone-material", action="append", default=[], metavar="SRC=NEW",
                    help="duplicate this Material under a new name, properties untouched "
                         "(repeatable)")
    ap.add_argument("--material-tex", action="append", default=[], metavar="MAT=SLOT=TEX",
                    help="bind this material's slot (exact name or *glob*) to a bundle texture; "
                         "an empty TEX unbinds the slot (repeatable)")
    ap.add_argument("--material-color", action="append", default=[], metavar="MAT=PROP=R,G,B[,A]",
                    help="set one colour property of a material (exact name or *glob*)")
    ap.add_argument("--hide-renderer", action="append", default=[],
                    help="disable the renderer component on the GameObject with this name as well as "
                         "the GameObject itself (repeatable)")
    ap.add_argument("--hide", action="append", default=[],
                    help="deactivate the GameObject with this name (repeatable)")
    ap.add_argument("--recolor-tex", action="append", default=[], metavar="NAME=R,G,B",
                    help="rewrite this texture's RGB to the given colour, keeping its alpha bytes "
                         "(repeatable)")
    ap.add_argument("--material-color-strict", action="append", default=[],
                    metavar="MAT=PROP=R,G,B[,A]",
                    help="like --material-color but the property name must match exactly "
                         "(case-sensitive), so a capitalised property and its lowercase twin are "
                         "independently addressable")
    ap.add_argument("--neutralise-blue", action="append", default=[], metavar="NAME",
                    help="pull B down to R on every texel of this texture where B > R, leaving R, "
                         "G and the alpha bytes alone (repeatable)")
    ap.add_argument("--clear-texture", action="append", default=[],
                    help="texture name to rewrite as a 16x16 fully transparent tile (repeatable)")
    a = ap.parse_args()

    os.makedirs(SCRATCH, exist_ok=True)
    env = UnityPy.load(a.bundle)
    bf = list(env.files.values())[0]
    cab = [k for k in bf.files if k.startswith("CAB-") and not k.endswith(".resS")]
    cab = cab[0][:-len(".unity3d")] if cab else "CAB-head"

    for spec in a.clone_material:
        clone_material(env, spec, neutralise=False)
    for spec in a.neutral_material:
        clone_material(env, spec, neutralise=True)
    for spec in a.material_tex:
        bind_material_texture(env, spec)
    for spec in a.material_color:
        set_material_color(env, spec)
    for spec in a.material_color_strict:
        set_material_color(env, spec, strict=True)

    pngs, solids = [], []
    if a.src_face:
        add_src_face(env, a.src_face, dict(
            spec.split("=", 1) for spec in a.src_face_mat))
    if a.cut_eyes:
        rx, ry, zmin = (float(x) for x in a.cut_eyes.split(","))
        loops = cut_eye_holes(env, rx / 1000.0, ry / 1000.0, zmin)
        if a.liner:
            pngs.append(draw_liner(env, loops, a.liner, a.face_tex, a.liner_fit))
    if a.eye_png:
        tmp = os.path.join(SCRATCH, "eye_composite.png")
        ring = (None, None)
        if a.ring:
            inner, outer = (float(x) for x in a.ring.split(","))
            ring = (inner, outer)
        off = tuple(float(x) for x in a.iris_offset.split(","))
        build_eye_atlas(a.eye_png, a.eye_size, a.iris_half, ring, offset=(off[0], -off[1])).save(tmp)
        pngs.append("%s=%s" % (a.eye_tex, tmp))
    for spec in a.recolor_tex:
        name, _, rgb = spec.partition("=")
        col = tuple(int(x) for x in rgb.split(","))
        if len(col) != 3:
            sys.exit("--recolor-tex %s: expected NAME=R,G,B" % spec)
        obj = next((o for o in env.objects if o.type.name == "Texture2D"
                    and _live_tree(o).get("m_Name") == name), None)
        if obj is None:
            print("RECOLORTEX> %s: not in the bundle, nothing written" % name)
            continue
        img = obj.read().image.convert("RGBA")
        px = list(img.getdata())
        asum = sum(p[3] for p in px)
        img.putdata([(col[0], col[1], col[2], p[3]) for p in px])
        tmp = os.path.join(SCRATCH, "recolor_%s.png" % name)
        img.save(tmp)
        pngs.append("%s=%s" % (name, tmp))
        print("RECOLORTEX> %s: %dx%d RGB -> (%d,%d,%d), alpha bytes kept, alpha sum %d"
              % (name, img.size[0], img.size[1], col[0], col[1], col[2], asum))
    for name in a.neutralise_blue:
        obj = next((o for o in env.objects if o.type.name == "Texture2D"
                    and _live_tree(o).get("m_Name") == name), None)
        if obj is None:
            print("NEUTRALBLUE> %s: not in the bundle, nothing written" % name)
            continue
        img = obj.read().image.convert("RGBA")
        px = list(img.getdata())
        asum = sum(p[3] for p in px)
        fixed, n = [], 0
        for r, g, b, al in px:
            if b > r:
                b = r
                n += 1
            fixed.append((r, g, b, al))
        img.putdata(fixed)
        tmp = os.path.join(SCRATCH, "neutralblue_%s.png" % name)
        img.save(tmp)
        pngs.append("%s=%s" % (name, tmp))
        print("NEUTRALBLUE> %s: %dx%d, %d texels pulled B->R, alpha bytes kept, alpha sum %d"
              % (name, img.size[0], img.size[1], n, asum))
    for name in a.clear_texture:
        solids.append("%s=00000000" % name)
    if pngs or solids:
        hc_package.process_textures(env, cab, solids, pngs=pngs)

    for spec in a.flat_shader:
        sub, _, shader_name = spec.partition("=")
        shader = shader_by_name(env, shader_name)
        if shader is None:
            sys.exit("shader %s not in bundle" % shader_name)
        hit = 0
        for o in env.objects:
            if o.type.name != "Material":
                continue
            t = _live_tree(o)
            if sub not in (t.get("m_Name") or ""):
                continue
            t["m_Shader"] = {"m_FileID": 0, "m_PathID": shader.path_id}
            o.save_typetree(t)
            hit += 1
            print("FLAT> %s -> %s" % (t["m_Name"], shader_name))
        if not hit:
            sys.exit("no material matched %r" % sub)

    if a.drop_inward:
        drop_inward_faces(env)

    if a.snap:
        snap_face_positions(env, a.snap / 1000.0)

    if a.cut_box:
        box = [float(x) for x in a.cut_box.split(",")]
        cut_face_box(env, box)

    if a.fix_normals:
        fix_face_normals(env)

    for spec in a.shift_mesh:
        sub, _, dz = spec.partition(",")
        shift_mesh(env, sub, float(dz))

    for name in a.hide:
        hit = 0
        for o in env.objects:
            if o.type.name != "GameObject":
                continue
            t = o.read_typetree()
            if t.get("m_Name") == name:
                t["m_IsActive"] = False
                o.save_typetree(t)
                hit += 1
        if not hit:
            sys.exit("no GameObject named %r" % name)
        print("HIDE> %s (%d object(s))" % (name, hit))

    for name in a.hide_renderer:
        go_names = {o.path_id: _live_tree(o).get("m_Name") for o in env.objects
                    if o.type.name == "GameObject"}
        hit = 0
        for o in env.objects:
            if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
                continue
            rt = _live_tree(o)
            gid = (rt.get("m_GameObject") or {}).get("m_PathID")
            if go_names.get(gid) != name:
                continue
            rt["m_Enabled"] = False
            o.save_typetree(rt)
            hit += 1
        for o in env.objects:
            if o.type.name != "GameObject":
                continue
            gt = _live_tree(o)
            if gt.get("m_Name") != name:
                continue
            gt["m_IsActive"] = False
            o.save_typetree(gt)
        if not hit:
            sys.exit("no renderer on a GameObject named %r" % name)
        print("HIDERENDER> %s (%d renderer(s) disabled + GameObject inactive)" % (name, hit))

    for name in a.disable_renderer:
        go_names = {o.path_id: _live_tree(o).get("m_Name") for o in env.objects
                    if o.type.name == "GameObject"}
        hit = 0
        for o in env.objects:
            if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
                continue
            rt = _live_tree(o)
            if go_names.get((rt.get("m_GameObject") or {}).get("m_PathID")) != name:
                continue
            rt["m_Enabled"] = False
            o.save_typetree(rt)
            hit += 1
        if hit != 1:
            sys.exit("--disable-renderer %s: %d renderers matched, expected exactly 1" % (name, hit))
        print("DISABLERENDERER> %s: m_Enabled false (GameObject untouched, mesh and materials untouched)"
              % name)

    for name in a.null_mesh:
        go_names = {o.path_id: _live_tree(o).get("m_Name") for o in env.objects
                    if o.type.name == "GameObject"}
        hit = 0
        for o in env.objects:
            if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
                continue
            rt = _live_tree(o)
            if go_names.get((rt.get("m_GameObject") or {}).get("m_PathID")) != name:
                continue
            old = (rt.get("m_Mesh") or {}).get("m_PathID")
            rt["m_Mesh"] = {"m_FileID": 0, "m_PathID": 0}
            if "m_Materials" in rt:
                rt["m_Materials"] = []
            rt["m_Enabled"] = False
            o.save_typetree(rt)
            hit += 1
            print("NULLMESH> %s: m_Mesh %s -> 0, m_Materials [], m_Enabled false" % (name, old))
        if not hit:
            sys.exit("no renderer on a GameObject named %r" % name)

    if a.brow_arc:
        arcs = []
        for spec in a.brow_arc:
            vals = [float(x) for x in spec.split(",")]
            if len(vals) != 5:
                sys.exit("--brow-arc wants Y,Z_OFF,HALF_SPAN,THICK,ARCH, got %r" % spec)
            arcs.append(tuple(vals))
        add_brow_arcs(env, arcs)

    if a.lash_wing:
        wings = []
        for spec in a.lash_wing:
            fields = spec.split(",")
            if len(fields) != 7:
                sys.exit("--lash-wing wants SIDE,X_IN,X_OUT,Y_IN,Y_OUT,Z_OFF,THICK, got %r" % spec)
            wings.append((fields[0].strip().upper(),) + tuple(float(x) for x in fields[1:]))
        add_lash_wings(env, wings)

    warp_audit = None
    if a.mesh_warp:
        if not a.mesh_labels:
            sys.exit("--mesh-warp needs --mesh-labels (the source npz that carries the group labels)")
        warp_audit = warp_face_meshes(env, a.mesh_labels, a.mesh_warp)

    hc_package.save(env, a.out)
    print("WROTE %s (%d B)" % (a.out, os.path.getsize(a.out)))
    if warp_audit is not None:
        verify_warp(a.out, a.mesh_labels, warp_audit)


if __name__ == "__main__":
    main()
