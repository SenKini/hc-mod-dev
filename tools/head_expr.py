# -*- coding: utf-8 -*-
"""Fill the head package's fifty-three face blendshape channels from the source model's shape keys.

The source model is a painted face - eyes, brows and mouth are drawn into one atlas - so the bundle
carries HC's channel names (face.eye_f00_def_cl, face.kuti_f00_def_op, ...) with no deltas at all:
every shape has vertexCount 0 and the game's expression weights move nothing. The .blend it came
from does have a full toon expression set (75 keys: ウインク, じと目, あいうえお, 怒り, 困る, ...),
exported by tools\\head_src_export.py as `V`/`shapes`/`D`; those keys were drawn for this face, so
each HC channel is a weighted sum of them (see CHANNELS).

A delta is written at the source vertex index, so the bundle has to still carry the exported
ordering: `index_gate` refuses any mesh whose vertex count differs from len(V) or whose positions
do not match the fitted source at the same index. Welding UV seams, merging meshes or reordering
triangles breaks that identity, so run this step on the bundle produced by `head_fix --src-face`
and before any merge or reorder.

Usage
-----
  blender --background <head.blend> --python tools\\head_src_export_v2.py -- out\\scratch\\src_head.npz
  python tools\\head_expr.py --bundle out\\scratch\\h67.unity3d --out out\\scratch\\h68.unity3d
  python tools\\head_expr.py --bundle ... --out ... --list      # print the channel table only
"""
import argparse
import os
import sys

import numpy as np
import UnityPy

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "ab"))
import head_fix  # noqa: E402

SCRATCH = os.path.join(_HERE, "..", "out", "scratch")
SRC_NPZ = os.path.join(SCRATCH, "src_head.npz")     # written by tools\\head_src_export.py

# A mesh that still carries the exported order fits the source to the micrometre, while a welded or
# reordered one is off by millimetres, so the threshold only has to sit between the two.
INDEX_RESIDUAL_MM = 0.05

# HC channel -> [(source shape key, weight)]. The keys are the model's own toon expressions; the
# sums follow what the channel means (def_cl = both eyes shut, egao_op = grin with the mouth open,
# and so on). Channels the source cannot express stay empty so the face simply holds its rest pose.
CHANNELS = {
    # ---- eyes
    "face.eye_f00_def_cl": [("ウィンク", 1.0), ("ウィンク右", 1.0)],
    "face.eye_f00_def_op": [],
    "face.eye_f00_winkL": [("ウィンク右", 1.0)],
    "face.eye_f00_winkR": [("ウィンク", 1.0)],
    "face.eye_f00_egao_cl": [("ウィンク２", 0.7), ("ｳｨﾝｸ２右", 0.7)],
    "face.eye_f00_egao_op": [("ｷﾘｯ", 0.4)],
    "face.eye_f00_egao_s_op": [("じと目", 0.4)],
    "face.eye_f00_ikari_op": [("じと目", 0.6), ("怒り", 1.0)],
    "face.eye_f00_sabisi_op": [("困る", 1.0), ("困る1", 0.4)],
    "face.eye_f00_doya_op": [("じと目", 0.7)],
    "face.eye_f00_human_op": [("びっくり", 0.5)],
    "face.eye_f00_gimon_op": [("じと目1", 0.5)],
    "face.eye_f00_gag": [("はぅ", 0.25)],
    # ---- mouth (the source's mouth keys are the vowels plus the corner/width sets)
    "face.kuti_f00_def_op": [("あ", 1.0)],
    "face.kuti_f00_def_cl": [],
    "face.kuti_f00_vo_a": [("あ", 1.0)],
    "face.kuti_f00_vo_i": [("い", 1.0)],
    "face.kuti_f00_vo_u": [("う", 1.0)],
    "face.kuti_f00_vo_e": [("え", 1.0)],
    "face.kuti_f00_vo_o": [("お", 1.0)],
    "face.kuti_f00_kisu": [("う", 1.0), ("口横缩げ", 0.8)],
    "face.kuti_f00_egao_cl": [("にやり２", 1.0), ("にこり", 0.6), ("じと目", 0.25)],
    "face.kuti_f00_egao_op": [("にやり２", 1.0), ("あ", 0.7), ("にこり", 0.6), ("じと目", 0.25)],
    "face.kuti_f00_egao_s_cl": [("にやり２", 0.5), ("にこり", 0.6)],
    "face.kuti_f00_egao_s_op": [("にやり２", 0.6), ("あ", 0.3), ("にこり", 0.6)],
    "face.kuti_f00_ikari_cl": [("口角下げ", 1.0), ("怒り", 1.0), ("じと目", 0.4)],
    "face.kuti_f00_ikari_s_cl": [("口角下げ", 0.6), ("怒り", 0.7)],
    "face.kuti_f00_ikari_op": [("口角下げ", 1.0), ("あ", 0.6), ("怒り", 1.0), ("じと目", 0.5)],
    "face.kuti_f00_sabisi_cl": [("口角下げ", 0.7), ("困る", 1.0)],
    "face.kuti_f00_sabisi_op": [("口角下げ", 1.0), ("あ", 0.2), ("困る", 1.0), ("困る1", 0.4)],
    "face.kuti_f00_doya_cl": [("にやり２", 0.8)],
    "face.kuti_f00_doya_op": [("にやり２", 1.0), ("あ", 0.5)],
    "face.kuti_f00_aseri_cl": [("困る1", 1.0)],
    "face.kuti_f00_aseri_op": [("困る1", 1.0), ("あ", 0.2), ("口横缩げ", 0.5)],
    "face.kuti_f00_human_cl": [("□", 0.6)],
    "face.kuti_f00_human_op": [("□", 1.0)],
    "face.kuti_f00_neko_cl": [("∧", 1.0)],
    "face.kuti_f00_neko_op": [("∧", 1.0), ("あ", 0.4)],
    "face.kuti_f00_pero": [("ぺろっ", 1.0)],
    "face.kuti_f00_peroL": [("ぺろっ", 1.0)],
    "face.kuti_f00_peroR": [("ぺろっ", 1.0)],
    "face.kuti_f00_san": [("口横広げ", 1.0)],
    "face.kuti_f00_kuwae": [("口横缩げ", 1.0)],
    "face.kuti_f00_sinken_cl": [("口横缩げ", 0.7), ("真面目", 1.0), ("じと目", 0.3)],
    "face.kuti_f00_sinken_s_cl": [("口横缩げ", 0.4), ("真面目", 0.6)],
    "face.kuti_f00_sinken_op": [("口横缩げ", 1.0), ("あ", 0.5), ("真面目", 1.0), ("じと目", 0.3)],
    "face.kuti_f00_sinken_s_op": [("口横缩げ", 0.7), ("あ", 0.3), ("真面目", 0.6)],
    "face.kuti_f00_keno_cl": [("口横缩げ", 1.0)],
    "face.kuti_f00_keno_op": [("口横缩げ", 1.0), ("あ", 0.6)],
    "face.kuti_f00_doki_cl": [("にやり２", 0.6), ("じと目", 0.3)],
    "face.kuti_f00_doki_s_cl": [("にやり２", 0.4), ("じと目", 0.2)],
    "face.kuti_f00_doki_op": [("にやり２", 0.8), ("あ", 0.4), ("じと目", 0.5)],
    "face.kuti_f00_name": [("ぺろっ1", 1.0)],
    "face.kuti_f00_niko_op": [("にやり２", 1.0), ("あ", 0.4), ("にこり", 0.6)],
}


def _tree(o):
    return head_fix._live_tree(o)


def positions(t):
    import struct
    from hc_write_mesh import layout as _layout
    vd = t["m_VertexData"]
    ch = vd["m_Channels"]
    n = vd["m_VertexCount"]
    offs, strides = _layout(ch, n)
    buf = bytes(vd["m_DataSize"])
    return np.array([struct.unpack_from("<3f", buf, offs[0] + i * strides[0]) for i in range(n)],
                    dtype=np.float64)


def index_gate_map(V, base, mapping, npz_path):
    """Same gate as index_gate, applied through a source->package vertex map.

    The map must be a bijection onto a subset of the source (one source vertex per package vertex,
    each used once), and the mapped positions must still fit the source to the micrometre - i.e. the
    map has to be provably right, not merely plausible.
    """
    m = np.asarray(mapping, dtype=np.int64)
    if len(m) != len(base):
        sys.exit("EXPR> REFUSED: index map has %d entries for a %d-vertex mesh." % (len(m), len(base)))
    if (m >= len(V)).any() or (m < -1).any():
        sys.exit("EXPR> REFUSED: index map points outside the source (%d..%d)." % (int(m.min()),
                                                                                  int(m.max())))
    mapped = m >= 0
    used = m[mapped]
    if len(np.unique(used)) != len(used):
        sys.exit("EXPR> REFUSED: the index map reuses source vertices (%d entries, %d unique); "
                 "deltas would be written twice." % (len(used), len(np.unique(used))))
    src = V[used]
    pkg = base[mapped]
    _name, s, R, tr = head_fix.src_face_transform(src, pkg)
    print("EXPR> source -> package: s=%.6f R=%s t=(%.6f, %.6f, %.6f)"
          % (s, R.tolist(), tr[0], tr[1], tr[2]))
    res = np.linalg.norm(pkg - (s * (src @ R.T) + tr), axis=1) * 1e3
    p50, p95 = float(np.median(res)), float(np.percentile(res, 95))
    print("EXPR> index gate (mapped): %d/%d verts mapped, residual p50 %.6f mm p95 %.6f mm max %.6f mm"
          % (len(used), len(base), p50, p95, float(res.max())))
    if p50 > INDEX_RESIDUAL_MM or p95 > 5 * INDEX_RESIDUAL_MM:
        sys.exit("EXPR> REFUSED: the mapped positions sit %.3f mm (p50) / %.3f mm (p95) from the "
                 "fitted source.\n         The map does not describe this mesh, so the deltas would "
                 "land on the wrong art." % (p50, p95))
    print("EXPR> unmapped package vertices: %d (these keep a zero delta: cap / zipper / neck ring)"
          % int((~mapped).sum()))
    return s, R, tr, m


def require_src(npz_path):
    """The source dump is an input; never invent it."""
    if not os.path.isfile(npz_path):
        sys.exit("source npz not found: %s\n"
                 "Export it from the source .blend first (V/UV/T/mats/shapes/D):\n"
                 "  blender --background <source.blend> --python tools\\head_src_export.py -- %s\n"
                 "or pass --src <npz> pointing at an equivalent dump."
                 % (npz_path, SRC_NPZ))
    z = np.load(npz_path, allow_pickle=True)
    missing = [k for k in ("V", "shapes", "D") if k not in z.files]
    if missing:
        sys.exit("%s lacks %s; it is not a head_src_export dump" % (npz_path, ", ".join(missing)))
    return z


def index_gate(V, base, npz_path):
    """Fit the source onto the package mesh, then require index identity between the two."""
    _name, s, R, tr = head_fix.src_face_transform(V, base)
    print("EXPR> source -> package: s=%.6f R=%s t=(%.6f, %.6f, %.6f)"
          % (s, R.tolist(), tr[0], tr[1], tr[2]))
    if len(base) != len(V):
        sys.exit("EXPR> REFUSED: the package mesh has %d vertices, the source dump %d (%s).\n"
                 "         Deltas are stored by source vertex index, so this step has to run on the"
                 " bundle straight after\n"
                 "         `head_fix --src-face`, before welding UV seams, merging meshes or"
                 " reordering triangles\n"
                 "         (all of which change the vertex count)."
                 % (len(base), len(V), os.path.basename(npz_path)))
    res = np.linalg.norm(base - (s * (V @ R.T) + tr), axis=1) * 1e3
    p50 = float(np.median(res))
    print("EXPR> index gate: %d verts, residual p50 %.4f mm  p95 %.3f mm  max %.3f mm"
          % (len(base), p50, float(np.percentile(res, 95)), float(res.max())))
    if p50 > INDEX_RESIDUAL_MM:
        sys.exit("EXPR> REFUSED: vertex %d is %.1f mm away from the fitted source position"
                 " (median %.2f mm, max %.1f mm).\n"
                 "         The mesh has the source vertex count but not the source order, so source"
                 " index i is not\n"
                 "         package index i and the deltas would land on the wrong art. Run this step"
                 " before any\n"
                 "         weld / merge / reorder of cf_O_face."
                 % (int(np.argmax(res)), res.max(), p50, res.max()))
    return s, R, tr


def build_table(npz_path, mesh_t, verbose=True):
    """Per HC channel: (vertex indices, deltas) in the package's own space."""
    z = require_src(npz_path)
    V = z["V"].astype(np.float64)
    D = z["D"].astype(np.float64)
    names = [str(s) for s in z["shapes"]]
    key = {n: i for i, n in enumerate(names)}
    s, R, tr = index_gate(V, positions(mesh_t), npz_path)
    moved = (np.linalg.norm(D, axis=2).max(1) > 1e-6).sum()
    print("EXPR> %s: %d keys, %d of them displacing vertices" % (os.path.basename(npz_path), len(names), moved))
    out = []
    for want in [c["name"] for c in mesh_t["m_Shapes"]["channels"]]:
        summands = CHANNELS.get(want)
        if summands is None:
            print("EXPR> WARN %s: no mapping, left empty" % want)
            summands = []
        delta = np.zeros_like(V)
        for key_name, w in summands:
            i = key.get(key_name)
            if i is None:
                sys.exit("shape key %r is not in %s" % (key_name, npz_path))
            delta += w * D[i]
        delta = s * (delta @ R.T)
        mag = np.linalg.norm(delta, axis=1)
        idx = np.where(mag > 1e-6)[0]
        out.append((want, idx, delta[idx], float(mag.max() * 1000) if len(idx) else 0.0))
        if verbose:
            print("EXPR>   %-28s %4d verts  peak %5.2f mm  <- %s"
                  % (want, len(idx), out[-1][3],
                     ", ".join("%s*%.1f" % (k, w) for k, w in summands) or "-"))
    return out


def build_table_mapped(npz_path, mesh_t, s, R, mapping, verbose=True):
    """Per HC channel (vertex indices, deltas) on the merged package mesh, via the index map."""
    z = require_src(npz_path)
    names = [str(x) for x in z["shapes"]]
    key = {n: i for i, n in enumerate(names)}
    D = z["D"].astype(np.float64)
    mapped = mapping >= 0
    used = mapping[mapped]
    out = []
    for want in [c["name"] for c in mesh_t["m_Shapes"]["channels"]]:
        summands = CHANNELS.get(want)
        if summands is None:
            print("EXPR> WARN %s: no mapping, left empty" % want)
            summands = []
        if not summands:
            out.append((want, np.zeros(0, dtype=int), np.zeros((0, 3)), 0.0))
            continue
        dsrc = np.zeros((len(z["V"]), 3), dtype=np.float64)
        for key_name, w in summands:
            i = key.get(key_name)
            if i is None:
                sys.exit("shape key %r is not in %s" % (key_name, npz_path))
            dsrc += w * D[i]
        delta = np.zeros((len(mapping), 3), dtype=np.float64)
        delta[mapped] = s * (dsrc[used] @ R.T)      # unmapped package vertices keep zero
        mag = np.linalg.norm(delta, axis=1)
        idx = np.where(mag > 1e-6)[0]
        out.append((want, idx, delta[idx], float(mag.max() * 1000) if len(idx) else 0.0))
        if verbose:
            print("EXPR>   %-28s %4d verts  peak %5.2f mm  <- %s"
                  % (want, len(idx), out[-1][3],
                     ", ".join("%s*%.1f" % (k, w) for k, w in summands) or "-"))
    return out


def apply_table(mesh_obj, mesh_t, table):
    verts, shapes, weights = [], [], []
    for name, idx, delta, _peak in table:
        first = len(verts)
        for j, d in zip(idx, delta):
            verts.append({"vertex": {"x": float(d[0]), "y": float(d[1]), "z": float(d[2])},
                          "normal": {"x": 0.0, "y": 0.0, "z": 0.0},
                          "tangent": {"x": 0.0, "y": 0.0, "z": 0.0},
                          "index": int(j)})
        shapes.append({"firstVertex": first, "vertexCount": len(idx),
                       "hasNormals": False, "hasTangents": False})
        weights.append(100.0)
    mesh_t["m_Shapes"] = {"vertices": verts,
                          "shapes": shapes,
                          "channels": [dict(c) for c in mesh_t["m_Shapes"]["channels"]],
                          "fullWeights": weights}
    mesh_obj.save_typetree(mesh_t)
    return len(verts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out")
    ap.add_argument("--mesh", default="cf_O_face")
    ap.add_argument("--src", default=SRC_NPZ)
    ap.add_argument("--map", dest="vmap", help="source->package vertex index map (.npy, -1 = unmapped)")
    ap.add_argument("--list", action="store_true", help="print the table without writing a bundle")
    a = ap.parse_args()

    env = UnityPy.load(a.bundle)
    obj = None
    for o in env.objects:
        if o.type.name == "Mesh" and _tree(o).get("m_Name") == a.mesh:
            obj = o
            break
    if obj is None:
        sys.exit("no Mesh named %s in %s" % (a.mesh, a.bundle))
    t = _tree(obj)
    if not t["m_Shapes"]["channels"]:
        sys.exit("%s carries no channel list to fill" % a.mesh)
    if a.vmap:
        import numpy as _np
        mapping = _np.load(a.vmap)
        # mapped mode: the package mesh is the merged head (source face + cap + zipper + neck ring)
        z = require_src(a.src)
        s, R, tr, m = index_gate_map(z["V"], positions(t), mapping, a.src)
        table = build_table_mapped(a.src, t, s, R, m)
    else:
        table = build_table(a.src, t)   # index_gate inside: refuses a non-source-order mesh
    if a.list:
        return
    if not a.out:
        sys.exit("--out is required unless --list is given")
    total = apply_table(obj, t, table)
    data = env.file.save(packer="lz4")
    with open(a.out, "wb") as f:
        f.write(data)
    print("EXPR> wrote %d shape entries across %d channels" % (total, len(table)))
    print("WROTE %s (%d B)" % (a.out, len(data)))


if __name__ == "__main__":
    main()