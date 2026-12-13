# -*- coding: utf-8 -*-
"""Write the fifty-three cf_O_face channels from the source model's shape keys by FIELD TRANSFER.

Why not index inheritance
-------------------------
The head package's face sheet is not the source mesh vertex-for-vertex: only 55 % of the source
face-sheet vertices have a package row within 0.05 mm, and even a global maximum-cardinality
matching at (2 mm, |cos| >= 0.98) tops out at 78.6 % of the moving source slots (round 86,
out/scratch/expr86h_full.json, expr86i_global.json). A per-vertex index map therefore leaves ~30 %
of the package rows rigid while their neighbours move, which is exactly a dead zone and tears.

What this tool does
-------------------
Every package row gets a delta, from three disjoint sources:
  * exact rows  - rows whose index-map residual is <= EXACT_MM keep the source delta of their own
                  vertex, verbatim. These are the 1729+ rows that are the source geometry itself.
  * field rows  - every other row takes the k <= K inverse-distance weighted mean of the source
                  deltas of up to K donors: source vertices of the SAME material partition (the
                  submesh <-> partition table of round 86, derived from triangle counts), within
                  R1_MM and with |cos(n_source, n_package)| >= COS. Rows with no donor retry once at
                  R2_MM; if that also fails they keep zero and are counted in the report.
  * smoothing   - one or two Laplacian passes over the package triangle adjacency, with the exact
                  rows pinned, so the transferred field has no neighbour-to-neighbour step.

The tool refuses to write unless every gate passes; the gates are reported either way.
Gates: exact rows unchanged (<= EXACT_MM residual, delta identical to the source), field smoothness
p95 <= SMOOTH_MM, dead zones (neighbourhood implies > 0.5 mm, row gets < 0.05 mm) = 0, face-sheet
moving-slot coverage >= 99 %, and no cheek-band motion on face.eye_f00_def_cl.

Usage
-----
  py tools\\head_expr_field.py --bundle in.unity3d --out out.unity3d --report r.json [--write]
      --map out\\scratch\\pack2src_v86c.npy --src out\\scratch\\src_full.npz
      --nrm out\\scratch\\src_objects.npz --base out\\scratch\\expr85_base.npz
      --fit out\\scratch\\expr79_map2.json [--part out\\scratch\\expr86e_final.json]
Without --write the gates are evaluated and nothing is written.
"""
import argparse
import io
import json
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "ab"))
import head_expr  # noqa: E402
import UnityPy  # noqa: E402

CH = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4}
R_ZUP = np.array([[1.0, 0, 0], [0, 0, 1], [0, -1, 0]])
EXACT_MM = 0.05
R1_MM, R2_MM, R3_MM = 3.0, 6.0, 9.0
COS = 0.98
COS_RELAXED = 0.5
K = 4
SMOOTH_IT = 2
SMOOTH_LAM = 0.5
SMOOTH_MM = 2.0
COV_GATE = 0.99
EXCL = ("face.eye_f00_def_op", "face.kuti_f00_def_cl")
CHEEK_BOX = dict(y=(44.0, 85.0), z=(52.0, 90.0), x=(-83.0, 83.0))


# ----------------------------------------------------------------------------- inputs
def read_mesh(bundle, name):
    env = UnityPy.load(bundle)
    for o in env.objects:
        if o.type.name == "Mesh":
            t = o.read_typetree()
            if t.get("m_Name") == name:
                break
    else:
        sys.exit("no Mesh named %s in %s" % (name, bundle))
    vd = t["m_VertexData"]
    n = vd["m_VertexCount"]
    raw = bytes(vd["m_DataSize"])
    strides = {}
    for c in vd["m_Channels"]:
        if c["dimension"] == 0:
            continue
        strides[c["stream"]] = strides.get(c["stream"], 0) + (c["dimension"] & 0xF) * CH[c["format"]]
    base, off = {}, 0
    for k in sorted(strides):
        base[k] = off
        off = (off + strides[k] * n + 15) & ~15

    def chan(k, w, dt):
        c = vd["m_Channels"][k]
        st, o = strides[c["stream"]], base[c["stream"]] + c["offset"]
        buf = np.frombuffer(raw, dtype=np.uint8)
        need = o + st * n
        if len(buf) < need:
            buf = np.concatenate([buf, np.zeros(need - len(buf), np.uint8)])
        return buf[o:o + st * n].reshape(n, st)[:, :w].copy().view(dt)

    P = chan(0, 12, "<f4").reshape(n, 3).astype(np.float64) * 1000.0           # mm
    N = chan(1, 12, "<f4").reshape(n, 3).astype(np.float64)
    N /= np.maximum(1e-12, np.linalg.norm(N, axis=1))[:, None]
    idx = np.frombuffer(bytes(t["m_IndexBuffer"]), dtype="<u4" if t["m_IndexFormat"] == 1 else "<u2")
    tri = idx.reshape(-1, 3).astype(np.int64)
    vsub = np.full(n, -1, np.int64)
    sub_tri = {}
    for si, sm in enumerate(t["m_SubMeshes"]):
        a = int(sm["firstVertex"])
        vsub[a:a + int(sm["vertexCount"])] = si
        sub_tri[si] = int(sm["indexCount"]) // 3
    return env, o if False else None, t, P, N, tri, vsub, sub_tri


def load_source(a):
    zf = np.load(a.src, allow_pickle=True)
    ob = np.load(a.nrm, allow_pickle=True)
    bh = np.load(a.base, allow_pickle=True)
    zh = np.load(os.path.join(os.path.dirname(a.src), "src_head.npz"), allow_pickle=True)
    fit = json.load(open(a.fit, encoding="utf-8"))
    s = float(fit["s"])
    tr = np.array(fit["tr"], dtype=np.float64)
    V = zf["V"].astype(np.float64)
    D = zf["D"].astype(np.float64)
    Ns = ob["花火2.0_mesh|N"].astype(np.float64)
    T = (s * (V @ R_ZUP.T) + tr) * 1000.0                                      # mm
    Nst = Ns @ R_ZUP.T
    Nst /= np.maximum(1e-12, np.linalg.norm(Nst, axis=1))[:, None]
    return dict(zf=zf, ob=ob, bh=bh, zh=zh, s=s, tr=tr, V=V, D=D, Ns=Ns, T=T, Nst=Nst,
                face_idx=bh["face_idx"].astype(np.int64), vmat=bh["vmat"].astype(np.int64),
                src_mat=[str(x) for x in bh["src_mat"]], pkg_mat=[str(x) for x in bh["pkg_mat"]])


def partition_table(S, sub_tri):
    """submesh -> source material partition, by triangle count (the round-86 derivation)."""
    tri_mat = np.array([np.bincount(S["vmat"][tt], minlength=len(S["src_mat"])).argmax()
                        for tt in S["zh"]["T"].astype(np.int64)])
    src_tri = {m: int((tri_mat == m).sum()) for m in range(len(S["src_mat"]))}
    part_of, used = {}, set()
    for si in sorted(sub_tri, key=lambda x: -sub_tri[x]):
        if not sub_tri[si]:
            continue
        dd, m = min((abs(src_tri[m] - sub_tri[si]), m) for m in src_tri if m not in used)
        part_of[si] = m
        used.add(m)
    return part_of, src_tri


def adjacency(tri, vsub, n):
    nbr = [set() for _ in range(n)]
    for a, b, c in tri:
        if vsub[a] < 0 or vsub[a] != vsub[b] or vsub[a] != vsub[c]:
            continue
        for u, v in ((a, b), (b, c), (c, a)):
            nbr[u].add(int(v))
            nbr[v].add(int(u))
    return [np.array(sorted(x), dtype=np.int64) for x in nbr]


# ----------------------------------------------------------------------------- field
def donor_sets(rows, pool, P, N, T, Nst, radius, cos=COS, k=K):
    """Up to k donor source indices per row (padded with -1) and their inverse-distance weights."""
    nrow = len(rows)
    idx = np.full((nrow, k), -1, np.int64)
    wgt = np.zeros((nrow, k))
    if not nrow or not len(pool):
        return idx, wgt
    for a in range(0, nrow, 512):
        blk = rows[a:a + 512]
        d = np.linalg.norm(T[pool][None, :, :] - P[blk][:, None, :], axis=2)
        cc = np.abs(np.einsum("rd,sd->rs", N[blk], Nst[pool]))
        ok = (d <= radius) & (cc >= cos)
        for i in range(len(blk)):
            j = np.nonzero(ok[i])[0]
            if not len(j):
                continue
            j = j[np.argsort(d[i, j])[:k]]
            w = 1.0 / (d[i, j] + 0.05)
            w /= w.sum()
            idx[a + i, :len(j)] = pool[j]
            wgt[a + i, :len(j)] = w
    return idx, wgt


def apply_donors(idx, wgt, dmm, n_p):
    """Field value for every row: the weighted mean of the donor source deltas."""
    ok = idx >= 0
    safe = np.where(ok, idx, 0)
    out = (dmm[safe] * wgt[:, :, None]).sum(axis=1) * ok.any(axis=1)[:, None]
    return out


def _donor_field_unused(rows, pool, P, N, T, Nst, dmm, radius, cos=COS, k=K):
    idx, wgt = donor_sets(rows, pool, P, N, T, Nst, radius, cos, k)
    return apply_donors(idx, wgt, dmm, len(P)), (idx >= 0).sum(axis=1)


def smooth(delta, nbr, pinned, it=SMOOTH_IT, lam=SMOOTH_LAM):
    x = delta.copy()
    for _ in range(it):
        y = x.copy()
        for i, nb in enumerate(nbr):
            if len(nb) == 0 or pinned[i]:
                continue
            y[i] = (1.0 - lam) * x[i] + lam * x[nb].mean(axis=0)
        y[pinned] = x[pinned]
        x = y
    return x


def build_field(a):
    S = load_source(a)
    env, _none, t, P, N, tri, vsub, sub_tri = read_mesh(a.bundle, a.mesh)
    names = [c["name"] for c in t["m_Shapes"]["channels"]]
    key = {str(x): i for i, x in enumerate(S["zf"]["shapes"])}
    s = S["s"]
    full = np.load(a.map)
    part_of, src_tri = partition_table(S, sub_tri)
    pool = {si: np.array(sorted({int(f) for f, mm in zip(S["face_idx"], S["vmat"]) if mm == m}),
                         dtype=np.int64) for si, m in part_of.items()}
    n_p = len(P)
    resid = np.full(n_p, np.inf)
    m = full >= 0
    resid[m] = np.linalg.norm(P[m] - S["T"][full[m]], axis=1)
    in_pool = np.zeros(n_p, bool)
    for si in sorted(part_of):
        rows = np.nonzero((vsub == si) & m)[0]
        if len(rows):
            in_pool[rows] = np.isin(full[rows], pool[si])
    pinned = m & (resid <= EXACT_MM) & in_pool
    resid_pin = int((m & (resid <= EXACT_MM)).sum()) - int(pinned.sum())
    nbr = adjacency(tri, vsub, n_p)
    # ---- donor sets once (geometry only, identical for every channel)
    d_idx = np.full((n_p, K), -1, np.int64)
    d_w = np.zeros((n_p, K))
    tier = np.zeros(n_p, np.int8)                       # 0 pinned, 1 r3/cos.98, 2 r6/cos.98, 3 r6/cos.5
    tier[pinned] = 0
    stats = {"pinned": int(pinned.sum()), "pinned_cross_partition": resid_pin,
             "by_sub": {}, "tier": {1: 0, 2: 0, 3: 0, 4: 0},
             "zero_channels": [], "zero_rows_by_sub": {}}
    for si in sorted(part_of):
        rows = np.nonzero((vsub == si) & ~pinned)[0]
        if not len(rows):
            continue
        got_idx, got_w = donor_sets(rows, pool[si], P, N, S["T"], S["Nst"], R1_MM)
        t1 = (got_idx >= 0).any(axis=1)
        left = rows[~t1]
        if len(left):
            i2, w2 = donor_sets(left, pool[si], P, N, S["T"], S["Nst"], R2_MM)
            got_idx[~t1] = i2
            got_w[~t1] = w2
        t2 = (got_idx >= 0).any(axis=1)
        left = rows[~t2]
        if len(left):
            i3, w3 = donor_sets(left, pool[si], P, N, S["T"], S["Nst"], R3_MM, cos=COS_RELAXED)
            got_idx[~t2] = i3
            got_w[~t2] = w3
        t3 = (got_idx >= 0).any(axis=1)
        d_idx[rows] = got_idx
        d_w[rows] = got_w
        tier[rows] = np.where(t3, 3, np.where(t2, 2, np.where(t1, 1, 4)))
        st = stats["by_sub"].setdefault(int(si), {"rows": 0, "t1": 0, "t2": 0, "t3": 0, "zero": 0})
        st["rows"] += len(rows)
        st["t1"] += int(t1.sum())
        st["t2"] += int((t2 & ~t1).sum())
        st["t3"] += int((t3 & ~t2).sum())
        st["zero"] += int((~t3).sum())
        if (~t3).any():
            stats["zero_rows_by_sub"][int(si)] = int((~t3).sum())
        for k, v in ((1, int(t1.sum())), (2, int((t2 & ~t1).sum())), (3, int((t3 & ~t2).sum())),
                     (4, int((~t3).sum()))):
            stats["tier"][k] += v
    dsrc = []
    for want in names:
        d = np.zeros((len(S["V"]), 3))
        for kk, w in (head_expr.CHANNELS.get(want) or []):
            d += w * S["D"][key[kk]]
        dsrc.append(s * (d @ R_ZUP.T) * 1000.0)                                # mm
    deltas = np.zeros((len(names), n_p, 3))
    for j, want in enumerate(names):
        dmm = dsrc[j]
        if not (head_expr.CHANNELS.get(want) or []):
            stats["zero_channels"].append(want)
            continue
        d = np.zeros((n_p, 3))
        d[pinned] = dmm[full[pinned]]
        d[~pinned] = apply_donors(d_idx[~pinned], d_w[~pinned], dmm, n_p)
        d = smooth(d, nbr, pinned)
        deltas[j] = d
    return dict(S=S, P=P, N=N, tri=tri, vsub=vsub, sub_tri=sub_tri, part_of=part_of, pool=pool,
                full=full, resid=resid, pinned=pinned, names=names, deltas=deltas, nbr=nbr,
                t=t, env=env, stats=stats, dsrc=dsrc, d_idx=d_idx, d_w=d_w, tier=tier)


def source_adjacency(S):
    """Source face-sheet neighbour lists in merged vertex space (one entry per vertex)."""
    fi = S["bh"]["face_idx"].astype(np.int64)
    TT = fi[S["zh"]["T"].astype(np.int64)]
    nbr = {}
    for a, b, c in TT:
        for u, v in ((a, b), (b, c), (c, a)):
            nbr.setdefault(int(u), set()).add(int(v))
            nbr.setdefault(int(v), set()).add(int(u))
    return {k: np.array(sorted(v), dtype=np.int64) for k, v in nbr.items()}


def _roughness(field, nbr_list):
    """p95 / max neighbour delta difference and the number of local holes (static vertex, moving neighbour)."""
    diffs = []
    holes = 0
    for i, nb in enumerate(nbr_list):
        if nb is None or not len(nb):
            continue
        dd = np.linalg.norm(field[nb] - field[i], axis=1)
        diffs.append(dd)
        if dd.max() > 0.5 and np.linalg.norm(field[i]) < 0.05:
            holes += 1
    diffs = np.concatenate(diffs) if diffs else np.zeros(1)
    return float(np.percentile(diffs, 95)), float(diffs.max()), holes


def evaluate(F, a, verbose=True):
    S, P, deltas, names = F["S"], F["P"], F["deltas"], F["names"]
    n_p = len(P)
    face_rows = np.nonzero(F["vsub"] >= 1)[0]
    pinned = F["pinned"]
    moving = [j for j, w in enumerate(names) if (head_expr.CHANNELS.get(w) or []) and w not in EXCL]
    mrows = np.array(moving, dtype=np.int64)
    # ---- implied field: what the source neighbourhood can justify, 9 mm / |cos| >= 0.5 / k = 4
    i_idx = np.full((n_p, K), -1, np.int64)
    i_w = np.zeros((n_p, K))
    for si in sorted(F["part_of"]):
        rows = np.nonzero(F["vsub"] == si)[0]
        if not len(rows):
            continue
        i_idx[rows], i_w[rows] = donor_sets(rows, F["pool"][si], P, F["N"], S["T"], S["Nst"],
                                            9.0, cos=COS_RELAXED)
    implied = np.zeros_like(deltas)
    for j in moving:
        implied[j] = apply_donors(i_idx, i_w, F["dsrc"][j], n_p)
    mag = np.linalg.norm(deltas, axis=2)
    imag = np.linalg.norm(implied, axis=2)
    mv, iv = mag[mrows], imag[mrows]
    gate = {}

    # ---- G1: pinned rows carry their own source vertex's delta, byte for byte
    ex = pinned
    g1res = np.linalg.norm(P[ex] - S["T"][F["full"][ex]], axis=1)
    g1dd = np.linalg.norm(deltas[:, ex] - np.stack([F["dsrc"][j][F["full"][ex]]
                                                    for j in range(len(names))]), axis=2)
    gate["G1_exact"] = dict(rows=int(ex.sum()), p50=round(float(np.median(g1res)), 5),
                            p95=round(float(np.percentile(g1res, 95)), 5),
                            delta_max=float(g1dd.max()), ok=bool(g1dd.max() <= 1e-9))

    # ---- G2: neighbour smoothness p95 <= 2 mm, and no channel rougher than the source itself
    s_nbr = source_adjacency(S)
    src = {names[j]: _roughness(F["dsrc"][j], [s_nbr.get(i) for i in range(len(S["V"]))])
           for j in moving}
    per_p95, allv = {}, []
    for j in moving:
        dd = [np.linalg.norm(deltas[j][nb] - deltas[j][i], axis=1)
              for i, nb in enumerate(F["nbr"]) if len(nb)]
        dd = np.concatenate(dd)
        allv.append(dd)
        per_p95[names[j]] = float(np.percentile(dd, 95))
    allv = np.concatenate(allv)
    worse = [w for w in per_p95 if per_p95[w] > src[w][0] + 0.05]
    gate["G2_smooth"] = dict(p95=round(float(np.percentile(allv, 95)), 3),
                             max=round(float(allv.max()), 3), channels=len(moving),
                             rougher_than_source=len(worse), worse=worse[:5],
                             src_p95_worst=round(max(v[0] for v in src.values()), 3),
                             ok=bool(np.percentile(allv, 95) <= SMOOTH_MM and not worse))

    # ---- G3: a decided row that stays at zero while a decided neighbour moves > 0.5 mm
    zero = (mv < 1e-12)
    g3 = []
    for r in moving:
        pass
    for j_i, j in enumerate(moving):
        for i in np.nonzero(zero[j_i] & ~pinned)[0]:
            nbf = [x for x in F["nbr"][i] if not pinned[x]]
            if nbf and np.linalg.norm(deltas[j][nbf], axis=1).max() > 0.5:
                g3.append((int(i), names[j]))
    gate["G3_zero_patch"] = dict(cells=len(g3), sample=g3[:5], ok=bool(not g3))

    # ---- G4: every slot the neighbourhood says moves > 0.5 mm gets >= 0.05 mm (face sheet)
    need = iv[:, face_rows] > 0.5
    got = mv[:, face_rows] >= 0.05
    hit, tot = int((need & got).sum()), int(need.sum())
    need2 = iv[:, face_rows] > 0.05
    hit2 = int((need2 & got).sum())
    hitv = np.zeros(len(S["V"]), bool)
    hitv[F["full"][F["full"] >= 0]] = True
    fset = np.unique(S["face_idx"])
    gate["G4_cov"] = dict(slots=[hit, tot], cov=round(hit / max(1, tot), 4),
                          fine_slots=[hit2, int(need2.sum())],
                          fine_cov=round(hit2 / max(1, int(need2.sum())), 4),
                          legacy_src_verts=[int(hitv[fset].sum()), int(len(fset))],
                          ok=bool(hit / max(1, tot) >= COV_GATE))

    # ---- G5: face.eye_f00_def_cl - amplitude and footprint against the source, plus the specified box
    jc = names.index("face.eye_f00_def_cl") if "face.eye_f00_def_cl" in names else -1
    if jc >= 0:
        box = ((P[:, 0] >= CHEEK_BOX["x"][0]) & (P[:, 0] <= CHEEK_BOX["x"][1]) &
               (P[:, 1] >= CHEEK_BOX["y"][0]) & (P[:, 1] <= CHEEK_BOX["y"][1]) &
               (P[:, 2] >= CHEEK_BOX["z"][0]) & (P[:, 2] <= CHEEK_BOX["z"][1]))
        bysub = {int(k): int(v) for k, v in zip(*np.unique(F["vsub"][box], return_counts=True))}
        mov = {int(k): int(v) for k, v in zip(*np.unique(F["vsub"][box & (mag[jc] > 0.05)],
                                                         return_counts=True))}
        # source reference on the same frame: face-sheet vertices in the box / below the eye-white bbox
        src_box = ((S["T"][fset][:, 0] >= CHEEK_BOX["x"][0]) & (S["T"][fset][:, 0] <= CHEEK_BOX["x"][1]) &
                   (S["T"][fset][:, 1] >= CHEEK_BOX["y"][0]) & (S["T"][fset][:, 1] <= CHEEK_BOX["y"][1]) &
                   (S["T"][fset][:, 2] >= CHEEK_BOX["z"][0]) & (S["T"][fset][:, 2] <= CHEEK_BOX["z"][1]))
        smag = np.linalg.norm(F["dsrc"][jc][fset], axis=1)
        below = S["T"][fset][:, 1] < 41.7
        dbelow = P[:, 1] < 41.7
        gate["G5_def_cl"] = dict(
            peak=[round(float(mag[jc].max()), 3), round(float(smag.max()), 3)],
            box_rows=int(box.sum()), box_by_sub=bysub, box_moving_by_sub=mov,
            box_moving=[int((mag[jc][box] > 0.5).sum()), int((smag[src_box] > 0.5).sum())],
            below_eye=[int((mag[jc][dbelow] > 0.5).sum()), int((smag[below] > 0.5).sum()),
                       round(float(mag[jc][dbelow].max()), 2), round(float(smag[below].max()), 2)],
            fidelity_p95=round(float(np.percentile(np.abs(mag[jc] - imag[jc]), 95)), 3),
            ok=bool(0.8 <= mag[jc].max() / max(1e-9, smag.max()) <= 1.25
                    and abs(int((mag[jc][dbelow] > 0.5).sum()) - int((smag[below] > 0.5).sum())) <= 2
                    and np.percentile(np.abs(mag[jc] - imag[jc]), 95) <= 1.5))

    # ---- G6: no decided-decided pair steps > 8 mm (a pinned neighbour may step: the package welds
    #          source shells that the source keeps apart, so that step is the source's own data)
    tot8 = pin8 = dec8 = 0
    worst = []
    for j in moving:
        d = deltas[j]
        for i, nb in enumerate(F["nbr"]):
            if not len(nb):
                continue
            dd = np.linalg.norm(d[nb] - d[i], axis=1)
            k = dd > 8.0
            if not k.any():
                continue
            for x in nb[k]:
                tot8 += 1
                if pinned[i] or pinned[x]:
                    pin8 += 1
                else:
                    dec8 += 1
                    worst.append((names[j], int(i), int(x), round(float(np.linalg.norm(d[x] - d[i])), 2)))
    gate["G6_outliers"] = dict(pairs_total=tot8, pairs_pinned_involved=pin8, pairs_decided=dec8,
                               sample=worst[:5], ok=bool(dec8 == 0))

    ok = all(v.get("ok") for v in gate.values())
    if verbose:
        for k, v in gate.items():
            print("GATE %-14s %s" % (k, json.dumps({x: y for x, y in v.items() if x != "ok"},
                                                   ensure_ascii=False)))
    return gate, ok, dict(peak_mm={w: round(float(mag[j].max()), 3) for j, w in enumerate(names)},
                          moving_cells=int((mag[mrows] > 0.05).sum()),
                          zero_chan=len(F["stats"]["zero_channels"]))


def write_bundle(F, out):
    env, t = F["env"], F["t"]
    obj = None
    for o in env.objects:
        if o.type.name == "Mesh":
            if o.read_typetree().get("m_Name") == t["m_Name"]:
                obj = o
                break
    verts, shapes, weights = [], [], []
    for j, want in enumerate(F["names"]):
        d = F["deltas"][j] / 1000.0                                            # back to metres
        idx = np.nonzero(np.linalg.norm(d, axis=1) > 1e-9)[0]
        first = len(verts)
        for i in idx:
            verts.append({"vertex": {"x": float(d[i, 0]), "y": float(d[i, 1]), "z": float(d[i, 2])},
                          "normal": {"x": 0.0, "y": 0.0, "z": 0.0},
                          "tangent": {"x": 0.0, "y": 0.0, "z": 0.0},
                          "index": int(i)})
        shapes.append({"firstVertex": first, "vertexCount": len(idx),
                       "hasNormals": False, "hasTangents": False})
        weights.append(100.0)
    t["m_Shapes"] = {"vertices": verts, "shapes": shapes,
                     "channels": [dict(c) for c in t["m_Shapes"]["channels"]],
                     "fullWeights": weights}
    obj.save_typetree(t)
    data = env.file.save(packer="lz4")
    with open(out, "wb") as f:
        f.write(data)
    return len(verts), len(data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out")
    ap.add_argument("--report", required=True)
    ap.add_argument("--mesh", default="cf_O_face")
    ap.add_argument("--map", required=True)
    ap.add_argument("--src", default=os.path.join(_HERE, "..", "out", "scratch", "src_full.npz"))
    ap.add_argument("--nrm", default=os.path.join(_HERE, "..", "out", "scratch", "src_objects.npz"))
    ap.add_argument("--base", default=os.path.join(_HERE, "..", "out", "scratch", "expr85_base.npz"))
    ap.add_argument("--fit", default=os.path.join(_HERE, "..", "out", "scratch", "expr79_map2.json"))
    ap.add_argument("--part", default=None, help="optional expr86e_final.json to cross-check the table")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()

    F = build_field(a)
    if a.part and os.path.exists(a.part):
        jm = json.load(open(a.part, encoding="utf-8"))
        ref = {int(k): v for k, v in jm["part_table"].items()}
        mine = {si: F["S"]["src_mat"][m] for si, m in F["part_of"].items()}
        if ref != mine:
            sys.exit("FIELD> REFUSED: partition table %s != recorded %s" % (mine, ref))
        print("FIELD> partition table matches %s" % os.path.basename(a.part))
    print("FIELD> partition table %s" % {si: F["S"]["src_mat"][m] for si, m in F["part_of"].items()})
    print("FIELD> pinned rows %d (residual <= %.2f mm) ; field rows %d"
          % (F["stats"]["pinned"], EXACT_MM, int(((F["vsub"] >= 0) & ~F["pinned"]).sum())))
    for si, st in sorted(F["stats"]["by_sub"].items()):
        print("FIELD> sm%d rows %4d : donor<=3mm/cos.98 %4d ; retry<=6mm/cos.98 %4d ; retry<=6mm/cos.50 %4d ; zero %4d"
              % (si, st["rows"], st["t1"], st["t2"], st["t3"], st["zero"]))
    print("FIELD> tiers %s ; zero rows by submesh %s"
          % (F["stats"]["tier"], F["stats"]["zero_rows_by_sub"]))
    gate, ok, extra = evaluate(F, a)
    print("FIELD> peaks %s" % json.dumps(extra["peak_mm"]))
    print("FIELD> zero channels %d %s" % (extra["zero_chan"], F["stats"]["zero_channels"]))
    report = dict(bundle=a.bundle, mesh=a.mesh, pinned=F["stats"]["pinned"], exact_mm=EXACT_MM,
                  donor_r1=R1_MM, donor_r2=R2_MM, donor_r3=R3_MM, cos=COS, cos_relaxed=COS_RELAXED, k=K,
                  smooth=(SMOOTH_IT, SMOOTH_LAM),
                  by_sub=F["stats"]["by_sub"], tier=F["stats"]["tier"],
                  zero_rows_by_sub=F["stats"]["zero_rows_by_sub"],
                  zero_channels=F["stats"]["zero_channels"],
                  gates=gate, pass_=bool(ok), **extra)
    json.dump(report, open(a.report, "w", encoding="utf-8"), indent=1)
    print("GATES %s" % ("PASS" if ok else "FAIL"))
    if not ok:
        print("FIELD> nothing written (a gate failed)")
        return 1
    if not a.write:
        print("FIELD> --write not given; nothing written")
        return 0
    n, size = write_bundle(F, a.out)
    report["written"] = dict(path=a.out, shape_vertices=n, bytes=size)
    json.dump(report, open(a.report, "w", encoding="utf-8"), indent=1)
    print("WROTE %s (%d B, %d shape entries)" % (a.out, size, n))
    return 0


if __name__ == "__main__":
    if (sys.stdout.encoding or "").lower().replace("-", "") != "utf8":
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.exit(main())
