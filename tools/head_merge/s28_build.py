# -*- coding: utf-8 -*-
# [archived] NECK ALIGNMENT build step (plan B): neck hole 16 -> 24 v, weights -> cf_s_Faceneck.
# inputs : skull/merged2.npz, neck/proposed.npz, neck/proposed_mesh.npz, neck/n7b_plan.json,
#          neck/n3_diag.npz
# output : neck/final_mesh.npz (3503 v / 5322 tri) + s28_build.json
# NOTE   : the neck/* planning intermediates come from n0..n8 (analysis chain, not archived);
#          see README for the regeneration recipe.
"""s28: build the final neck-repaired mesh arrays (no bundle write yet).

in : skull/merged2.npz (3495 v), neck/proposed.npz, neck/proposed_mesh.npz,
     neck/n7b_plan.json, neck/n3_diag.npz
out: neck/final_mesh.npz  (pos/nrm/tan/uv/widx/wval/T/SMP/bs_deltas + new-vert bookkeeping)
"""
import json
import os

import numpy as np
from scipy.spatial import cKDTree

ROOT = r"C:/Users/SenKini/文件/pi_workspace/game-mod-dev"
SK = os.path.join(ROOT, "out/scratch/kks_head/neck")
K = os.path.join(ROOT, "out/scratch/kks_head/skull")


def smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def main():
    m = np.load(os.path.join(K, "merged2.npz"), allow_pickle=True)
    pr = np.load(os.path.join(SK, "proposed.npz"), allow_pickle=True)
    pm = np.load(os.path.join(SK, "proposed_mesh.npz"), allow_pickle=True)
    d3 = np.load(os.path.join(SK, "n3_diag.npz"), allow_pickle=True)
    plan = json.load(open(os.path.join(SK, "n7b_plan.json"), encoding="utf-8"))

    P0 = m["pos"].astype(np.float64)
    T0 = m["T"].astype(np.int64)
    SMP0 = m["SMP"].astype(np.int64)
    N0, TG0, UV0 = m["nrm"].astype(np.float64), m["tan"].astype(np.float64), \
        m["uv"].astype(np.float64)
    WID, WVAL = m["widx"].astype(np.int64), m["wval"].astype(np.float64)
    BS = m["bs_deltas"].astype(np.float64)
    BN = [str(x) for x in m["bone_names"]]
    BSN = [str(x) for x in m["bs_names"]]
    TT = d3["T"]
    i_fs = BN.index("cf_s_Facescale")
    i_fn = BN.index("cf_s_Faceneck")

    pos = pm["pos"].astype(np.float64)
    T = pm["T"].astype(np.int64)
    NV = len(pos)
    nold = len(P0)
    print("in: %d v / %d tri -> out %d v / %d tri" % (nold, len(T0), NV, len(T)))

    # ---------------- which original triangles were split (to inherit the submesh)
    mid = d3["merged_ring_ids"]
    ins_list = [(int(mid[a]), int(mid[b]), [int(x) for x in v]) for (a, b, v) in plan["insert"]]
    split_tri, added_order = [], []
    Tl = [list(t) for t in T0]
    for (a, b, ins) in ins_list:
        if not ins:
            continue
        hit = [i for i, t in enumerate(Tl) if a in t and b in t]
        assert len(hit) == 1, (a, b, hit)
        split_tri.append(hit[0])
    print("split triangles %s -> submeshes %s" % (split_tri, SMP0[split_tri]))
    SMP = np.r_[SMP0, SMP0[split_tri]]

    # ---------------- new vertices: uv / normal / weight / morph
    ring_ids = pm["ring_ids"].astype(np.int64)
    added = pm["added"].astype(np.int64)
    assert len(added) == 8
    # recover the split edge (a,b) and the interpolation parameter for each new vert
    # (new vertices were appended in the same order as the insert table is walked)
    flat = []
    for (a, b, ins) in ins_list:
        for cvi in ins:
            flat.append((int(a), int(b), int(cvi)))
    assert len(flat) == len(added), (len(flat), len(added))
    tinfo = {}
    for k, (a, b, cvi) in enumerate(flat):
        A, B = pos[a], pos[b]
        ab = B - A
        p = pos[nold + k]
        t = float(np.clip((p - A) @ ab / max(ab @ ab, 1e-12), 0, 1))
        tinfo[nold + k] = (a, b, t, cvi)
    print("inserted collar verts in order: %s" % [f[2] for f in flat])
    uv = UV0.copy()
    tan = TG0.copy()
    bs = BS.copy()
    uvnew = np.zeros((NV, 2))
    uvnew[:nold] = UV0
    tannew = np.zeros((NV, 4))
    tannew[:nold] = TG0
    bsnew = np.zeros((len(BSN), NV, 3))
    bsnew[:, :nold] = BS
    for nv_i in range(len(added)):
        a, b, t, cvi = tinfo[nold + nv_i]
        uvnew[nold + nv_i] = UV0[a] * (1 - t) + UV0[b] * t
        tannew[nold + nv_i] = TG0[a] * (1 - t) + TG0[b] * t
        bsnew[:, nold + nv_i] = BS[:, a] * (1 - t) + BS[:, b] * t
    print("new verts: %s" % [(int(nold + k), tinfo[nold + k]) for k in range(len(added))])
    print("new uv range u %s v %s" % (np.round([uvnew[nold:, 0].min(), uvnew[nold:, 0].max()], 4),
                                      np.round([uvnew[nold:, 1].min(), uvnew[nold:, 1].max()], 4)))
    print("new morph delta max %.4f mm (copy of the split edge)" % (
        np.linalg.norm(bsnew[:, nold:, :], axis=2).max()))

    # ---------------- weights: ring -> cf_s_Faceneck, band smoothstep blend
    dtr = pr["dtr"].astype(np.float64)          # distance to the ORIGINAL 16-vert ring (mm)
    d_new, _ = cKDTree(pos[ring_ids]).query(pos)
    R = float(pr["R"])
    ringset = set(ring_ids.tolist()) | set((nold + np.arange(len(added))).tolist())
    widx = WID.copy()
    wval = WVAL.copy()
    # only verts whose current weight is pure cf_s_Facescale inside the band may be touched
    pure = np.zeros(len(P0), bool)
    for k in range(4):
        if k == 0:
            pure = (widx[:, 0] == i_fs) & (np.abs(wval[:, 0] - 1.0) < 1e-6)
        else:
            pure &= (wval[:, k] == 0)
    band = np.where((d_new[:nold] <= R + 1e-9) & (pos[:nold, 1] < 25.0))[0]
    band = band[pure[band]]
    print("band verts (d<=%.0f mm, y<25, pure Facescale): %d" % (R, len(band)))
    widx2 = np.zeros((NV, 4), np.int64)
    wval2 = np.zeros((NV, 4), np.float64)
    widx2[:nold], wval2[:nold] = widx, wval
    changed = 0
    for v in ringset:
        widx2[v, :2] = [i_fn, i_fs]
        wval2[v, :2] = [1.0, 0.0]
        changed += 1
    for v in band:
        w = float(smoothstep(1.0 - d_new[v] / R))
        if w <= 1e-6:
            continue
        widx2[v, :2] = [i_fn, i_fs]
        wval2[v, :2] = [w, 1.0 - w]
        changed += 1
    # new verts: same rule (they sit on the collar -> Faceneck 1.0)
    for v in range(nold, NV):
        widx2[v, :2] = [i_fn, i_fs]
        wval2[v, :2] = [1.0, 0.0]
    print("weights rewritten on %d verts ; wsum err %.2e ; max bone idx %d" % (
        changed, np.abs(wval2.sum(1) - 1).max(), widx2.max()))
    fn_share = np.where(widx2[:, 0] == i_fn, wval2[:, 0], 0.0)
    print("  cf_s_Faceneck 1.0 on %d verts ; w_fn>0.01 on %d ; max w_fn %.3f" % (
        int((fn_share > 0.999).sum()), int((fn_share > 0.01).sum()), fn_share.max()))

    # ---------------- normals: recompute in the affected area, then smooth
    ring_all = np.unique(np.r_[ring_ids, np.arange(nold, NV)])
    moved0 = np.where(np.linalg.norm(pos[:nold] - P0, axis=1) > 1e-6)[0]
    aff = np.unique(np.r_[ring_all, band, np.where(d_new <= R + 6.0)[0], moved0])
    e1 = pos[T[:, 1]] - pos[T[:, 0]]
    e2 = pos[T[:, 2]] - pos[T[:, 0]]
    fn = np.cross(e1, e2)
    area = 0.5 * np.linalg.norm(fn, axis=1)
    fn = fn / np.maximum(2 * area[:, None], 1e-12)
    acc = np.zeros((NV, 3))
    for k in range(3):
        np.add.at(acc, T[:, k], fn * area[:, None])
    nrm = N0.copy() if len(N0) == nold else np.zeros((nold, 3))
    nrm_new = np.zeros((NV, 3))
    nrm_new[:nold] = N0
    pre_aff = aff[aff < nold]
    nrm_new[pre_aff] = acc[pre_aff]
    nrm_new[nold:] = acc[nold:]
    ln = np.linalg.norm(nrm_new, axis=1, keepdims=True)
    nrm_new = nrm_new / np.where(ln < 1e-12, 1.0, ln)
    # one smoothing pass over the affected verts + their 1-ring
    nb = {}
    En = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    En = np.vstack([En, En[:, ::-1]])
    for a, b in En:
        nb.setdefault(int(a), []).append(int(b))
    touch = set(aff.tolist())
    for v in list(touch):
        touch.update(nb.get(int(v), []))
    pre = nrm_new.copy()
    for v in touch:
        ns = nb.get(int(v), [])
        if not ns:
            continue
        nrm_new[v] = 0.45 * pre[v] + 0.55 * pre[ns].mean(0)
    ln = np.linalg.norm(nrm_new, axis=1, keepdims=True)
    nrm_new = nrm_new / np.where(ln < 1e-12, 1.0, ln)
    ang = np.degrees(np.arccos(np.clip((N0[pre_aff] *
                                       nrm_new[pre_aff]).sum(1), -1, 1)))
    print("normals: %d recomputed+smooth (%d touched) ; vs old p50 %.1f deg p95 %.1f max %.1f" % (
        len(aff), len(touch), np.percentile(ang, 50), np.percentile(ang, 95), ang.max()))

    # ---------------- summary / seam check
    collar_head = d3["body_ring"] - TT
    dseam, _ = cKDTree(collar_head).query(pos[ring_all])
    dsc, _ = cKDTree(pos[ring_all]).query(collar_head)
    print("SEAM> new neck ring (%d v) vs collar loop (24 v): ring->collar p50 %.2f max "
          "%.4f mm ; collar->ring p50 %.4f max %.4f" % (
              len(ring_all), np.percentile(dseam, 50), dseam.max(),
              np.percentile(dsc, 50), dsc.max()))
    moved = np.linalg.norm(pos[:nold] - P0, axis=1)
    print("MOVE> %d verts moved >1e-6 ; max %.2f mm ; p50 %.2f ; p95 %.2f" % (
        (moved > 1e-6).sum(), moved.max(), np.percentile(moved[moved > 1e-6], 50),
        np.percentile(moved[moved > 1e-6], 95)))

    np.savez(os.path.join(SK, "final_mesh.npz"),
             pos=pos, nrm=nrm_new, tan=tannew, uv=uvnew, widx=widx2, wval=wval2,
             T=T, SMP=SMP, bs_deltas=bsnew, bone_names=np.array(BN, dtype=object),
             bs_names=np.array(BSN, dtype=object), ring_ids=ring_ids,
             ring_all=ring_all,
             added=added, added_edge=[tinfo[nold + k] for k in range(len(added))],
             affine=np.array(sorted(touch)), band=band, nold=nold)
    json.dump(dict(nold=int(nold), nverts=int(NV), ntris=int(len(T)),
                   split_tri=[int(x) for x in split_tri],
                   sub_counts=np.bincount(SMP).tolist(),
                   sub_counts_old=np.bincount(SMP0).tolist(),
                   seam_max=float(dseam.max()), collar_to_ring_max=float(dsc.max()),
                   moved=int((moved > 1e-6).sum()), move_max=float(moved.max()),
                   weights_rewritten=int(changed),
                   faceneck_full=int((fn_share > 0.999).sum()),
                   faceneck_any=int((fn_share > 0.01).sum()),
                   wsum_err=float(np.abs(wval2.sum(1) - 1).max()),
                   nrm_ang_p95=float(np.percentile(ang, 95)),
                   new_morph_max=float(np.linalg.norm(bsnew[:, nold:, :], axis=2).max()),
                   region=int(len(aff)), touched=int(len(touch)), R=R,
                   bone_faceneck=i_fn, bone_facescale=i_fs),
              open(os.path.join(SK, "s28_build.json"), "w", encoding="utf-8"), indent=1)
    print("\nsaved final_mesh.npz / s28_build.json")


if __name__ == "__main__":
    main()
