# -*- coding: utf-8 -*-
"""Build the skin weights for the 花火 glove shell and emit the hc_write_mesh fit json.

The glove is a body-following shell (glove_sock.py), so the only sensible weights are
the body's own: nearest body triangle + barycentric interpolation of the body's four
slots.  That is what makes a 2 mm shell stay glued to the hand in every pose without
any hand painting.

The body slot carries 103 bones, the glove template only 52 (both arms + hands).  A bone
the template does not have is remapped to its nearest existing ancestor, because a weight
pointing at a bone the slot lacks makes Unity collapse the vertex to the origin (a spike).

usage:
  python tools/glove_pack.py --garment work/glove/candF.npz --body work/verify/body.npz \
      --skel work/verify/body_skel.json --template work/glove/hanabi_gloves01_base.unity3d \
      --mesh o_gloves_01 --out work/glove/fit_candF.json
"""
import argparse
import json
import os
import struct
import sys
from collections import Counter

import numpy as np
import UnityPy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mw.core import mesh as hm


def template_bones(bundle, mesh_name):
    """Bone name list of the SMR that renders <mesh_name> (names live on the GameObject)."""
    env = UnityPy.load(bundle)
    objs = {o.path_id: o for o in env.objects}
    go_name = {}
    for pid, o in objs.items():
        if o.type.name == "GameObject":
            go_name[pid] = o.read_typetree().get("m_Name")
    for o in objs.values():
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        mo = objs.get((t.get("m_Mesh") or {}).get("m_PathID"))
        if mo is None or mo.read_typetree().get("m_Name") != mesh_name:
            continue
        names = []
        for b in t.get("m_Bones") or []:
            tr = objs.get((b or {}).get("m_PathID"))
            if tr is None:
                names.append(None)
                continue
            tt = tr.read_typetree()
            names.append(go_name.get((tt.get("m_GameObject") or {}).get("m_PathID")))
        return names
    sys.exit("mesh %s not found in %s" % (mesh_name, bundle))


FMT_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4, 12: 4, 13: 4, 14: 4}


def template_uv1(bundle, mesh_name):
    """Median of the template mesh's UV1 (channel 5), or None if it has none.

    The glove template's UV1 is not a second unwrap: the whole mesh sits inside a
    0.022 x 0.003 window (it samples one small swatch of the detail mask).  Copying UV0
    into UV1 - the hc_write_mesh default - would move every vertex to a different pixel
    of whatever the shader samples with UV1.  Keeping the shell on the template's own
    window reproduces the original behaviour.
    """
    env = UnityPy.load(bundle)
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        t = o.read_typetree()
        if t.get("m_Name") != mesh_name:
            continue
        vd = t["m_VertexData"]
        n, data, ch = vd["m_VertexCount"], vd["m_DataSize"], vd["m_Channels"]
        if len(ch) < 6 or ch[5]["dimension"] == 0:
            return None
        nstream = 1 + max(c["stream"] for c in ch)
        strides = {s: sum(c["dimension"] * FMT_SIZE[c["format"]] for c in ch
                          if c["stream"] == s and c["dimension"] > 0) for s in range(nstream)}
        offs, acc = {}, 0
        for s in range(nstream):
            offs[s] = acc
            acc = (acc + strides[s] * n + 15) // 16 * 16
        c = ch[5]
        p = offs[c["stream"]] + c["offset"]
        arr = np.zeros((n, c["dimension"]), dtype=np.float64)
        for i in range(n):
            off = p + i * strides[c["stream"]]
            if c["format"] == 1:
                arr[i] = struct.unpack_from("<%de" % c["dimension"], data, off)
            elif c["format"] == 0:
                arr[i] = struct.unpack_from("<%df" % c["dimension"], data, off)
        med = np.median(arr, axis=0)
        print("PACK> template UV1 window x %.4f..%.4f  y %.4f..%.4f  -> fixed at (%.4f, %.4f)"
              % (arr[:, 0].min(), arr[:, 0].max(), arr[:, 1].min(), arr[:, 1].max(), med[0], med[1]))
        return med
    return None


def parent_map(skel_json):
    d = json.load(open(skel_json, encoding="utf-8"))
    t = d["transforms"]
    out = {}
    for k, v in t.items():
        nm = v["name"]
        if not nm:
            continue
        fa = t.get(str(v["father"]))
        out.setdefault(nm, fa["name"] if fa and fa["name"] else None)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--garment", required=True)
    ap.add_argument("--body", required=True)
    ap.add_argument("--skel", required=True)
    ap.add_argument("--template", required=True)
    ap.add_argument("--mesh", default="o_gloves_01")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    g = np.load(a.garment, allow_pickle=True)
    P = g["positions"].astype(np.float64)
    T = g["triangles"].reshape(-1, 3).astype(np.int64)
    UV = g["uv0"].astype(np.float64)
    tri_mat = g["tri_mat"].astype(np.int64) if "tri_mat" in g.files else np.zeros(len(T), dtype=np.int64)
    mats = [str(x) for x in g["mats"]] if "mats" in g.files else ["m_cf_gloves_long_01"]

    b = np.load(a.body, allow_pickle=True)
    BV = b["positions"].astype(np.float64)
    BT = b["triangles"].reshape(-1, 3).astype(np.int64)
    BW = b["weights"].astype(np.float64)
    BI = b["bone_indices"].astype(np.int64)

    sk = json.load(open(a.skel, encoding="utf-8"))
    body_bones = list(sk["bones"])
    tgt = [x for x in template_bones(a.template, a.mesh) if x]
    tgt_set = set(tgt)
    print("PACK> garment %d v / %d t   body %d v / %d t   template %d bones"
          % (len(P), len(T), len(BV), len(BT), len(tgt)))

    # --- nearest body triangle + barycentric weights ------------------------
    sq = hm.SurfaceQuery(BV, BT)
    d, cp, ti, bary = sq.closest(P)
    print("PACK> nearest body surface: median %.2f mm, max %.2f mm"
          % (np.median(d) * 1000, d.max() * 1000))

    # bone -> parent, for the ancestor fallback
    par = parent_map(a.skel)
    fix = {}
    for nm in body_bones:
        cur = nm
        seen = set()
        while cur and cur not in tgt_set and cur not in seen:
            seen.add(cur)
            cur = par.get(cur)
        fix[nm] = cur  # None = no ancestor in the slot

    dropped = [nm for nm, v in fix.items() if v is None]
    changed = {k: v for k, v in fix.items() if v != k}
    print("PACK> bone remap: %d bones -> ancestor (e.g. %s)"
          % (len(changed), list(changed.items())[:5]))
    if dropped:
        print("PACK> no template ancestor for: %s" % dropped[:8])

    weights4 = []
    zero = 0
    used = Counter()
    for i in range(len(P)):
        acc = {}
        for k in range(3):
            vid = BT[ti[i], k]
            w = bary[i, k]
            if w < 1e-6:
                continue
            for s in range(4):
                ww = BW[vid, s] * w
                if ww < 1e-6:
                    continue
                nm = fix.get(body_bones[BI[vid, s]])
                if nm is None:
                    continue
                acc[nm] = acc.get(nm, 0.0) + ww
        items = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
        tot = sum(v for _, v in items)
        if tot <= 1e-9:
            zero += 1
            items, tot = [("cf_s_hand_R" if P[i, 0] > 0 else "cf_s_hand_L", 1.0)], 1.0
        for nm, v in items:
            used[nm] += 1
        weights4.append([[v / tot, nm] for nm, v in items])
    print("PACK> %d verts fell back to a single hand bone" % zero)
    print("PACK> bones used %d: %s" % (len(used), used.most_common(8)))

    uv1_fixed = template_uv1(a.template, a.mesh)
    out = {
        "name": os.path.basename(a.out).rsplit(".", 1)[0],
        "source": os.path.abspath(a.garment),
        "bones": tgt,
        "positions": P.tolist(),
        "uv0": UV.tolist(),
        "uv1": ([uv1_fixed.tolist()] * len(P)) if uv1_fixed is not None else None,
        "triangles": T.reshape(-1).tolist(),
        "tri_mat": tri_mat.tolist(),
        "mats": mats,
        "weights4": weights4,
    }
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False)
    print("PACK> wrote %s (%.2f MB)" % (a.out, os.path.getsize(a.out) / 1e6))


if __name__ == "__main__":
    main()
