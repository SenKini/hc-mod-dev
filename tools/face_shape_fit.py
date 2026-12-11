# -*- coding: utf-8 -*-
"""Fit 花火's facial proportions onto the game head as per-bone shape-table deltas.

What is fitted (and why only this):
  * the eye opening ring (Eye01..06_s_L/R) — these six bones *are* the hole's control ring, so their
    world targets are unambiguous.  The hole keeps the game's width (that width is what the hitomi /
    eyelash meshes are built for) and takes the source's aspect + corner placement.
  * the chin (ChinTip_Base), the nose tip, the mouth ring (MouthBase_ty / Mouth_L/R), the brow
    (Mayu_ty) — all genuine surface landmarks on both rigs.

What is *not* fitted: the skull, the ears, the neck, the hair roots (`cf_J_FaceUp_ty` and up), and
anything whose depth would break the eye / mouth assemblies (delta z is 0 for the eye ring, damped
elsewhere).

Frames: head-local, x = right, y = up, z = forward, metres, origin = `p_cf_jm_head_00`.
Source mapping: p = (src.x, src.z - 1.2002, 0.0147 - src.y).  Similarity is fitted on the eye
opening width + centre:  target = 1.2803 * src - (0, 0.00741, ...)

usage:
  python tools/face_shape_fit.py --report
  python tools/face_shape_fit.py --out out/hc/fit/delta_hanabi.json --brow 0.3 --dz 0.5
"""
import argparse
import json
import os

import numpy as np

GAME_NPZ = "out/hc/game/head/head_mesh.npz"
GAME_BONES = "out/hc/game/head/bones.json"
SRC_NPZ = "out/hc/src/head_src.npz"
SRC_HEAD = np.array([0.0, 0.0147, 1.2002])

Z_CAP = 0.004          # never move a face bone more than 4 mm in depth
EYE_RING = ["Eye01_s", "Eye02_s", "Eye03_s", "Eye04_s", "Eye05_s", "Eye06_s"]


def mm(v):
    if np.isscalar(v):
        return round(float(v) * 1000, 2)
    return [round(float(x) * 1000, 2) for x in v]


def quat_mat(q):
    x, y, z, w = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def trs(loc, rot, scl):
    M = np.eye(4)
    M[:3, :3] = quat_mat(rot) @ np.diag(scl)
    M[:3, 3] = loc
    return M


def loops_of(T, nv):
    from collections import defaultdict
    cnt = defaultdict(int)
    for t in T:
        for k in range(3):
            a, b = int(t[k]), int(t[(k + 1) % 3])
            cnt[(min(a, b), max(a, b))] += 1
    adj = defaultdict(list)
    for (a, b), c in cnt.items():
        if c == 1:
            adj[a].append(b)
            adj[b].append(a)
    seen, out = set(), []
    for s in list(adj):
        if s in seen:
            continue
        cur, prev, lp = s, None, [s]
        seen.add(s)
        while True:
            nx = [x for x in adj[cur] if x != prev and x not in seen]
            if not nx:
                break
            prev, cur = cur, nx[0]
            seen.add(cur)
            lp.append(cur)
        out.append(lp)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--brow", type=float, default=0.0, help="brow y weight (0 = leave it alone)")
    ap.add_argument("--dz", type=float, default=0.5, help="depth weight for nose/chin (0..1)")
    a = ap.parse_args()
    os.makedirs("out/hc/fit", exist_ok=True)
    log = []

    def P(*s):
        print(*s)
        log.append(" ".join(str(x) for x in s))

    # ---------------------------------------------------------------- game rig
    g = np.load(GAME_NPZ, allow_pickle=True)
    B = json.load(open(GAME_BONES, encoding="utf-8"))
    bones = B["bones"]
    local = {n: (np.array(b["localPosition"], float), np.array(b["localRotation"], float),
                 np.array(b["localScale"], float)) for n, b in bones.items()}

    world = {}
    def solve(n):
        if n in world:
            return world[n]
        loc, rot, scl = local[n]
        p = bones[n]["parent"]
        world[n] = trs(loc, rot, scl) if p is None else solve(p) @ trs(loc, rot, scl)
        return world[n]
    for n in bones:
        solve(n)
    W0 = {n: world[n].copy() for n in bones}
    pos = {n: W0[n][:3, 3].copy() for n in bones}

    # ---------------------------------------------------------------- source
    s_ = np.load(SRC_NPZ, allow_pickle=True)
    Vs = s_["V"].astype(float)
    mats = [str(x) for x in s_["mats"]]
    vmat = s_["vmat"]
    Psrc = np.stack([Vs[:, 0], Vs[:, 2] - SRC_HEAD[2], SRC_HEAD[1] - Vs[:, 1]], axis=1)

    rim = {}
    for lp in loops_of(s_["T"], len(Vs)):
        if not (30 <= len(lp) <= 46):
            continue
        if (vmat[lp] == mats.index("脸")).mean() < 0.8:
            continue
        Q = Psrc[lp]
        c = Q.mean(0)
        sz = Q.max(0) - Q.min(0)
        if sz[0] < 0.06 and 0.008 < sz[1] < 0.035 and c[1] > 0.02:
            rim[c[0] > 0] = (c, sz, Q)
    for lp in loops_of(s_["T"], len(Vs)):
        if 6 <= len(lp) <= 60:
            Q = Psrc[lp]
            c = Q.mean(0)
            sz = Q.max(0) - Q.min(0)
            if abs(c[0]) < 0.004 and -0.002 < c[1] < 0.020 and 0.015 < sz[0] < 0.030 and sz[1] < 0.008:
                rim["mouth"] = (c, sz, Q)
    if "mouth" not in rim:
        raise SystemExit("mouth lip line loop not found")

    # source anatomy from the meshes
    face = np.nonzero(vmat == mats.index("脸"))[0]
    Pf = Psrc[face]
    sel = (np.abs(Pf[:, 0]) < 0.012) & (Pf[:, 1] > 0.010) & (Pf[:, 1] < 0.050)
    s_nose = Pf[sel][np.argmax(Pf[sel][:, 2])]
    sel = np.abs(Pf[:, 0]) < 0.010
    s_chin = Pf[sel][np.argmin(Pf[sel][:, 1])]
    brow_ids = np.nonzero(vmat == mats.index("眉毛"))[0]
    Pb = Psrc[brow_ids]
    # brows (not lashes): islands above the eye centre whose |x| > 25 mm
    s_brow = Pb[(np.abs(Pb[:, 0]) > 0.025) & (Pb[:, 1] > 0.048)]
    s_brow_c = s_brow.mean(0) if len(s_brow) else np.array([0.0, 0.060, 0.062])
    P("\n[src] eye hole  centre=%s  w=%.2f h=%.2f" %
      (mm(rim[True][0]), rim[True][1][0] * 1000, rim[True][1][1] * 1000))
    P("[src] mouth lip  centre=%s  w=%.2f h=%.2f" %
      (mm(rim["mouth"][0]), rim["mouth"][1][0] * 1000, rim["mouth"][1][1] * 1000))
    P("[src] nose tip=%s  chin=%s  brow centre=%s" % (mm(s_nose), mm(s_chin), mm(s_brow_c)))

    # game-side surface landmarks (bones are controls, these are the surfaces)
    Vg = g["V_cf_O_face"].astype(float)
    sel = (np.abs(Vg[:, 0]) < 0.010) & (Vg[:, 2] > 0.040)
    g_chin = Vg[sel][np.argmin(Vg[sel][:, 1])]
    sel = (np.abs(Vg[:, 0]) < 0.012) & (Vg[:, 1] > 0.015) & (Vg[:, 1] < 0.055)
    g_nose = Vg[sel][np.argmax(Vg[sel][:, 2])]
    lip = []
    for lp in loops_of(g["T_cf_O_face"], len(Vg)):
        if not (10 <= len(lp) <= 40):
            continue
        c = Vg[lp].mean(0)
        sz = Vg[lp].max(0) - Vg[lp].min(0)
        if 0.010 < abs(c[0]) < 0.020 and abs(c[1]) < 0.010 and sz[1] < 0.006 and sz[0] < 0.010:
            lip.append(c)
    g_lip = np.mean(lip, axis=0) if lip else np.array([0.0, -0.0014, 0.080])
    P("[game] surface  chin=%s  nose=%s  lip corner(y,z)=%s" % (mm(g_chin), mm(g_nose), mm(g_lip)))

    # ---------------------------------------------------------------- similarity
    ring_pos = {s: np.array([pos["cf_J_%s_%s" % (b, s)] for b in EYE_RING]) for s in "LR"}
    wg = np.mean([np.ptp(ring_pos[s][:, 0]) for s in "LR"])
    ws = np.mean([rim[b][1][0] for b in (True, False)])
    sc = wg / ws
    cg = np.mean([pos["cf_J_Eye_rz_" + s] for s in "LR"], axis=0)
    cs = np.mean([rim[b][0] for b in (True, False)], axis=0)
    t = np.array([cg[0] - sc * cs[0], cg[1] - sc * cs[1], 0.0])
    # depth offset anchored on the chin plane (both rigs keep the chin flush with the eye plane)
    t[2] = g_chin[2] - sc * s_chin[2]
    P("\n[fit] similarity  scale=%.4f  t=(%.2f, %.2f, %.2f) mm" % (sc, t[0] * 1000, t[1] * 1000, t[2] * 1000))
    P("[fit]   eye width %.2f -> %.2f mm; eye centre %s -> %s" % (ws * 1000, wg * 1000, mm(cs), mm(cg)))

    def T(p, dz_w=None):
        q = sc * np.asarray(p, float) + t
        if dz_w is not None:
            q[2] = p[2] + dz_w * (q[2] - p[2])
        return q

    # ---------------------------------------------------------------- targets
    targets = {}     # bone -> world position target
    for s in "LR":
        cS, szS, QS = rim[s == "R"]
        angS = np.arctan2(QS[:, 1] - cS[1], QS[:, 0] - cS[0])
        for i, b in enumerate(EYE_RING):
            cur = pos["cf_J_%s_%s" % (b, s)]
            ang = np.arctan2(cur[1] - pos["cf_J_Eye_rz_" + s][1], cur[0] - pos["cf_J_Eye_rz_" + s][0])
            j = int(np.argmin(np.abs(np.angle(np.exp(1j * (angS - ang))))))
            q = T(QS[j])
            q[2] = cur[2]                     # never move the eye assembly in depth
            targets["cf_J_%s_%s" % (b, s)] = q
    # chin / nose / mouth / brow.  These bones are *controls*, not surface points, so the target is
    # the bone moved by the surface displacement (that keeps the rig's own bone/surface offset).
    def moved(bone, cur_s, tgt_s, dz_w):
        cur = pos[bone]
        dy = tgt_s[1] - cur_s[1]
        dz = tgt_s[2] - cur_s[2]
        dz = float(np.clip(dz_w * dz, -Z_CAP, Z_CAP))
        return np.array([cur[0], cur[1] + dy, cur[2] + dz])

    m = T(rim["mouth"][0])
    targets["cf_J_MouthBase_ty"] = moved("cf_J_MouthBase_ty", g_lip, m, 0.0)
    targets["cf_J_ChinTip_Base"] = moved("cf_J_ChinTip_Base", g_chin, T(s_chin), a.dz)
    targets["cf_J_Nose_tip"] = moved("cf_J_Nose_tip", g_nose, T(s_nose), a.dz)
    if a.brow > 0:
        by = pos["cf_J_Mayu_ty"][1] + a.brow * (T(s_brow_c)[1] - pos["cf_J_Mayu_ty"][1])
        targets["cf_J_Mayu_ty"] = np.array([0.0, by, pos["cf_J_Mayu_ty"][2]])

    # ---------------------------------------------------------------- solve the chain
    delta = {}
    Wn = {}
    def solve_new(n):
        if n in Wn:
            return Wn[n]
        loc, rot, scl = local[n]
        p = bones[n]["parent"]
        Pw = np.eye(4) if p is None else solve_new(p)
        if n in targets:
            Lnew = np.eye(4)
            Lnew[:3, :3] = W0[n][:3, :3] if p is None else np.linalg.inv(Pw[:3, :3]) @ W0[n][:3, :3]
            Lnew[:3, 3] = (np.linalg.inv(Pw) @ np.append(targets[n], 1.0))[:3]
            dp = Lnew[:3, 3] - loc
            ds = np.array([np.linalg.norm(Lnew[:3, i]) / max(1e-9, np.linalg.norm(W0[n][:3, i]))
                           for i in range(3)])
            delta[n] = list(dp) + [0.0, 0.0, 0.0] + list(ds)
            Wn[n] = Pw @ Lnew
        else:
            Wn[n] = Pw @ trs(loc, rot, scl)
        return Wn[n]
    for n in bones:
        solve_new(n)

    P("\n[fit] delta (%d bones), dp in mm / parent frame:" % len(delta))
    for n in sorted(delta, key=lambda n: (bones[n]["parent"] or "", n)):
        d = delta[n]
        P("   %-22s dp=(%7.2f,%7.2f,%7.2f)  ds=(%.4f,%.4f,%.4f)"
          % (n, d[0] * 1000, d[1] * 1000, d[2] * 1000, d[6], d[7], d[8]))

    # predicted eye-opening box, from the new ring positions
    P("\n[fit] predicted eye opening (ring bones):")
    for s in "LR":
        rp = np.array([Wn["cf_J_%s_%s" % (b, s)][:3, 3] for b in EYE_RING])
        P("   %s  x=[%7.2f,%7.2f]  y=[%7.2f,%7.2f]  w=%.2f h=%.2f  centre=%s"
          % (s, rp[:, 0].min() * 1000, rp[:, 0].max() * 1000, rp[:, 1].min() * 1000,
             rp[:, 1].max() * 1000, np.ptp(rp[:, 0]) * 1000, np.ptp(rp[:, 1]) * 1000, mm(rp.mean(0))))

    if a.out:
        out = {"_comment": "花火 face fit; dp = parent-frame metres, dr degrees(unused), ds = scale mul"}
        for n, d in delta.items():
            out[n] = [round(x, 6) for x in d]
        json.dump(out, open(a.out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        P("\nwrote " + a.out)
    open("out/hc/fit/measure.txt", "w", encoding="utf-8").write("\n".join(log) + "\n")


if __name__ == "__main__":
    main()