# -*- coding: utf-8 -*-
"""Solve shapeValueFace[51] so the game's DEFAULT head takes the source face's shape.

Route: no mesh surgery. The stock cf_O_face is skinned by 42 bones whose local TRS come
from cf_anmShapeHead_00 sampled at the 51 slider values (tools/face_forward.py, validated
against the in-game probe). This script finds the slider vector whose skinned surface is
closest to the source face surface, under a fixed similarity alignment (the head keeps the
game's size so hair / attachments / neck still fit).

    python tools/face_param_fit.py --out out/hc/fit2
"""
import argparse
import json
import os
import numpy as np
from scipy.spatial import cKDTree
from scipy.optimize import least_squares

import face_forward as ff

ROOT = ff.ROOT


def p(*a):
    return os.path.join(ROOT, *a)


def load_source():
    d = np.load(p("out/hc/src/head_src.npz"), allow_pickle=True)
    mats = [str(m) for m in d["mats"]]
    vi = np.where(d["vmat"] == mats.index("脸"))[0]
    Vb = d["V"][vi] * 1000.0                      # Blender world, mm (x right, y back, z up)
    V = np.stack([Vb[:, 0], Vb[:, 2] - 1200.2, -Vb[:, 1] + 14.7], axis=1)   # head-local
    UV = d["UV"][vi]
    remap = -np.ones(len(d["V"]), dtype=np.int64); remap[vi] = np.arange(len(vi))
    T = remap[d["T"][d["TM"] == mats.index("脸")]]
    return V, T, UV, mats


class TriSoup:
    def __init__(self, V, T):
        self.V, self.T = V, T
        self.v0, self.v1, self.v2 = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
        self.e1, self.e2 = self.v1 - self.v0, self.v2 - self.v0
        self.tree = cKDTree(V)
        self.v2t = {}
        for ti, t in enumerate(T):
            for v in t:
                self.v2t.setdefault(int(v), []).append(ti)

    def nearest(self, P, k=6):
        _, cand = self.tree.query(P, k=k)
        best_d = np.full(len(P), np.inf); best_q = np.zeros((len(P), 3))
        for i in range(len(P)):
            ts = set()
            for v in cand[i]:
                ts.update(self.v2t.get(int(v), []))
            if not ts:
                continue
            ts = np.array(sorted(ts))
            q = self._proj(P[i], ts)
            d = np.linalg.norm(q - P[i], axis=1)
            j = int(np.argmin(d))
            best_d[i], best_q[i] = d[j], q[j]
        return best_d, best_q

    def _proj(self, p, ts):
        v0 = self.v0[ts]; e1 = self.e1[ts]; e2 = self.e2[ts]
        w = p - v0
        d11 = (e1 * e1).sum(1); d12 = (e1 * e2).sum(1); d22 = (e2 * e2).sum(1)
        d1 = (w * e1).sum(1); d2 = (w * e2).sum(1)
        den = d11 * d22 - d12 * d12; den[den == 0] = 1
        u = (d22 * d1 - d12 * d2) / den
        v = (d11 * d2 - d12 * d1) / den
        # clamp to triangle via barycentric region test
        ok = (u >= 0) & (v >= 0) & (u + v <= 1)
        q = v0 + u[:, None] * e1 + v[:, None] * e2
        # for outside points, project onto the three edges and take the best
        for a, b in ((self.v0[ts], self.v1[ts]), (self.v1[ts], self.v2[ts]), (self.v2[ts], self.v0[ts])):
            ab = b - a; L = (ab * ab).sum(1); L[L == 0] = 1
            t = np.clip(((p - a) * ab).sum(1) / L, 0, 1)
            pe = a + t[:, None] * ab
            de = np.linalg.norm(pe - p, axis=1)
            dq = np.linalg.norm(q - p, axis=1)
            take = (~ok) & (de < dq)
            q[take] = pe[take]
        return q


def similarity_fit(A, B):
    """Umeyama: find s,R,t mapping A -> B (both (n,3))."""
    ma, mb = A.mean(0), B.mean(0)
    X, Y = A - ma, B - mb
    cov = Y.T @ X / len(A)
    U, D, Vt = np.linalg.svd(cov)
    S = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[2, 2] = -1
    R = U @ S @ Vt
    var = (X * X).sum() / len(A)
    s = float(np.trace(np.diag(D) @ S) / var)
    t = mb - s * R @ ma
    return s, R, t


def region_weights(m, regions):
    w = np.ones(len(m.V))
    idx = {}
    for name, rec in regions.items():
        vids = rec.get("verts") or rec.get("vertices") or []
        idx[name] = np.array(vids, dtype=np.int64)
    for name in ("eye_rim_L", "eye_rim_R", "mouth_rim"):
        if name in idx and len(idx[name]):
            w[idx[name]] = 3.0
    for name in ("neck_split_L", "neck_split_R", "mouth_cavity_L", "mouth_cavity_R", "inner_slit_L", "inner_slit_R"):
        if name in idx and len(idx[name]):
            w[idx[name]] = 0.15
    return w, idx


def loop_pairs(P, gidx, Q, sidx, weight):
    """Correspond two closed rim loops by angle about their centroids (in the face plane)."""
    gc = P[gidx].mean(0); sc = Q[sidx].mean(0)
    ga = np.arctan2(P[gidx, 1] - gc[1], P[gidx, 0] - gc[0])
    sa = np.arctan2(Q[sidx, 1] - sc[1], Q[sidx, 0] - sc[0])
    pairs = []
    for i, a in zip(gidx, ga):
        j = int(np.argmin(np.abs(((sa - a + np.pi) % (2 * np.pi)) - np.pi)))
        pairs.append((i, Q[sidx[j]], weight))
    return pairs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="out/hc/fit2")
    ap.add_argument("--iters", type=int, default=5)
    ap.add_argument("--max-dist", type=float, default=18.0, help="mm correspondence cap")
    ap.add_argument("--align", choices=["icp", "landmark"], default="icp")
    args = ap.parse_args()
    out = p(args.out); os.makedirs(out, exist_ok=True)

    m = ff.FaceModel()
    regions = json.load(open(p("out/scratch/fitbase/stock_regions.json"), encoding="utf-8"))["loops"]
    grim = {r["class"]: np.array(r["verts"]) for r in regions}
    srloops = json.load(open(p("out/scratch/fitbase/src_regions.json"), encoding="utf-8"))["loops"]
    def sfind(n, cx):
        for r in srloops:
            if r["n"] == n and abs(r["centre"][0] - cx) < 1:
                return np.array(r["local_verts"])
    srim = {"eye_rim_L": sfind(38, -38.5), "eye_rim_R": sfind(38, 38.5), "lip_rim": sfind(40, 0)}
    w, ridx = region_weights(m, {r["class"]: r for r in regions})
    Vs, Ts, UVs, mats = load_source()
    soup = TriSoup(Vs, Ts)

    # face region the source actually covers (exclude skull / ears / neck / cavity)
    P0, _, _ = m.skin(m.base)
    face = (P0[:, 2] > 15) & (P0[:, 1] > -45) & (P0[:, 1] < 130) & (np.abs(P0[:, 0]) < 72)
    for cls in ("neck_split_L", "neck_split_R", "mouth_cavity_L", "mouth_cavity_R", "inner_slit_L", "inner_slit_R", "eye_socket_L", "eye_socket_R"):
        if cls in grim:
            face[grim[cls]] = False
    keep = face
    qidx = np.where(keep)[0]

    # ---- alignment: similarity ICP source -> game (head keeps game size) ----
    s, R, t = 1.2803, np.eye(3), np.array([0.0, -7.40, 2.83])
    sub = qidx[::2]
    for it in range(8):
        Pg = P0[sub]
        Ps = ((Pg - t) @ R) / s          # game -> source frame
        dd, qq = soup.nearest(Ps)
        good = dd < (25.0 / s)
        if good.sum() < 50:
            print("align iter %d  too few pairs (%d)" % (it, good.sum())); break
        src_pts, game_pts = qq[good], Pg[good]
        s, R, t = similarity_fit(src_pts, game_pts)
        err = np.linalg.norm((s * (R @ src_pts.T).T + t) - game_pts, axis=1)
        print("align iter %d  s=%.5f  t=%s  n=%d  rms=%.3fmm  Rdiag=%s" % (it, s, t.round(2), len(src_pts), np.sqrt((err ** 2).mean()), np.diag(R).round(4)))
    np.savez(p(out, "align.npz"), s=s, R=R, t=t)

    def src_to_game(X):
        return s * (R @ X.T).T + t

    # ---- correspondence + solve ----
    active = sorted({k for k in m.chan_slider.values()})
    x0 = m.base[active].copy()
    lo = np.zeros(len(active)); hi = np.ones(len(active))
    # keep overall head size sane: FaceUp_ty scale (3) / pos.y (2)
    for j, k in enumerate(active):
        if k == 3:
            lo[j], hi[j] = 0.50, 0.80
        if k == 2:
            lo[j], hi[j] = 0.30, 0.85

    v = m.base.copy()
    for outer in range(args.iters):
        P, _, _ = m.skin(v)
        Vsa = src_to_game(Vs)
        Ps = ((P[qidx] - t) @ R) / s
        dd, qq = soup.nearest(Ps)
        good = dd < (args.max_dist / s)
        use = list(qidx[good]); tgt = list(src_to_game(qq[good])); ww = list(w[qidx[good]])
        for side in ("L", "R"):
            for gi, q, wt in loop_pairs(P, grim["eye_rim_" + side], Vsa, srim["eye_rim_" + side], 4.0):
                use.append(gi); tgt.append(q); ww.append(wt)
        for gi, q, wt in loop_pairs(P, grim["mouth_rim"], Vsa, srim["lip_rim"], 1.5):
            use.append(gi); tgt.append(q); ww.append(wt)
        use = np.array(use); tgt = np.array(tgt); ww = np.array(ww)

        def resid(x):
            vv = m.base.copy(); vv[active] = x
            PP, _, _ = m.skin(vv)
            return ((PP[use] - tgt) * ww[:, None]).ravel()

        sol = least_squares(resid, x0, bounds=(lo, hi), method="trf", xtol=1e-10, ftol=1e-10, max_nfev=120)
        x0 = sol.x
        v = m.base.copy(); v[active] = sol.x
        P, _, _ = m.skin(v)
        res = np.linalg.norm(P[use] - tgt, axis=1)
        print("outer %d  n=%d  rms=%.3fmm  p90=%.3f  max=%.3f  cost=%.1f"
              % (outer, len(use), np.sqrt((res ** 2).mean()), np.percentile(res, 90), res.max(), sol.cost))

    values = {str(k): float(v[k]) for k in active if abs(v[k] - m.base[k]) > 1e-4}
    json.dump({"values": values, "active": active,
               "align": {"s": float(s), "R": R.tolist(), "t": t.tolist()}},
              open(p(out, "shape_values.json"), "w"), indent=1)
    np.savez(p(out, "fit.npz"), V=P, T=m.T, UV=m.UV, values=v, base=m.base)
    print("values:", json.dumps(values))
    print("wrote", p(out, "shape_values.json"))


if __name__ == "__main__":
    main()