# -*- coding: utf-8 -*-
# [archived] read back hanabi_head01_skull.unity3d: counts / positions / weights / water-tight /
#            crown protrusion, then render.  needs skull/merged2.npz + merged.npz + s1_src.npz.
"""s27: read back hanabi_head01_skull.unity3d (v2), verify, and render.

1. mesh counts / layout / attributes vs merged2.npz
2. untouched objects (typestree hash of every other object in the bundle)
3. watertightness: position-welded topology, boundary edges near the seam (must add 0)
4. crown protrusion vs the source sheet
5. z-buffer renders -> fin_fixed_front / fin_fixed_side / fin_fixed_back (+ parts, crown close up)
"""
import hashlib
import json
import os
import sys

import numpy as np
import UnityPy
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree

ROOT = r"C:/Users/SenKini/文件/pi_workspace/game-mod-dev"
SK = os.path.join(ROOT, "out/scratch/kks_head/skull")
SRC = os.path.join(ROOT, "dist/Sparkle_Head/abdata/chara/MOD/hanabi/hanabi_head01.unity3d")
OUT = os.path.join(SK, "hanabi_head01_skull.unity3d")
FMT = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4, 12: 4, 13: 4}
NP = {0: "<f4", 1: "<f2", 2: "<u1", 3: "<i1", 4: "<u2", 5: "<i2", 6: "<u1", 7: "<i1",
      8: "<u2", 9: "<i2", 10: "<u4", 11: "<i4", 12: "<f4", 13: "<f4"}


def lay_of(ch, n):
    ns = 1 + max(c["stream"] for c in ch)
    stride = {s: sum(c["dimension"] * FMT[c["format"]] for c in ch
                     if c["stream"] == s and c["dimension"] > 0) for s in range(ns)}
    off, acc = {}, 0
    for s in range(ns):
        off[s] = acc
        acc = (acc + stride[s] * n + 15) & ~15
    return off, stride, acc


def readf(buf, ch, off, stride, idx, n, dim):
    c = ch[idx]
    p = off[c["stream"]] + c["offset"] + 0
    st = stride[c["stream"]]
    dt = np.dtype(NP[c["format"]])
    out = np.empty((n, dim), dtype=np.float64 if dt.kind == "f" else np.int64)
    for i in range(n):
        out[i] = np.frombuffer(bytes(buf[p + i * st:p + i * st + dim * dt.itemsize]), dtype=dt)
    return out


def get_face(env):
    for o in env.objects:
        if o.type.name == "Mesh":
            t = o.read_typetree()
            if t.get("m_Name") == "cf_O_face":
                return o, t
    return None, None


def main():
    m = np.load(os.path.join(SK, "merged2.npz"), allow_pickle=True)
    m1 = np.load(os.path.join(SK, "merged.npz"), allow_pickle=True)
    pos, nrm, uv, widx, wval = m["pos"], m["nrm"], m["uv"], m["widx"], m["wval"]
    T = m["T"].astype(np.int64)
    NV = len(pos)
    nS, nC = int(m["nS"]), int(m["nC"])
    rim_idx, ring_idx = m["rim_idx"], m["ring_idx"]
    rim_paired = np.asarray(m["rim_paired"], np.int64)

    envA = UnityPy.load(SRC)
    envB = UnityPy.load(OUT)
    oA, tA = get_face(envA)
    oB, tB = get_face(envB)
    assert oB is not None
    vd = tB["m_VertexData"]
    n = vd["m_VertexCount"]
    ch = vd["m_Channels"]
    off, stride, size = lay_of(ch, n)
    buf = vd["m_DataSize"]
    P = readf(buf, ch, off, stride, 0, n, 3) * 1000.0
    Nn = readf(buf, ch, off, stride, 1, n, 3)
    TT = readf(buf, ch, off, stride, 2, n, 4)
    C = readf(buf, ch, off, stride, 3, n, 4)
    U = readf(buf, ch, off, stride, 4, n, 2)
    U1 = readf(buf, ch, off, stride, 5, n, 2)
    Wf = readf(buf, ch, off, stride, 12, n, 4)
    Wi = readf(buf, ch, off, stride, 13, n, 4)
    ib = np.frombuffer(bytes(tB["m_IndexBuffer"]), dtype="<u4").astype(np.int64)
    print("=== 1. mesh ===")
    print("  verts %d (expect %d) ; indices %d (%d tris, expect %d) ; ifmt %s ; buffer %d/%d" % (
        n, NV, len(ib), len(ib) // 3, len(T), tB.get("m_IndexFormat"), len(buf), size))
    print("  pos err %.3e mm ; normal err %.3e ; uv0 err %.3e ; weights err %.3e ; boneidx equal %s" % (
        np.abs(P - pos).max(), np.abs(Nn - nrm).max(), np.abs(U - uv).max(),
        np.abs(Wf - wval).max(), bool((Wi.astype(np.int64) == widx).all())))
    print("  |n|-1 max %.2e ; |t|-1 max %.2e ; uv0 range [%.4f,%.4f] ; colour %s" % (
        np.abs(np.linalg.norm(Nn, axis=1) - 1).max(), np.abs(np.linalg.norm(TT[:, :3], axis=1) - 1).max(),
        U.min(), U.max(), sorted(set(C.astype(np.uint8).ravel().tolist()))))
    print("  weight row sums: min %.6f max %.6f ; bone idx max %d (<42)" % (
        Wf.sum(1).min(), Wf.sum(1).max(), int(Wi.max())))
    subs = tB["m_SubMeshes"]
    ok = True
    for k, s in enumerate(subs):
        a = s["firstByte"] // 4
        b = a + s["indexCount"]
        ok &= (b <= len(ib)) and (s["firstByte"] % 4 == 0)
    print("  submeshes %d ; total indexCount %d == %d ; ranges ok %s" % (
        len(subs), sum(s["indexCount"] for s in subs), len(ib), bool(ok)))
    print("  per-submesh indexCount %s" % [s["indexCount"] for s in subs])
    chn = [c["name"] for c in tB["m_Shapes"]["channels"]]
    chA = [c["name"] for c in tA["m_Shapes"]["channels"]]
    print("  shapes %d channels ; names+order identical to source: %s" % (
        len(chn), chn == chA))
    print("  shape delta verts %d (source %d) ; per-shape counts equal: %s" % (
        len(tB["m_Shapes"]["vertices"]), len(tA["m_Shapes"]["vertices"]),
        [s["vertexCount"] for s in tB["m_Shapes"]["shapes"]] ==
        [s["vertexCount"] for s in tA["m_Shapes"]["shapes"]]))
    # delta values check for a channel
    vi = tB["m_Shapes"]["vertices"]
    chan0 = tB["m_Shapes"]["shapes"][20]
    d0 = np.zeros(NV)
    for e in vi[chan0["firstVertex"]:chan0["firstVertex"] + chan0["vertexCount"]]:
        d0[e["index"]] = np.linalg.norm([e["vertex"][k] for k in "xyz"]) * 1000.0
    ref = np.linalg.norm(m["bs_deltas"][20], axis=1)
    print("  channel[20] delta reconstruction err %.3e mm" % np.abs(d0 - ref).max())
    print("  bindpose %d ; bonesAABB %d ; IsReadable %s" % (
        len(tB["m_BindPose"]), len(tB["m_BonesAABB"]), tB.get("m_IsReadable")))

    # ---------------- 2. untouched objects ----------------
    def h(env):
        d = {}
        for o in env.objects:
            try:
                d[(o.type.name, o.path_id)] = hashlib.md5(
                    json.dumps(o.read_typetree(), sort_keys=True, default=str).encode()).hexdigest()
            except Exception:
                d[(o.type.name, o.path_id)] = "unreadable"
        return d
    ha, hb = h(envA), h(envB)
    keys = set(ha) | set(hb)
    changed = [k for k in keys if ha.get(k) != hb.get(k)]
    print("\n=== 2. bundle integrity ===")
    print("  objects src %d / out %d ; missing %d ; extra %d ; changed %d" % (
        len(ha), len(hb), len(set(ha) - set(hb)), len(set(hb) - set(ha)), len(changed)))
    for k in changed[:10]:
        print("     changed:", k)

    # ---------------- 3. watertightness ----------------
    print("\n=== 3. watertight ===")
    tree = cKDTree(pos)
    pr = tree.query_pairs(1e-4, output_type="ndarray")
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    g = coo_matrix((np.ones(len(pr)), (pr[:, 0], pr[:, 1])), shape=(NV, NV))
    _, lab = connected_components(g, directed=False)
    nw = lab.max() + 1
    Tw = lab[T]
    good = (Tw[:, 0] != Tw[:, 1]) & (Tw[:, 1] != Tw[:, 2]) & (Tw[:, 0] != Tw[:, 2])
    Tw = Tw[good]
    E = np.vstack([Tw[:, [0, 1]], Tw[:, [1, 2]], Tw[:, [2, 0]]])
    uq, cnt = np.unique(np.sort(E, 1), axis=0, return_counts=True)
    bnd = uq[cnt == 1]
    print("  position-welded: %d verts (from %d) ; %d tris (degenerate %d) ; edges %d" % (
        nw, NV, len(Tw), int((~good).sum()), len(uq)))
    print("  boundary %d ; manifold %d ; non-manifold %d" % (
        len(bnd), int((cnt == 2).sum()), int((cnt > 2).sum())))
    # which boundary verts belong to the seam neighbourhood?
    seamv = np.unique(np.concatenate([rim_idx, ring_idx + nS,
                                      np.arange(nS + nC, NV)]))
    seamw = np.unique(lab[seamv])
    bs = np.unique(bnd)
    hit = np.isin(bs, seamw).sum()
    print("  seam verts %d (welded %d) ; boundary verts touching the seam: %d" % (
        len(seamv), len(seamw), int(hit)))
    # non-seam boundary -> list the biggest loops (pre-existing holes)
    other = np.setdiff1d(bs, seamw)
    if len(other):
        sub = bnd[np.isin(bnd, other).all(1)]
        deg = np.bincount(sub.ravel())
        print("  remaining boundary: %d verts %d edges (pre-existing: neck/eyes/lash/mouth)" % (
            len(other), len(sub)))
        adj = {}
        for a, b in sub:
            adj.setdefault(int(a), []).append(int(b))
            adj.setdefault(int(b), []).append(int(a))
        seen, loops = set(), []
        for v in adj:
            if v in seen:
                continue
            st, comp = [v], []
            seen.add(v)
            while st:
                x = st.pop()
                comp.append(x)
                for y in adj[x]:
                    if y not in seen:
                        seen.add(y)
                        st.append(y)
            loops.append(comp)
        loops.sort(key=len, reverse=True)
        for c in loops[:6]:
            ids = np.unique(lab)[:0]
            wid = np.array(c)
            msk = np.isin(lab, wid)
            Pc = pos[msk]
            print("     loop n=%-3d bbox %s .. %s" % (
                len(c), np.round(Pc.min(0), 1), np.round(Pc.max(0), 1)))
    # connected components of the merged surface
    Gt = coo_matrix((np.ones(len(Tw)), (Tw[:, 0], Tw[:, 1])), shape=(nw, nw))
    nc, cl = connected_components(Gt, directed=False)
    sizes = np.bincount(cl)
    print("  surface components %d ; sizes %s" % (nc, sorted(sizes.tolist(), reverse=True)[:6]))

    # ---- 3b. new boundary edges vs the source bundle (must be 0)
    ss = np.load(os.path.join(SK, "s1_src.npz"), allow_pickle=True)
    sV = ss["V"].astype(np.float64)          # already in mm, same frame as merged pos
    sT = ss["T"].astype(np.int64)
    def bkeys(V, TT):
        key = {}
        for i, p in enumerate(V):
            key.setdefault(tuple(np.round(p, 4).tolist()), i)
        E = np.vstack([TT[:, [0, 1]], TT[:, [1, 2]], TT[:, [2, 0]]])
        E = np.sort(E, 1)
        uq2, c2 = np.unique(E, axis=0, return_counts=True)
        out = set()
        for (a, b), c in zip(uq2, c2):
            if c == 1:
                ka = tuple(np.round(V[a], 4).tolist())
                kb = tuple(np.round(V[b], 4).tolist())
                out.add((min(ka, kb), max(ka, kb)))
        return out
    src_b = bkeys(sV, sT)
    out_b = bkeys(pos, T)
    new_b = out_b - src_b
    print("  boundary edges: source %d ; merged %d ; NEW (introduced by the merge) %d" % (
        len(src_b), len(out_b), len(new_b)))

    # ---------------- 4. render ----------------
    print("\n=== 4. render ===")
    texobj = None
    for o in envB.objects:
        if o.type.name == "Texture2D" and o.read_typetree().get("m_Name") == "cf_t_head":
            texobj = o
            break
    tex = np.asarray(texobj.read().image.convert("RGBA"), dtype=np.float64) / 255.0
    selfn = np.cross(pos[T[:, 1]] - pos[T[:, 0]], pos[T[:, 2]] - pos[T[:, 0]])
    fn = selfn / np.maximum(np.linalg.norm(selfn, axis=1), 1e-12)[:, None]

    def render(azim, elev, size, fname, title, wire=True, zoom=1.0, parts=False, focus=None):
        a, e = np.radians(azim), np.radians(elev)
        fwd = np.array([np.cos(e) * np.sin(a), np.sin(e), np.cos(e) * np.cos(a)])
        right = np.cross(np.array([0.0, 1.0, 0.0]), fwd)
        right /= np.linalg.norm(right)
        up = np.cross(fwd, right)
        X = pos @ right
        Y = pos @ up
        Z = pos @ fwd
        cx, cy = (X.min() + X.max()) / 2, (Y.min() + Y.max()) / 2
        if focus is not None:
            cx, cy = float(np.dot(focus, right)), float(np.dot(focus, up))
        sc = (size - 40) / max(X.max() - X.min(), Y.max() - Y.min()) * zoom
        px = (X - cx) * sc + size / 2
        py = size / 2 - (Y - cy) * sc
        img = np.zeros((size, size, 3))
        zb = np.full((size, size), -1e18)
        light = np.array([0.4, 0.55, 0.75]) / np.linalg.norm([0.4, 0.55, 0.75])
        # painter work: bucket triangles by depth of centroid, draw far first
        order = np.argsort(Z[T].mean(1))
        H, Wd = tex.shape[:2]
        nSrcT = int(m["n_src_tris"])
        nCapT = int(m["n_cap_tris"])
        for ti in order:
            tri = T[ti]
            x0, y0 = px[tri], py[tri]
            z0 = Z[tri]
            nz = fn[ti] @ fwd
            if nz <= 0.02:
                continue
            minx, maxx = int(max(x0.min(), 0)), int(min(x0.max(), size - 1))
            miny, maxy = int(max(y0.min(), 0)), int(min(y0.max(), size - 1))
            if minx > maxx or miny > maxy:
                continue
            xs = np.arange(minx, maxx + 1)
            ys = np.arange(miny, maxy + 1)
            gx, gy = np.meshgrid(xs, ys)
            d = (x0[1] - x0[0]) * (y0[2] - y0[0]) - (x0[2] - x0[0]) * (y0[1] - y0[0])
            if abs(d) < 1e-12:
                continue
            w1 = ((gx - x0[0]) * (y0[2] - y0[0]) - (x0[2] - x0[0]) * (gy - y0[0])) / d
            w2 = ((x0[1] - x0[0]) * (gy - y0[0]) - (gx - x0[0]) * (y0[1] - y0[0])) / d
            w0 = 1 - w1 - w2
            ins = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
            if not ins.any():
                continue
            zz = w0 * z0[0] + w1 * z0[1] + w2 * z0[2]
            yq, xq = gy[ins], gx[ins]
            zq = zz[ins]
            m2 = zq > zb[yq, xq]
            if not m2.any():
                continue
            yq, xq, zq = yq[m2], xq[m2], zq[m2]
            u = w0[ins][m2] * uv[tri[0], 0] + w1[ins][m2] * uv[tri[1], 0] + w2[ins][m2] * uv[tri[2], 0]
            v = w0[ins][m2] * uv[tri[0], 1] + w1[ins][m2] * uv[tri[1], 1] + w2[ins][m2] * uv[tri[2], 1]
            tx = np.clip((u * (Wd - 1)).astype(int), 0, Wd - 1)
            ty = np.clip(((1 - v) * (H - 1)).astype(int), 0, H - 1)
            col = tex[ty, tx, :3]
            if parts:
                if ti >= nSrcT + nCapT:
                    col = np.tile(np.array([0.2, 1.0, 0.3]), (len(tx), 1))
                elif ti >= nSrcT:
                    col = np.tile(np.array([1.0, 0.25, 0.2]), (len(tx), 1))
            lam = max(float(fn[ti] @ light), 0.0)
            shade = 0.42 + 0.58 * lam
            img[yq, xq] = col * shade
            zb[yq, xq] = zq
        out = Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
        dr = ImageDraw.Draw(out)
        if wire:
            edges = set()
            for ti, tri in enumerate(T):
                # depth test on the triangle centroid so hidden wire does not bleed through
                cxi = int(np.clip(round(px[tri].mean()), 0, size - 1))
                cyi = int(np.clip(round(py[tri].mean()), 0, size - 1))
                if zb[cyi, cxi] < Z[tri].mean() - 3.0:
                    continue
                for a, b in ((0, 1), (1, 2), (2, 0)):
                    i, j = tri[a], tri[b]
                    edges.add((min(i, j), max(i, j)))
            for i, j in edges:
                dr.line([(px[i], py[i]), (px[j], py[j])], fill=(70, 82, 104))
        dr.text((6, 6), title, fill=(230, 235, 245))
        out.save(os.path.join(SK, fname))
        print("  wrote", fname)

    render(180.0, 6.0, 760, "fin_fixed_back.png", "v2 back view (atlas shaded, wire)")
    render(90.0, 6.0, 760, "fin_fixed_side.png", "v2 side view (atlas shaded, wire)")
    render(0.0, 6.0, 760, "fin_fixed_front.png", "v2 front view (atlas shaded, wire)")
    render(20.0, 22.0, 700, "fin_fixed_crown.png", "v2 crown close up (hairline region)",
           zoom=2.3, focus=np.array([0.0, 190.0, 60.0]))
    render(0.0, 22.0, 700, "fin_fixed_crown_front.png", "v2 crown close up, front",
           zoom=2.3, focus=np.array([0.0, 190.0, 60.0]))
    render(180.0, 6.0, 760, "fin_fixed_parts_back.png",
           "parts: white=source face, RED=stock cap, GREEN=zipper band (back)", parts=True)
    render(90.0, 6.0, 760, "fin_fixed_parts_side.png",
           "parts: white=source face, RED=stock cap, GREEN=zipper band (side)", parts=True)
    render(20.0, 22.0, 700, "fin_fixed_parts_crown.png",
           "parts: WHITE=source, RED=cap, GREEN=band ; crown close up", parts=True,
           zoom=2.3, focus=np.array([0.0, 190.0, 60.0]))

    # atlas + patch rects debug
    img = Image.fromarray((tex * 255).astype(np.uint8)).convert("RGB")
    dr = ImageDraw.Draw(img)
    px0, py0, bs = m["patch_px"]
    dr.rectangle([px0, py0, px0 + bs, py0 + bs], outline=(0, 255, 0), width=2)
    dr.text((px0 + 2, py0 + 2), "cap UV patch", fill=(0, 255, 0))
    for tri in T[nS:]:
        pts = [(uv[i, 0] * 511, (1 - uv[i, 1]) * 511) for i in tri]
        dr.polygon(pts, outline=(255, 80, 80))
    img.save(os.path.join(SK, "atlas_patch2.png"))
    print("  wrote atlas_patch2.png")

    # ---- crown protrusion vs the source skin sheet
    sys.path.insert(0, SK)
    import s6_patch as S6
    SMP = m["SMP"].astype(np.int64)
    nRT = int(m["n_src_tris"])
    skin = np.isin(SMP[:nRT], [1, 3, 4, 5, 6, 7])
    sheetT = T[:nRT][skin]
    q, d, tb = S6.nearest_on_mesh(P[nS:], P[:nS], sheetT, k=10)
    fn2 = np.cross(P[sheetT[:, 1]] - P[sheetT[:, 0]], P[sheetT[:, 2]] - P[sheetT[:, 0]])
    fn2 /= np.maximum(np.linalg.norm(fn2, axis=1), 1e-12)[:, None]
    sgn = ((P[nS:] - q) * fn2[tb]).sum(1)
    ynew = P[nS:, 1]
    cr = (ynew > 150) & (d < 40)
    print("\n=== 5. crown protrusion (read back from the bundle) ===")
    print("  crown(y>150, d<40) n=%d  signed p50 %+.2f p95 %+.2f max %+.2f mm (+ = outside)" % (
        int(cr.sum()), np.median(sgn[cr]), np.percentile(sgn[cr], 95), sgn[cr].max()))
    print("  new verts outside the sheet by >3mm (d<40): %d" % int(((sgn > 3.0) & (d < 40)).sum()))


if __name__ == "__main__":
    main()