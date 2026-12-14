# -*- coding: utf-8 -*-
"""Re-skin a delivered hair bundle so the MagicaCloth bone chains actually move it.

The hair prefab ships five MagicaBoneCloth chains (front) / four (back), but the
mesh written by ``hair_build.py`` pinned every vertex to ``cf_J_hairF_top`` with
weight 1.0, so the simulated bones had nothing to move.  This tool rebuilds the
weight field the way the template bundle does it:

* a vertex belongs to the chain whose (extended) bone polyline passes closest,
* along that chain the weight blends joint to joint, and everything below the
  tip joint rides the tip bone (that is what makes a long tail swing instead of
  fanning apart),
* the first few millimetres of a chain (the scalp end) fade back to ``top``,
* and — this is the only deliberate difference from the template — the share
  that goes to the chain is gated by the distance to the *skull*: this hair was
  fitted 2 mm off the head, so a swinging fringe would push through the
  forehead.  Clearance < ``--clear-lo`` stays rigid, > ``--clear-hi`` is fully
  physical, smooth in between.

Positions, normals, UVs, indices, materials and the baked cloth data are copied
through untouched; at rest the skinning matrix is the identity, so the look of
the model cannot change.

    python tools/hair_physics.py --bundle src/hanabi_hair_f.unity3d \
        --mesh hair_f_o_05_00 --head dist/Sparkle_Head/.../hanabi_head01.unity3d \
        --out out/hanabi_hair_f.unity3d
"""
import argparse
import os
import sys

import numpy as np
import UnityPy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "face"))

from mw.core import mesh as hm                                     # noqa: E402
from face.meshio import FaceMesh, CH_W, CH_WI           # noqa: E402


# ---------------------------------------------------------------- bundle bits
def mat_of(m):
    keys = ["e%d%d" % (r, c) for r in range(4) for c in range(4)]
    return np.array([[m[k] for k in keys[0:4]], [m[k] for k in keys[4:8]],
                     [m[k] for k in keys[8:12]], [m[k] for k in keys[12:16]]], dtype=np.float64)


def bind_rest(fm):
    """Rest position of every SMR bone, in mesh space."""
    return np.array([-mat_of(m)[:3, :3].T @ mat_of(m)[:3, 3] for m in fm.tree["m_BindPose"]])


def quat_to_mat(q):
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def scene(path):
    """name -> (parent name, local pos, world pos, world rotation) for every Transform."""
    env = UnityPy.load(path)
    go = {}
    for o in env.objects:
        if o.type.name == "GameObject":
            go[o.path_id] = o.read_typetree().get("m_Name")
    raw, tr = {}, {}
    for o in env.objects:
        if o.type.name != "Transform":
            continue
        t = o.read_typetree()
        nm = go.get((t.get("m_GameObject") or {}).get("m_PathID"), "?")
        lp = np.array([t["m_LocalPosition"][k] for k in "xyz"], dtype=np.float64)
        lq = np.array([t["m_LocalRotation"][k] for k in "xyzw"], dtype=np.float64)
        raw[o.path_id] = (nm, (t.get("m_Father") or {}).get("m_PathID"), lp, lq)
        tr[nm] = o.path_id

    def walk(pid, depth=0):
        # the mesh lives in the prefab's own space: the prefab root counts as identity
        if pid not in raw or depth > 64 or raw[pid][1] is None or raw[pid][1] not in raw:
            return np.zeros(3), np.array([0.0, 0.0, 0.0, 1.0])
        nm, fa, lp, lq = raw[pid]
        pw, qw = walk(fa, depth + 1)
        qn = _qmul(qw, lq)
        return pw + quat_to_mat(qw) @ lp, qn

    out = {}
    for pid, (nm, fa, lp, lq) in raw.items():
        pw, qw = walk(pid)
        out[nm] = dict(parent=raw[fa][0] if fa in raw else None, local=lp, world=pw)
    return out, tr


def _qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return np.array([aw * bx + ax * bw + ay * bz - az * by,
                     aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw,
                     aw * bw - ax * bx - ay * by - az * bz])


def smr_bones(path, mesh_name):
    env = UnityPy.load(path)
    meshes = {}
    for o in env.objects:
        if o.type.name == "Mesh":
            meshes[o.path_id] = o.read_typetree().get("m_Name")
    go, tr = {}, {}
    for o in env.objects:
        if o.type.name == "GameObject":
            go[o.path_id] = o.read_typetree().get("m_Name")
        elif o.type.name == "Transform":
            t = o.read_typetree()
            tr[o.path_id] = go.get((t.get("m_GameObject") or {}).get("m_PathID"), "?")
    for o in env.objects:
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        if meshes.get((t.get("m_Mesh") or {}).get("m_PathID")) != mesh_name:
            continue
        return [tr.get((b or {}).get("m_PathID"), "<missing>") for b in (t.get("m_Bones") or [])]
    raise SystemExit("no SkinnedMeshRenderer uses mesh %s" % mesh_name)


# ---------------------------------------------------------------- the rule
def chains_of(sc, bone_names):
    """Group SMR bones into chains; the polyline of a chain is the full transform chain."""
    by_name = {}
    for i, n in enumerate(bone_names):
        by_name[n] = i
    top = [i for i, n in enumerate(bone_names) if n.endswith("_top")]
    top = top[0] if top else None
    groups = {}
    for n, i in by_name.items():
        if i == top:
            continue
        p = n.split("_")                     # cf_J_hairF_04_02
        if len(p) < 5:
            continue
        groups.setdefault(p[3], []).append((int(p[4]), i))
    out = []
    for key in sorted(groups):
        ids = sorted(groups[key])
        # socket -> 00 -> 01 .. : walk up from the lowest member, then down again
        leaf = [n for n, i in by_name.items() if i == ids[0][1]][0]
        up = []
        cur = sc[leaf]["parent"]
        while cur and cur in sc:
            up.append(cur)
            if cur.startswith("cf_l_hair") or cur.startswith("cf_J_hair") or cur.endswith("_top"):
                break
            cur = sc[cur]["parent"]
        poly = [sc[n]["world"] for n in reversed(up)]
        for sub, i in ids:
            poly.append(sc[bone_names[i]]["world"])
        out.append(dict(key=key, bones=[i for _, i in ids], poly=np.array(poly)))
    return out, top


def arc_at(poly, point):
    """Arc length along the polyline up to the vertex nearest to `point`."""
    seg = np.linalg.norm(np.diff(poly, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    return float(cum[int(np.argmin(np.linalg.norm(poly - point, axis=1)))])


def project(P, poly, ext):
    """Closest point on a polyline whose last segment is extended by `ext` metres.

    Returns (perp distance, arc length from the chain root)."""
    best_d = np.full(len(P), np.inf)
    best_s = np.zeros(len(P))
    arc = 0.0
    last = len(poly) - 2
    for k in range(len(poly) - 1):
        A = poly[k]
        B = poly[k + 1]
        seg = B - A
        L = np.linalg.norm(seg)
        if L < 1e-9:
            continue
        u = (P - A) @ seg / (L * L)
        lo = 0.0
        hi = 1.0 + (ext / L if k == last else 0.0)
        u = np.clip(u, lo, hi)
        d = np.linalg.norm(P - (A + u[:, None] * seg), axis=1)
        s = arc + u * L
        better = d < best_d
        best_d = np.where(better, d, best_d)
        best_s = np.where(better, s, best_s)
        arc += L
    return best_d, best_s


def smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def skin(sc, bone_names, V, clr, a):
    """Return (nv, nbones) weights."""
    nv = len(V)
    chains, top = chains_of(sc, bone_names)
    nb = len(bone_names)
    W = np.zeros((nv, nb))
    D = np.stack([project(V, c["poly"], 2.0)[0] for c in chains])
    S = np.stack([project(V, c["poly"], 2.0)[1] for c in chains])
    pick = np.argmin(D, axis=0)
    gate = smoothstep((clr - a.clear_lo / 1000.0) / ((a.clear_hi - a.clear_lo) / 1000.0))
    for ci, c in enumerate(chains):
        m = pick == ci
        if not m.any():
            continue
        poly = c["poly"]
        # arc length of each member bone along the polyline
        anchor = np.array([arc_at(poly, sc[bone_names[bi]]["world"]) for bi in c["bones"]])
        order = np.argsort(anchor)
        anchor = anchor[order]
        bones = [c["bones"][i] for i in order]
        s = S[ci][m]
        g = gate[m]
        # along-chain blend: between the joints, plus the tip bone past the end
        sub = np.zeros((int(m.sum()), nb))
        if len(bones) == 1:
            sub[:, bones[0]] = 1.0
        else:
            t = np.zeros(len(s))
            for k in range(len(bones) - 1):
                seg = max(anchor[k + 1] - anchor[k], 1e-9)
                tt = np.clip((s - anchor[k]) / seg, 0.0, 1.0)
                tt = smoothstep(tt)
                span = (s >= anchor[k]) & (s <= anchor[k + 1])
                t = np.where(span, tt, t)
            for k in range(len(bones) - 1):
                span = (s >= anchor[k]) & (s <= anchor[k + 1])
                sub[span, bones[k]] = 1.0 - t[span]
                sub[span, bones[k + 1]] = t[span]
            sub[s < anchor[0], bones[0]] = 1.0
            sub[s > anchor[-1], bones[-1]] = 1.0
        # scalp end stays with the head
        root = 1.0 - smoothstep(s / (a.root_blend / 1000.0)) if a.root_blend > 0 else np.zeros(len(s))
        W[m] = sub * (g * (1.0 - root))[:, None]
        W[m, top] = (1.0 - g) + g * root
    return W, chains, top, gate


def laplacian(W, T, iters, w=0.5):
    n = len(W)
    e = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    e = np.vstack([e, e[:, ::-1]])
    acc = np.zeros_like(W)
    np.add.at(acc, e[:, 0], W[e[:, 1]])
    cnt = np.bincount(e[:, 0], minlength=n).astype(np.float64)
    out = W.copy()
    for _ in range(iters):
        avg = acc / np.clip(cnt, 1, None)[:, None]
        nxt = (1.0 - w) * out + w * np.where(cnt[:, None] > 0, avg, out)
        acc = np.zeros_like(W)
        np.add.at(acc, e[:, 0], nxt[e[:, 1]])
        out = nxt
    return out


def reapply_gate(W, gate, top):
    """After smoothing, force the gate to hold exactly: a vertex 2 mm off the skull
    must stay 100 % rigid, smoothing must not leak motion into it."""
    out = W.copy()
    rest = 1.0 - out[:, top]
    want = rest * gate
    scale = np.divide(want, np.maximum(rest, 1e-9))
    out *= scale[:, None]
    out[:, top] = 1.0 - want
    s = out.sum(1)
    return out / np.maximum(s, 1e-12)[:, None]


def prune(W, k):
    out = np.zeros_like(W)
    for i in range(len(W)):
        row = W[i]
        idx = np.argsort(row)[::-1][:k]
        v = row[idx]
        s = v.sum()
        if s <= 1e-9:
            out[i, idx[0]] = 1.0
        else:
            out[i, idx] = v / s
    return out


def line(tag, W, wi, top, bone_names, V):
    nz = (W > 1e-4).sum(1)
    topw = np.where(wi == top, W, 0.0).sum(1)
    print("  %-6s influences/vert p50 %d p95 %d max %d | multi-bone %d/%d (%.1f%%)"
          % (tag, int(np.percentile(nz, 50)), int(np.percentile(nz, 95)), int(nz.max()),
             int((nz > 1).sum()), len(W), 100.0 * (nz > 1).mean()))
    print("         weight on top (rigid) %.1f%% of total | per-bone verts: %s"
          % (100.0 * topw.sum() / W.sum(),
             " ".join("%d:%d" % (i, int((np.where(wi == i, W, 0).sum(1) > 1e-4).sum()))
                      for i in range(len(bone_names)))))


def deform(W, rest, V, deg, chains):
    """Rotate every chain joint by `deg` about its own rest position (posture test)."""
    R = np.radians(deg)
    ct, st = np.cos(R), np.sin(R)
    Rm = np.array([[1, 0, 0], [0, ct, -st], [0, st, ct]])
    out = {}
    for c in chains:
        moved = np.zeros(len(V))
        for bi in c["bones"]:
            p = rest[bi]
            d = np.linalg.norm((V - p) @ Rm.T + p - V, axis=1)
            moved = np.maximum(moved, d * W[:, bi])
        out[c["key"]] = moved
    allm = np.max(np.stack(list(out.values())), axis=0)
    return out, allm


def skin_positions(W, rest, V, rot_deg, axis, bones=None):
    """Linear blend skinning of V with the listed joints rotated by rot_deg about `axis`.

    `bones` must leave out the head bone: it is not part of the simulation, and
    rotating it would swing the whole hairdo instead of testing the chains.
    """
    R = np.radians(rot_deg)
    ct, st = np.cos(R), np.sin(R)
    ax = np.asarray(axis, dtype=np.float64)
    ax = ax / max(np.linalg.norm(ax), 1e-12)
    K = np.array([[0, -ax[2], ax[1]], [ax[2], 0, -ax[0]], [-ax[1], ax[0], 0]])
    Rm = np.eye(3) + st * K + (1 - ct) * (K @ K)
    out = np.zeros_like(V)
    acc = np.zeros(len(V))
    ids = range(len(rest)) if bones is None else bones
    for bi in ids:
        w = W[:, bi]
        if not np.any(w > 1e-6):
            continue
        p = rest[bi]
        out += w[:, None] * ((V - p) @ Rm.T + p)
        acc += w
    # whatever rides an unrotated bone (the head) stays put
    return out + (1.0 - acc)[:, None] * V


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--mesh", required=True)
    ap.add_argument("--head", required=True, help="bundle holding cf_O_face (the fitted head)")
    ap.add_argument("--out")
    ap.add_argument("--clear-lo", type=float, default=10.0, help="mm, rigid below this clearance")
    ap.add_argument("--clear-hi", type=float, default=30.0, help="mm, fully physical above")
    ap.add_argument("--root-blend", type=float, default=25.0, help="mm of the chain root kept rigid")
    ap.add_argument("--smooth", type=int, default=3, help="Laplacian passes over the weight field")
    ap.add_argument("--max-inf", type=int, default=4)
    ap.add_argument("--deform", type=float, default=10.0, help="deg, for the --report deformation test")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    fm = FaceMesh(a.bundle, a.mesh)
    mp = FaceMesh(a.head, "cf_O_face")
    q = hm.SurfaceQuery(mp.pos, mp.index)
    bone_names = smr_bones(a.bundle, a.mesh)
    sc, _ = scene(a.bundle)
    V = fm.pos
    rest = bind_rest(fm)
    # the bind pose must agree with the transform hierarchy, or the bake is stale
    mismatch = []
    for i, n in enumerate(bone_names):
        if n in sc and np.linalg.norm(sc[n]["world"] - rest[i]) > 1e-5:
            mismatch.append((n, sc[n]["world"] * 1000, rest[i] * 1000))
    if mismatch:
        print("WARN> bind pose != hierarchy for %d bones, e.g. %s" % (len(mismatch), mismatch[0]))
    clr = q.signed_parity(V)[0]
    print("INPUT> %s  mesh %s  v=%d  bones=%d  clearance p5/p50/p95 %.1f/%.1f/%.1f mm"
          % (os.path.basename(a.bundle), a.mesh, fm.nv, len(bone_names),
             *[float(np.percentile(clr * 1000, p)) for p in (5, 50, 95)]))

    W, chains, top, gate = skin(sc, bone_names, V, clr, a)
    line("before", fm.w, fm.wi, top, bone_names, V)
    Ws = reapply_gate(laplacian(W, fm.index, a.smooth), gate, top)
    Ws = prune(Ws, a.max_inf)
    line("after", Ws, np.tile(np.arange(len(bone_names)), (fm.nv, 1)), top, bone_names, V)
    print("  chain mix: %s" % ", ".join("%s:%d" % (c["key"], len(c["bones"])) for c in chains))
    print("  physicality: %d verts rigid (%.1f%%), %d free (%.1f%%), %d in the %.0f..%.0f mm ramp"
          % (int((gate < 1e-3).sum()), 100 * (gate < 1e-3).mean(),
             int((gate > 1 - 1e-3).sum()), 100 * (gate > 1 - 1e-3).mean(),
             int(((gate >= 1e-3) & (gate <= 1 - 1e-3)).sum()), a.clear_lo, a.clear_hi))

    if a.report:
        out, allm = deform(Ws, rest, V, a.deform, chains)
        for k, m in out.items():
            print("  DEFORM %s deg=%+.0f: verts moving >1 mm %4d (%.1f%%), p50 %.2f, max %.2f mm"
                  % (k, a.deform, int((m * 1000 > 1).sum()), 100 * (m * 1000 > 1).mean(),
                     float(np.median(m) * 1000), float(m.max() * 1000)))
        rigid = clr < a.clear_lo / 1000.0
        print("  DEFORM total: >1 mm %d verts (%.1f%%) | within %.0f mm of the skull max %.3f mm"
              % (int((allm * 1000 > 1).sum()), 100 * (allm * 1000 > 1).mean(), a.clear_lo,
                 float(allm[rigid].max() * 1000) if rigid.any() else 0.0))
        for axis, nm in (((1, 0, 0), "X"), ((0, 1, 0), "Y"), ((0, 0, 1), "Z")):
            worst_in, worst_d, moved = 0, 0.0, 0.0
            chain_ids = [i for c in chains for i in c["bones"]]
            top_ids = [i for i in range(len(rest)) if i not in chain_ids]
            for deg in (-a.deform, a.deform):
                Vp = skin_positions(Ws, rest, V, deg, axis, bones=chain_ids)
                d2 = q.signed_parity(Vp)[0]
                moved = max(moved, float(np.linalg.norm(Vp - V, axis=1).max() * 1000))
                worst_in = max(worst_in, int(((d2 < 0) & (clr > 0)).sum()))
                worst_d = min(worst_d, float(d2.min() * 1000))
            print("  POSTURE %s %+0.0f deg: max move %.2f mm | verts pushed inside the skull %d"
                  " | deepest %.2f mm (clearance p1 %.2f)"
                  % (nm, a.deform, moved, worst_in, worst_d, float(np.percentile(clr, 1) * 1000)))
        # the hair must travel as a sheet, not fan apart: edge lengths may not blow up
        E = np.vstack([fm.index[:, [0, 1]], fm.index[:, [1, 2]], fm.index[:, [2, 0]]])
        L0 = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
        keep = L0 > 1e-5
        Vp = skin_positions(Ws, rest, V, a.deform, (0, 1, 0), bones=chain_ids)
        L1 = np.linalg.norm(Vp[E[:, 0]] - Vp[E[:, 1]], axis=1)
        rel = np.abs(L1[keep] - L0[keep]) / L0[keep]
        absd = np.abs(L1[keep] - L0[keep]) * 1000
        j = int(np.argmax(rel))
        print("  POSTURE stretch: edge length change abs p50 %.4f p95 %.3f max %.3f mm"
              " | worst relative %.1f%% on a %.2f mm edge"
              % (np.median(absd), np.percentile(absd, 95), absd.max(), 100 * rel[j],
                 1000 * L0[keep][j]))

    if a.dry:
        print("DRY> no bundle written")
        return
    assert a.out, "--out is required unless --dry"
    # keep the delivered order: index 0 is the strongest influence, four per vertex
    order = np.argsort(-Ws, axis=1, kind="stable")[:, :a.max_inf]
    w2 = np.take_along_axis(Ws, order, axis=1).astype(np.float32)
    wi2 = order.astype(np.int32)
    assert w2.shape == (fm.nv, 4) and wi2.shape == (fm.nv, 4), (w2.shape, wi2.shape)
    fm.lay.write(fm.buf, CH_W, w2)
    fm.lay.write(fm.buf, CH_WI, wi2)
    fm.vd["m_DataSize"] = bytes(fm.buf)
    fm.save(a.out)
    print("SAVED> %s (%d B)" % (a.out, os.path.getsize(a.out)))
    from bundle import diff                              # noqa: E402
    diff(a.bundle, a.out)


if __name__ == "__main__":
    main()