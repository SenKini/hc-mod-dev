# -*- coding: utf-8 -*-
"""head_part_fidelity.py - 分区源忠实门禁（有源对应的分区一律按源作者值判）

判据（每项都给数字 + PASS/REVIEW/HARD）：

1. 几何残差：逐分区 pos 到源分区表面的距离 p50/p95/max + 覆盖率（<= --residual-tol mm）
2. delta 源忠实：逐分区逐通道（通道 -> 源 key 权重表，默认读 tools/head_expr.py 的 CHANNELS）
   - 峰值比（包峰值 / 源峰值）
   - 非零集合一致（源动的行包必须动、源不动的行包必须不动）
   - 逐行差 max（源忠实判据 +-0.01 mm）
3. 附件副本：声明清空的网格（tooth / tang / canine / eyelash / eyelid 一类）
   **必须实测每帧 vertexCount 全 0 且 delta 池为空**（宣称 != 实测）
4. 分区 x 分区相交：逐状态与源自身基线比数（相似变换下相交数不变 = 强校验）；
   源本底非零（静置态可能本来就相交）按源值判
5. 相切深度分级：源基线为 0 而交付件新出现的相交对，逐对算"穿透深度"
   <= --depth-tol mm 记量化相切（只记录，不判缺陷）；> --depth-tol mm = HARD
6. 布局门禁：索引缓冲长度 / 顶点流 stride 总长 / 权重和 / 骨索引范围 /
   delta 池 index 范围与连续切段 / UV 有限 / 法线单位长度 / AABB 包住所有顶点

退出码：0 PASS / 1 HARD / 2 REVIEW / 3 输入错误

用法示例：
    python tools/head_part_fidelity.py --bundle <交付头包> --mesh cf_O_face \
        --src out/src/parts.json --rows rows.json --out out/report.json
"""
import argparse
import json
import os
import sys

import numpy as np

PASS, REVIEW, HARD = "PASS", "REVIEW", "HARD"
RANK = {PASS: 0, REVIEW: 1, HARD: 2}

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (HERE, os.path.join(HERE, "face")):
    if p not in sys.path:
        sys.path.insert(0, p)

# 通道 -> 源 key 权重表；默认取 tools/head_expr.py 的 CHANNELS
DEFAULT_STATES = {
    "rest": None,
    "def_op": "face.kuti_f00_def_op",
    "def_cl": "face.kuti_f00_def_cl",
    "vo_a": "face.kuti_f00_vo_a",
    "egao_op": "face.kuti_f00_egao_op",
    "egao_cl": "face.kuti_f00_egao_cl",
    "eye_def_cl": "face.eye_f00_def_cl",
    "winkL": "face.eye_f00_winkL",
    "winkR": "face.eye_f00_winkR",
}
DEFAULT_CLEARED = ["cf_O_tooth", "o_tango", "cf_O_canine", "cf_O_eyelash_up", "cf_O_eyelid"]


# --------------------------------------------------------------------------- helpers
def worst(*sev):
    return max(sev, key=lambda s: RANK[s])


def axis_matrix(spec):
    if not spec or spec == "identity":
        return np.eye(3)
    out = np.zeros((3, 3))
    for i, tok in enumerate([t.strip() for t in spec.split(",")]):
        tok = tok.replace(" ", "")
        neg = tok.startswith("neg")
        out[i, "xyz".index(tok[-1])] = -1.0 if neg else 1.0
    return out


def closest_point(p, tris):
    """distance from each point to the triangle soup + the owning triangle + barycentrics."""
    best = np.full(len(p), np.inf)
    bi = np.zeros(len(p), int)
    bw = np.zeros((len(p), 3))
    for k in range(len(tris)):
        p0, p1, p2 = tris[k]
        e0, e1 = p1 - p0, p2 - p0
        d00, d01, d11 = e0 @ e0, e0 @ e1, e1 @ e1
        den = d00 * d11 - d01 * d01
        if abs(den) < 1e-20:
            continue
        v = p - p0
        d20, d21 = v @ e0, v @ e1
        vv = (d11 * d20 - d01 * d21) / den
        ww = (d00 * d21 - d01 * d20) / den
        uu = 1.0 - vv - ww
        inside = (uu >= 0) & (vv >= 0) & (ww >= 0)
        q_in = p0[None, :] + np.outer(vv, e0) + np.outer(ww, e1)
        vv2, ww2 = np.clip(vv, 0, 1), np.clip(ww, 0, 1)
        ss = vv2 + ww2 + 1e-30
        vv2, ww2 = vv2 / ss, ww2 / ss
        q_out = p0[None, :] + np.outer(vv2, e0) + np.outer(ww2, e1)
        q = np.where(inside[:, None], q_in, q_out)
        d = np.linalg.norm(p - q, axis=1)
        upd = d < best
        if upd.any():
            best[upd] = d[upd]
            bi[upd] = k
            bw[upd] = np.stack([1 - vv2 - ww2, vv2, ww2], axis=1)[upd]
    return best, bi, bw


def seg_tri_hit(p0, p1, V0, V1, V2, eps=1e-9):
    d = p1 - p0
    e1 = V1 - V0
    e2 = V2 - V0
    h = np.cross(d[None, :], e2)
    a = (e1 * h).sum(1)
    f = np.where(np.abs(a) > eps, 1.0 / np.where(np.abs(a) > eps, a, 1.0), 0.0)
    s = p0[None, :] - V0
    u = f * (s * h).sum(1)
    q = np.cross(s, e1)
    v = f * (d[None, :] * q).sum(1)
    t = f * (e2 * q).sum(1)
    return (np.abs(a) > eps) & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > eps) & (t < 1 - eps)


def tri_tri_pairs(A, B):
    """triangle-triangle intersection pairs; AABB pruned, edge-vs-triangle both ways."""
    if len(A) == 0 or len(B) == 0:
        return []
    BA0, BA1, BA2 = B.min(1), B.max(1), None
    B0, B1, B2 = B[:, 0], B[:, 1], B[:, 2]
    hits = []
    for i, a in enumerate(A):
        lo, hi = a.min(0), a.max(0)
        near = np.nonzero((BA0 <= hi + 1e-9).all(1) & (BA1 >= lo - 1e-9).all(1))[0]
        if len(near) == 0:
            continue
        b0, b1, b2 = B0[near], B1[near], B2[near]
        hit = np.zeros(len(near), bool)
        for e in range(3):
            hit |= seg_tri_hit(a[e], a[(e + 1) % 3], b0, b1, b2)
        e1 = a[1] - a[0]
        e2 = a[2] - a[0]
        for e in range(3):
            p0, p1 = B0[near][:, e], B1[near][:, e] if e < 2 else B0[near][:, 0]
            p0 = B[near][:, e]
            p1 = B[near][:, (e + 1) % 3]
            d = p1 - p0
            h = np.cross(d, e2[None, :])
            aa = (e1[None, :] * h).sum(1)
            f = np.where(np.abs(aa) > 1e-9, 1.0 / np.where(np.abs(aa) > 1e-9, aa, 1.0), 0.0)
            s = p0 - a[0][None, :]
            u = f * (s * h).sum(1)
            q = np.cross(s, e1[None, :])
            v = f * (d * q).sum(1)
            t = f * (e2[None, :] * q).sum(1)
            hit |= (np.abs(aa) > 1e-9) & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9) & (t < 1 - 1e-9)
        hits.extend((i, int(j)) for j in near[hit])
    return hits


def pair_depth(A, B, center):
    """how far A pokes *through* B (mm): largest positive signed distance of an A vertex to B's plane,
    B normal oriented away from the head centre and the projection inside B.  float32 quantisation at a
    tangent contact shows up as ~1e-2 mm, a real intrusion as >=0.05 mm."""
    n = np.cross(B[1] - B[0], B[2] - B[0])
    ln = np.linalg.norm(n)
    if ln < 1e-18:
        return 0.0
    n = n / ln
    if (B.mean(0) - center) @ n < 0:
        n = -n
    best = 0.0
    for v in A:
        sd = float((v - B[0]) @ n)
        if sd <= 0:
            continue
        p = v - sd * n
        v0, v1, v2 = B[1] - B[0], B[2] - B[0], p - B[0]
        d00, d01, d11 = v0 @ v0, v0 @ v1, v1 @ v1
        d20, d21 = v2 @ v0, v2 @ v1
        den = d00 * d11 - d01 * d01
        if abs(den) < 1e-18:
            continue
        vv = (d11 * d20 - d01 * d21) / den
        ww = (d00 * d21 - d01 * d20) / den
        if vv >= -1e-9 and ww >= -1e-9 and vv + ww <= 1 + 1e-9:
            best = max(best, sd)
    return best * 1000


# --------------------------------------------------------------------------- source side
class Source(object):
    def __init__(self, json_path, deltas_path=None, channels=None):
        doc = json.load(open(json_path, encoding="utf-8"))
        self.doc = doc
        self.parts = doc["partitions"]
        tf = doc.get("transform", {})
        self.s = float(tf.get("s", 1.0))
        self.T = np.array(tf.get("T", [0.0, 0.0, 0.0]), dtype=np.float64)
        self.A = axis_matrix(tf.get("axis_map", "identity"))
        # 导出时已经换到交付空间的（applied=true）不再重算；raw 导出则由本工具代换
        self.apply = not bool(tf.get("applied", False))
        self.pos = {k: (self.to_space(np.asarray(v["pos"], dtype=np.float64)) if self.apply
                        else np.asarray(v["pos"], dtype=np.float64))
                    for k, v in self.parts.items()}
        self.tris = {k: np.asarray(v["tris"], dtype=np.int64).reshape(-1, 3)
                     for k, v in self.parts.items()}
        # UV 是身份标识（不受坐标轴变换影响），用于混合分区的 UV 精确对应
        self.uv = {k: np.asarray(v["uv"], dtype=np.float32).reshape(-1, 2)
                   for k, v in self.parts.items() if v.get("uv")}
        self.names = sorted(self.parts)
        if deltas_path is None:
            cand = os.path.splitext(json_path)[0] + "_deltas.npz"
            deltas_path = cand if os.path.exists(cand) else doc.get("deltas", {}).get("file")
        self.deltas_path = deltas_path
        self._npz = np.load(deltas_path, allow_pickle=True) if deltas_path and \
            os.path.exists(str(deltas_path)) else None
        self.channels = channels

    def to_space(self, P):
        return self.s * (P @ self.A.T) + self.T

    def to_space_delta(self, D):
        return self.s * (D @ self.A.T)

    def has_deltas(self):
        return self._npz is not None

    def keys(self):
        return list(self._npz["key_names"]) if self._npz is not None else []

    def delta(self, part, key):
        return self._npz["%s__%s" % (part, key)].astype(np.float64)

    def composite(self, part, ch):
        """author composite for channel `ch` over partition `part` (bundle space, metres)."""
        n = len(self.pos[part])
        acc = np.zeros((n, 3))
        if self._npz is None or not self.channels:
            return acc
        for key, w in self.channels.get(ch, []):
            k2 = "%s__%s" % (part, key)
            if k2 in self._npz.files:
                acc += float(w) * self._npz[k2].astype(np.float64)
        return self.to_space_delta(acc) if self.apply else acc

# --------------------------------------------------------------------------- checks
class Checker(object):
    def __init__(self, args):
        self.args = args
        self.rep = {"bundle": args.bundle, "mesh": args.mesh, "src": args.src,                    "tolerances": {"residual_mm": args.residual_tol, "delta_mm": args.delta_tol,
                                   "depth_mm": args.depth_tol},
                    "checks": {}, "hard": [], "review": [], "notes": []}
        self.fm = None
        self._cand = {}

    def add(self, key, sev, items, note=None):
        self.rep["checks"][key] = {"severity": sev, "items": items}
        if note:
            self.rep["checks"][key]["note"] = note
        if sev == HARD:
            self.rep["hard"].append(key)
        elif sev == REVIEW:
            self.rep["review"].append(key)
        return sev

    # ---------------- load
    def load(self):
        from meshio import FaceMesh
        self.fm = FaceMesh(self.args.bundle, self.args.mesh)
        self.src = Source(self.args.src, self.args.src_deltas, self.channels)
        self.ch_names = [c[0] for c in self.fm.channels]
        self.ch_frame = dict(self.fm.channels)
        self.rows_spec = {}
        self.pairs = []
        self.cleared = list(DEFAULT_CLEARED)
        if self.args.rows:
            js = json.load(open(self.args.rows, encoding="utf-8"))
            for p in js.get("partitions", []):
                self.rows_spec[int(p["sub"])] = p
            self.pairs = js.get("intersection_pairs", [])
            if "declare_cleared" in js:
                self.cleared = js["declare_cleared"]
        self.sub_rows = {}
        for sub, (a, n) in enumerate(self.fm.sub_ranges):
            if n == 0:
                continue
            rows = np.unique(self.fm.index[a:a + n])
            spec = self.rows_spec.get(sub, {})
            if spec.get("rows"):
                keep = np.concatenate([np.arange(x, y) for x, y in spec["rows"]])
                rows = np.intersect1d(rows, keep)
            self.sub_rows[sub] = rows
        if not self.rows_spec:
            self.automatch()

    def automatch(self):
        """no --rows: pick, per submesh, the source partition with the smallest median surface distance."""
        self.rep["auto_match"] = {}
        for sub, rows in self.sub_rows.items():
            P = self.fm.pos[rows]
            best = None
            for nm in self.src.names:
                d, _, _ = closest_point(P, self.src.pos[nm][self.src.tris[nm]])
                p50 = float(np.median(d) * 1000)
                if best is None or p50 < best[1]:
                    best = (nm, p50)
            self.rows_spec[sub] = {"sub": sub, "source": [best[0]], "auto": True}
            self.rep["auto_match"][sub] = {"source": best[0], "p50_mm": best[1]}

    def src_list(self, sub):
        return self.rows_spec.get(sub, {}).get("source", [])

    def src_union(self, sub):
        names = self.src_list(sub)
        P = np.vstack([self.src.pos[n] for n in names])
        off = 0
        T = []
        own = []
        loc = []
        for n in names:
            t = self.src.tris[n] + off
            T.append(t)
            own.append(np.full(len(self.src.pos[n]), n))
            loc.append(np.arange(len(self.src.pos[n])))
            off += len(self.src.pos[n])
        return P, np.vstack(T), np.concatenate(own), np.concatenate(loc)

    # ---------------- 1. geometry
    def check_geometry(self):
        tol = self.args.residual_tol
        out = {}
        sev = PASS
        for sub, rows in sorted(self.sub_rows.items()):
            spec = self.rows_spec.get(sub, {})
            if not self.src_list(sub):
                continue
            if spec.get("geometry_gate", "gate") == "info":
                gsev = PASS
            else:
                gsev = None
            P = self.fm.pos[rows]
            SP, ST, own, loc = self.src_union(sub)
            d_surf, tri, _ = closest_point(P, SP[ST])
            _, _, dmin, _, _, _, _, _ = self.cand_window(sub)
            ctol = spec.get("corr_tol_mm", self.args.nosource_tol)
            have = np.isfinite(dmin) & (dmin <= ctol / 1000.0)
            # 源侧退化三角形（面积 0）上的顶点：表面距离无意义，用顶点距离兑底
            deg = np.abs(np.cross(SP[ST[:, 1]] - SP[ST[:, 0]],
                                  SP[ST[:, 2]] - SP[ST[:, 0]])).sum(1) < 1e-12
            d_geo = np.minimum(d_surf, dmin)
            cov = float((d_geo <= tol / 1000.0).mean())
            cov_src = float((d_geo[have] <= tol / 1000.0).mean()) if have.any() else 0.0
            ref = d_geo[have] if have.any() else d_geo
            per = {}
            for nm in self.src_list(sub):
                m = own[ST[tri, 0]] == nm
                if m.any():
                    per[nm] = {"rows": int(m.sum()),
                               "p50": round(float(np.median(d_geo[m]) * 1000), 4),
                               "p95": round(float(np.percentile(d_geo[m], 95) * 1000), 4),
                               "max": round(float(d_geo[m].max() * 1000), 4)}
            if gsev is None:
                if float(np.median(ref) * 1000) > tol:
                    gsev = HARD
                elif float(np.percentile(ref, 95) * 1000) > tol:
                    gsev = REVIEW
                elif cov_src < 0.99:
                    gsev = REVIEW
                else:
                    gsev = PASS
            sev = worst(sev, gsev)
            out[sub] = {"source": self.src_list(sub), "rows": int(len(rows)),
                        "rows_with_source": int(have.sum()),
                        "rows_without_source": int((~have).sum()),
                        "correspondence": "geometric nearest (source vertex <= %.3f mm)" % ctol,
                        "corr_dist_p50_mm": round(float(np.median(dmin[have]) * 1000), 4)
                        if have.any() else None,
                        "corr_dist_max_mm": round(float(dmin[have].max() * 1000), 4)
                        if have.any() else None,
                        "coverage_le_tol": round(cov, 4),
                        "coverage_le_tol_over_rows_with_source": round(cov_src, 4),
                        "p50_mm": round(float(np.median(ref) * 1000), 4),
                        "p95_mm": round(float(np.percentile(ref, 95) * 1000), 4),
                        "max_mm": round(float(ref.max() * 1000), 4),
                        "surface_p95_mm": round(float(np.percentile(d_surf, 95) * 1000), 4),
                        "source_degenerate_tris": int(deg.sum()),
                        "gate": spec.get("geometry_gate", "gate"),
                        "note": spec.get("geometry_note"),
                        "per_source": per, "severity": gsev}
        return self.add("geometry", sev, out)

    def cand_window(self, sub):
        """每行可接受的源对应点集合 = 几何重合窗口 ∪ UV 精确匹配窗口。

        源模型常带重合重复点（同一位置多行，delta 可以不同）。几何上只要求「与该行几何重合的
        某个源顶点上的 delta 与包内一致」——窗口宽度 = 该行到最近源顶点的距离 + --twin-tol。

        混合分区（一个 submesh 里拼了几块源分区，例如脸+皮肤+库存边缘环）会出现另一种情况：
        行的位置落在源三角内部而不是顶点上（>0.05 mm），这时几何窗口找不到作者对应的点，
        而 UV 是精确相等的。所以再并上「UV 精确相等且位置在 --uv-win 内」的候选。
        源 UV 在左右对称处是重复的（镜像岛），因此 UV 候选还要求位置不能太远；过远的
        精确 UV 候选只记账（uv_far_rows），不参与判定。
        """
        if sub in self._cand:
            return self._cand[sub]
        rows = self.sub_rows[sub]
        names = self.src_list(sub)
        SP, sname, sloc = self.src_union_flat(sub)
        P = self.fm.pos[rows]
        twin = self.args.twin_tol / 1000.0
        dmin = np.full(len(rows), np.inf)
        D = np.empty((len(rows), len(SP)))
        step = 256
        for s in range(0, len(rows), step):
            blk = P[s:s + step]
            D[s:s + step] = np.linalg.norm(blk[:, None, :] - SP[None, :, :], axis=2)
        dmin = D.min(1) if len(SP) else dmin
        win = dmin + twin
        # UV 距离矩阵（float32 精确相等，与分类器同一阈值）
        SU, DU = None, None
        if self.args.uv_tol > 0 and all(n in self.src.uv for n in names):
            SU = np.vstack([self.src.uv[n] for n in names])
            PU = self.fm.lay.read(self.fm.buf, 4)[rows].astype(np.float32).reshape(-1, 2)
            DU = np.abs(PU[:, None, :] - SU[None, :, :]).max(2)
        lists, mby = [], []
        amb = 0
        far = 0
        for i in range(len(rows)):
            geo = np.nonzero(D[i] <= win[i])[0]
            uvc = np.nonzero((DU[i] <= self.args.uv_tol) &
                             (D[i] <= self.args.uv_win / 1000.0))[0] if DU is not None \
                else np.zeros(0, int)
            if DU is not None and len(uvc) == 0 and (DU[i] <= self.args.uv_tol).any():
                far += 1
            cand = np.union1d(geo, uvc)
            if len(cand) > self.args.max_cand:
                cand = cand[np.argsort(D[i, cand])[:self.args.max_cand]]
            lists.append(cand)
            in_geo = np.isin(cand, geo).any()
            in_uv = np.isin(cand, uvc).any()
            mby.append("both" if in_geo and in_uv else "uv" if in_uv else
                       "geo" if in_geo else "none")
            if len(cand) > 1:
                amb += 1
        self._cand[sub] = (rows, lists, dmin, sname, sloc, amb, mby, far)
        return self._cand[sub]

    def src_union_flat(self, sub):
        names = self.src_list(sub)
        if not names:
            return np.zeros((0, 3)), np.zeros(0, object), np.zeros(0, int)
        P = np.vstack([self.src.pos[n] for n in names])
        sname = np.empty(len(P), object)
        sloc = np.zeros(len(P), int)
        off = 0
        for n in names:
            m = len(self.src.pos[n])
            sname[off:off + m] = n
            sloc[off:off + m] = np.arange(m)
            off += m
        return P, sname, sloc

    # ---------------- 2. delta fidelity
    def check_delta(self, states):
        tol = self.args.delta_tol
        out = {}
        sev = PASS
        if not self.src.has_deltas():
            return self.add("delta", REVIEW,
                            {"note": "no source delta npz next to --src; delta fidelity not checkable"})
        for sub, rows in sorted(self.sub_rows.items()):
            names = self.src_list(sub)
            if not names:
                continue
            rows, lists, dmin, sname, sloc, amb, mby, far = self.cand_window(sub)
            ctol = self.rows_spec.get(sub, {}).get("corr_tol_mm", self.args.nosource_tol)
            has_src = np.isfinite(dmin) & (dmin <= ctol / 1000.0)
            nk = max(1, max(len(c) for c in lists)) if lists else 1
            nm_by = {k: mby.count(k) for k in ("both", "uv", "geo", "none")}
            rec = {"source": names, "rows": int(len(rows)),
                   "correspondence": "geometric+twin window (<= nearest+%.3f mm) | UV exact "
                                     "(<= %.0e) with position within %.2f mm"
                   % (self.args.twin_tol, self.args.uv_tol, self.args.uv_win),
                   "rows_ambiguous_twin": int(amb),
                   "rows_match_both": nm_by["both"], "rows_match_uv_only": nm_by["uv"],
                   "rows_match_geo_only": nm_by["geo"], "rows_match_none": nm_by["none"],
                   "rows_uv_far_only": int(far),
                   "corr_dist_p50_mm": round(float(np.median(dmin[has_src]) * 1000), 4)
                   if has_src.any() else None,
                   "corr_dist_max_mm": round(float(dmin[has_src].max() * 1000), 4)
                   if has_src.any() else None,
                   "rows_with_source": int(has_src.sum()),
                   "rows_without_source": int((~has_src).sum()),
                   "corr_tol_mm": ctol,
                   "channels": {}, "n_channels_source_moves": 0,
                   "gate": self.rows_spec.get(sub, {}).get("delta_gate", "gate"),
                   "severity": PASS}
            worst_diff = 0.0
            bad = []
            twin_spread = 0.0
            for ci, chn in enumerate(self.ch_names):
                if chn not in (self.src.channels or {}):
                    continue
                # per-partition composites for this channel
                comp = {nm: self.src.composite(nm, chn) for nm in names}
                got = self.fm.deltas[self.fm.channels[ci][1]][rows]
                ng = np.linalg.norm(got, axis=1)
                best = np.full(len(rows), np.inf)
                best_src = np.zeros((len(rows), 3))
                for i, cand in enumerate(lists):
                    if len(cand) == 0:
                        continue
                    vs = np.stack([comp[sname[j]][sloc[j]] for j in cand])
                    ns = np.linalg.norm(vs, axis=1)
                    d = np.linalg.norm(vs - got[i], axis=1)
                    k = int(d.argmin())
                    best[i] = d[k]
                    best_src[i] = vs[k]
                    if len(ns) > 1:
                        twin_spread = max(twin_spread, float(ns.max() - ns.min()))
                picking = has_src & np.isfinite(best)
                if not picking.any():
                    continue
                src_peak = float(np.linalg.norm(best_src[picking], axis=1).max() * 1000)
                pkg_peak = float(ng[picking].max() * 1000)
                if src_peak < 1e-6 and pkg_peak < 1e-6:
                    continue
                diff = float(best[picking].max() * 1000)
                ns_b = np.linalg.norm(best_src[picking], axis=1)
                ng_b = ng[picking]
                eps = tol / 1000.0
                set_equal = bool(((ns_b > eps) == (ng_b > eps)).all())
                peak_ok = abs(pkg_peak - src_peak) <= tol
                row_ok = diff <= tol
                if src_peak >= 1e-6:
                    rec["n_channels_source_moves"] += 1
                worst_diff = max(worst_diff, diff)
                rec["channels"][chn] = {"src_peak_mm": round(src_peak, 5),
                                        "pkg_peak_mm": round(pkg_peak, 5),
                                        "peak_ratio": round(pkg_peak / src_peak, 4) if src_peak > 1e-9 else None,
                                        "set_equal": set_equal, "peak_ok": peak_ok,
                                        "row_diff_max_mm": round(diff, 5), "row_ok": row_ok}
                if not (set_equal and peak_ok and row_ok):
                    bad.append(chn)
            rec["worst_row_diff_mm"] = round(worst_diff, 5)
            rec["twin_peak_spread_mm"] = round(twin_spread, 5)
            if bad:
                rec["channels_failed"] = bad
                rec["severity"] = REVIEW if rec["gate"] == "info" else HARD
            sev = worst(sev, rec["severity"])
            out[sub] = rec
        return self.add("delta", sev, out)

    # ---------------- 3. attachment copies
    def check_attachments(self):
        import UnityPy
        env = UnityPy.load(self.args.bundle)
        found = {}
        for o in env.objects:
            if o.type.name != "Mesh":
                continue
            t = o.read_typetree()
            nm = t.get("m_Name")
            if nm not in self.cleared:
                continue
            vc = [int(fr["vertexCount"]) for fr in t["m_Shapes"]["shapes"]]
            found[nm] = {"frames": len(vc), "frame_vertex_counts": vc,
                         "non_zero_frames": sum(1 for x in vc if x > 0),
                         "pool_entries": len(t["m_Shapes"]["vertices"]),
                         "cleared": all(x == 0 for x in vc) and
                         len(t["m_Shapes"]["vertices"]) == 0}
        sev = PASS
        missing = [n for n in self.cleared if n not in found]
        if missing:
            sev = REVIEW
        if any(not v["cleared"] for v in found.values()):
            sev = HARD
        return self.add("attachments", sev,
                        {"declared_cleared": self.cleared, "measured": found, "missing": missing})

    # ---------------- 4/5. intersections + depth
    def state_delta(self, sub, state):
        chn = self.args.state_map.get(state)
        rows = self.sub_rows[sub]
        if chn is None or chn not in self.ch_names:
            return np.zeros((len(rows), 3))
        ci = self.ch_names.index(chn)
        return self.fm.deltas[self.fm.channels[ci][1]][rows]

    def src_state_delta(self, part, state):
        chn = self.args.state_map.get(state)
        if chn is None:
            return np.zeros((len(self.src.pos[part]), 3))
        return self.src.composite(part, chn)

    def partition_geom(self, sub, state, side):
        """triangle soup of a partition in one state; side = 'cand' | 'src'."""
        rows = self.sub_rows[sub]
        names = self.src_list(sub)
        if side == "cand":
            rmap = {int(r): i for i, r in enumerate(rows)}
            a, n = self.fm.sub_ranges[sub]
            tri = self.fm.index[a:a + n]
            keep = np.array([[int(v) in rmap for v in t] for t in tri]).all(1) \
                if len(tri) else np.zeros(0, bool)
            tri = tri[keep]
            if len(tri) == 0:
                return np.zeros((0, 3, 3)), rows
            P = self.fm.pos[rows] + self.state_delta(sub, state)
            idx = np.vectorize(lambda v: rmap[int(v)])(tri)
            return P[idx], rows
        # source side: use the source connectivity of the mapped partitions
        Ps = []
        Ts = []
        off = 0
        for nm in names:
            P = self.src.pos[nm] + self.src_state_delta(nm, state)
            Ps.append(P)
            Ts.append(self.src.tris[nm] + off)
            off += len(P)
        if not Ps:
            return np.zeros((0, 3, 3)), np.zeros(0, int)
        P = np.vstack(Ps)
        return P[np.vstack(Ts)], np.arange(len(P))

    def check_intersections(self, pairs):
        center = self.fm.pos.mean(0)
        dptol = self.args.depth_tol
        out = []
        sev = PASS
        for pr in pairs:
            a, b = int(pr["a"]), int(pr["b"])
            radius = float(pr.get("radius_mm", 0) or 0) / 1000.0
            states = pr.get("states") or self.args.states
            rec = {"a": a, "b": b, "radius_mm": pr.get("radius_mm", 0), "states": [],
                   "severity": PASS}
            for st in states:
                TA, rowsA = self.partition_geom(a, st, "cand")
                TB, rowsB = self.partition_geom(b, st, "cand")
                SA, _ = self.partition_geom(a, st, "src")
                SB, _ = self.partition_geom(b, st, "src")
                if radius > 0:
                    if len(TB) and len(rowsA):
                        pa = self.fm.pos[rowsA] + self.state_delta(a, st)
                        near = np.linalg.norm(TB.mean(1)[:, None, :] - pa[None, :, :],
                                              axis=2).min(1) <= radius
                        TB = TB[near]
                    if len(SB) and len(SA):
                        pa_s = np.unique(SA.reshape(-1, 3), axis=0)
                        near = np.linalg.norm(SB.mean(1)[:, None, :] - pa_s[None, :, :],
                                              axis=2).min(1) <= radius
                        SB = SB[near]
                cp = tri_tri_pairs(TA, TB)
                sp = tri_tri_pairs(SA, SB)
                depths = np.array([pair_depth(TA[i], TB[j], center) for i, j in cp]) \
                    if cp else np.zeros(0)
                sdepths = np.array([pair_depth(SA[i], SB[j], center) for i, j in sp]) \
                    if sp else np.zeros(0)
                n_quant = int((depths <= dptol).sum())
                n_intr = int((depths > dptol).sum())
                st_rec = {"state": st, "cand_pairs": len(cp), "source_pairs": len(sp),
                          "equal": len(cp) == len(sp),
                          "quantisation_tangency": n_quant, "real_intrusion": n_intr,
                          "max_depth_mm": round(float(depths.max()), 6) if len(depths) else 0.0,
                          "source_quantisation_tangency": int((sdepths <= dptol).sum()),
                          "source_real_intrusion": int((sdepths > dptol).sum()),
                          "source_max_depth_mm": round(float(sdepths.max()), 6)
                          if len(sdepths) else 0.0}
                if len(cp) != len(sp):
                    if len(sp) == 0 and n_intr == 0:
                        st_rec["verdict"] = "quantisation tangency (recorded, not a defect)"
                    elif pr.get("gate", "gate") == "info":
                        st_rec["verdict"] = "DIFF vs source baseline (recorded, not gated this round)"
                        st_rec["severity"] = PASS
                        order = np.argsort(-depths)[:8]
                        st_rec["worst"] = [
                            {"depth_mm": round(float(depths[k]), 5),
                             "centroid_mm": [round(float(x) * 1000, 2) for x in
                                             (TA[cp[k][0]].mean(0) + TB[cp[k][1]].mean(0)) / 2],
                             "a_tri": int(cp[k][0]), "b_tri": int(cp[k][1])}
                            for k in order if depths[k] > dptol]
                    else:
                        st_rec["verdict"] = "DIFF vs source baseline"
                        st_rec["severity"] = HARD
                        order = np.argsort(-depths)[:8]
                        st_rec["worst"] = [
                            {"depth_mm": round(float(depths[k]), 5),
                             "centroid_mm": [round(float(x) * 1000, 2) for x in
                                             (TA[cp[k][0]].mean(0) + TB[cp[k][1]].mean(0)) / 2],
                             "a_tri": int(cp[k][0]), "b_tri": int(cp[k][1])}
                            for k in order if depths[k] > dptol]
                else:
                    st_rec["verdict"] = "equal to source baseline"
                rec["states"].append(st_rec)
                sev = worst(sev, st_rec.get("severity", PASS))
            rec["severity"] = max((s.get("severity", PASS) for s in rec["states"]),
                                  key=lambda x: RANK[x], default=PASS)
            out.append(rec)
        return self.add("intersections", sev, out)

    # ---------------- 6. layout
    def check_layout(self):
        fm = self.fm
        tri = len(fm.index)
        wide = int(fm.tree.get("m_IndexFormat", 1)) == 1
        subs = fm.tree["m_SubMeshes"]
        mn, mx = fm.pos.min(0), fm.pos.max(0)
        ab = fm.tree["m_LocalAABB"]
        cx = np.array([ab["m_Center"][k] for k in "xyz"])
        ex = np.array([ab["m_Extent"][k] for k in "xyz"])
        pos_ = 0
        tiled = True
        for fr in fm.tree["m_Shapes"]["shapes"]:
            if int(fr["firstVertex"]) != pos_:
                tiled = False
            pos_ = int(fr["firstVertex"]) + int(fr["vertexCount"])
        g = {"nv": int(fm.nv), "tri": int(tri), "morph_channels": len(fm.channels),
             "bones": len(fm.tree["m_BindPose"]),
             "index_buffer_bytes": len(fm.tree["m_IndexBuffer"]),
             "expected_index_buffer_bytes": int(tri * 3 * (4 if wide else 2)),
             "vertex_buffer_bytes": len(fm.tree["m_VertexData"]["m_DataSize"]),
             "expected_vertex_buffer_bytes": int(fm.lay.size),
             "submesh_ranges_ok": bool(all(
                 sm["vertexCount"] == 0 or sm["firstVertex"] + sm["vertexCount"] <= fm.nv
                 for sm in subs)),
             "weight_sum_max_err": float(np.abs(fm.w.sum(1) - 1.0).max()),
             "bone_index_max": int(fm.wi.max()),
             "shape_pool_entries": len(fm.tree["m_Shapes"]["vertices"]),
             "shape_pool_tiled": bool(tiled and pos_ == len(fm.tree["m_Shapes"]["vertices"])),
             "shape_indices_in_range": bool(all(
                 0 <= int(v["index"]) < fm.nv for v in fm.tree["m_Shapes"]["vertices"])),
             "uv_finite": bool(np.isfinite(fm.lay.read(fm.buf, 4)).all()
                               and np.isfinite(fm.lay.read(fm.buf, 5)).all()),
             "normal_unit_max_err": float(np.abs(np.linalg.norm(fm.nrm, axis=1) - 1.0).max()),
             "aabb_contains_all": bool(np.all(cx - ex <= mn + 1e-7) and np.all(cx + ex >= mx - 1e-7)),
             "aabb_center_mm": [round(float(x) * 1000, 3) for x in cx],
             "aabb_extent_mm": [round(float(x) * 1000, 3) for x in ex],
             "submeshes": [{"i": i, "tri": int(n), "vertexCount": int(sm["vertexCount"]),
                            "firstVertex": int(sm["firstVertex"])}
                           for i, (sm, (a, n)) in enumerate(zip(subs, fm.sub_ranges))]}
        ok = (g["index_buffer_bytes"] == g["expected_index_buffer_bytes"]
              and g["vertex_buffer_bytes"] == g["expected_vertex_buffer_bytes"]
              and g["submesh_ranges_ok"] and g["weight_sum_max_err"] < 1e-6
              and g["bone_index_max"] < g["bones"] and g["shape_pool_tiled"]
              and g["shape_indices_in_range"] and g["uv_finite"]
              and g["normal_unit_max_err"] < 1e-5 and g["aabb_contains_all"])
        return self.add("layout", PASS if ok else HARD, g)

    # ---------------- run
    def run(self):
        ap = self.args
        self.channels = None
        ch_doc = None
        if ap.channels:
            ch_doc = json.load(open(ap.channels, encoding="utf-8"))
            self.channels = ch_doc.get("channels")
            if ch_doc.get("states"):
                ap.state_map = dict(DEFAULT_STATES, **ch_doc["states"])
        if self.channels is None:
            import head_expr
            self.channels = head_expr.CHANNELS
        if not getattr(ap, "state_map", None):
            ap.state_map = dict(DEFAULT_STATES)
        # unknown state names -> None channel (rest) but warn
        for st in ap.states:
            if st not in ap.state_map:
                self.rep["notes"].append("state %r not in the state table -> treated as rest" % st)
                ap.state_map[st] = None
        self.load()
        self.check_geometry()
        self.check_delta(ap.states)
        self.check_attachments()
        if self.pairs and not ap.no_intersect:
            self.check_intersections(self.pairs)
        self.check_layout()
        sev = PASS
        for v in self.rep["checks"].values():
            sev = worst(sev, v["severity"])
        self.rep["result"] = sev
        self.rep["pass"] = sev == PASS
        return sev


def main(argv):
    ap = argparse.ArgumentParser(
        prog="head_part_fidelity.py",
        description="分区源忠实门禁：几何残差 / delta 源忠实 / 副本清帧 / 相交基线 / 相切深度 / 布局")
    ap.add_argument("--bundle", required=True, help="交付头包（.unity3d，只读）")
    ap.add_argument("--mesh", default="cf_O_face", help="网格名（默认 cf_O_face）")
    ap.add_argument("--src", required=True,
                    help="head_part_export.py 的产物 <out>.json（同目录的 _deltas.npz 自动找）")
    ap.add_argument("--src-deltas", default=None, help="显式指定源 delta npz")
    ap.add_argument("--rows", default=None,
                    help="分区行区间/对应表 json：{\"partitions\":[{\"sub\":3,\"source\":[\"牙齿\"]}],"
                         "\"intersection_pairs\":[...],\"declare_cleared\":[...]}；缺省按最近面自动配对")
    ap.add_argument("--channels", default=None,
                    help="通道 -> 源 key 权重表 json（默认读 tools/head_expr.py 的 CHANNELS）")
    ap.add_argument("--out", default=None, help="报告 json 输出路径")
    ap.add_argument("--states", default="rest,def_op,vo_a,egao_op",
                    help="相交检查用的状态（rest/def_op/def_cl/vo_a/egao_op/egao_cl/"
                         "eye_def_cl/winkL/winkR 或 channels json 里自定义）")
    ap.add_argument("--residual-tol", type=float, default=0.5, help="几何残差门限 mm（默认 0.5）")
    ap.add_argument("--delta-tol", type=float, default=0.01, help="delta 源忠实门限 mm（默认 0.01）")
    ap.add_argument("--depth-tol", type=float, default=0.05,
                    help="相切深度门限 mm：<= 记量化相切，> 判 HARD（默认 0.05）")
    ap.add_argument("--nosource-tol", type=float, default=0.5,
                    help="行到最近源顶点的距离超过它就算「无源对应」mm（默认 0.5，即与几何残差门限一致）；"
                         "可在 rows json 里给单个分区写 corr_tol_mm 覆盖"
                         "（几何未行对齐的分区，如只做 delta 的，放宽到 2.0 一类）")
    ap.add_argument("--twin-tol", type=float, default=0.02,
                    help="重合窗口：与最近源顶点的距离再放宽多少 mm 内的源行视为同一对应点"
                         "（源模型的直合重复点靠这个窗口收入候选集，默认 0.02）")
    ap.add_argument("--uv-tol", type=float, default=1e-6,
                    help="UV 精确相等的阈值（float32 逐位相等口径，默认 1e-6；0 关闭 UV 对应）")
    ap.add_argument("--uv-win", type=float, default=2.0,
                    help="UV 精确相等的源行还要位置在多少 mm 内才收作候选"
                         "（源 UV 在左右对称处重复，过远的精确 UV 候选只记账，默认 2.0）")
    ap.add_argument("--max-cand", type=int, default=12,
                    help="单行最多保留多少个候选源顶点（默认 12）")
    ap.add_argument("--no-intersect", action="store_true", help="跳过相交检查（省时间）")
    ap.add_argument("--quiet", action="store_true", help="只打结论行")
    args = ap.parse_args(argv)
    args.states = [s.strip() for s in args.states.split(",") if s.strip()]
    args.state_map = None

    chk = Checker(args)
    sev = chk.run()
    rep = chk.rep
    if not args.quiet:
        print("\n== geometry (source-fidelity residual) ==")
        for sub, g in rep["checks"].get("geometry", {}).get("items", {}).items():
            print("  sub%-2s src=%-10s rows=%-5d (with_src %-4d) cov<=%.2fmm %.4f (over src %.4f) "
                  "| p50 %.3f p95 %.3f max %.3f mm | gate %s -> %s"
                  % (sub, "+".join(g["source"]), g["rows"], g["rows_with_source"],
                     args.residual_tol, g["coverage_le_tol"],
                     g["coverage_le_tol_over_rows_with_source"], g["p50_mm"],
                     g["p95_mm"], g["max_mm"], g["gate"], g["severity"]))
        print("\n== delta fidelity (source author values) ==")
        for sub, d in rep["checks"].get("delta", {}).get("items", {}).items():
            print("  sub%-2s src=%-10s rows=%-5d (with_src %-4d, twin-amb %-4d) corr<=%.3fmm %s "
                  "ch_src_moves=%-3d worst row diff %.4f mm | gate %s -> %s"
                  % (sub, "+".join(d["source"]), d["rows"], d["rows_with_source"],
                     d.get("rows_ambiguous_twin", 0), d.get("corr_dist_max_mm") or 0.0,
                     d.get("correspondence", ""), d.get("n_channels_source_moves", 0),
                     d.get("worst_row_diff_mm", 0.0), d.get("gate", "gate"), d["severity"]))
            print("       rows matched: both %d / uv-only %d / geo-only %d / none %d "
                  "(uv far only %d)"
                  % (d.get("rows_match_both", 0), d.get("rows_match_uv_only", 0),
                     d.get("rows_match_geo_only", 0), d.get("rows_match_none", 0),
                     d.get("rows_uv_far_only", 0)))
            for chn in d.get("channels_failed", [])[:6]:
                c = d["channels"][chn]
                print("       %-28s src %.3f pkg %.3f ratio %s set_eq %s row_max %.4f mm"
                      % (chn, c["src_peak_mm"], c["pkg_peak_mm"], c["peak_ratio"],
                         c["set_equal"], c["row_diff_max_mm"]))
        print("\n== attachment copies (declared cleared must measure 0) ==")
        att = rep["checks"].get("attachments", {}).get("items", {})
        for nm, v in (att.get("measured") or {}).items():
            print("  %-16s frames=%-3d non-zero=%-3d pool=%-5d cleared=%s"
                  % (nm, v["frames"], v["non_zero_frames"], v["pool_entries"], v["cleared"]))
        if att.get("missing"):
            print("  declared but absent: %s" % att["missing"])
        print("\n== partition x partition intersections vs source baseline ==")
        for rec in rep["checks"].get("intersections", {}).get("items", []):
            print("  sub%s x sub%s%s  -> %s"
                  % (rec["a"], rec["b"],
                     " (near %s mm)" % rec["radius_mm"] if rec["radius_mm"] else "",
                     rec["severity"]))
            for s in rec["states"]:
                print("     %-10s cand %4d vs src %4d  %-44s quant<=%.2fmm %d intr>%.2fmm %d max %.4f mm"
                      " | src quant %d intr %d max %.4f mm"
                      % (s["state"], s["cand_pairs"], s["source_pairs"], s["verdict"],
                         args.depth_tol, s["quantisation_tangency"], args.depth_tol,
                         s["real_intrusion"], s["max_depth_mm"],
                         s["source_quantisation_tangency"], s["source_real_intrusion"],
                         s["source_max_depth_mm"]))
                for w in s.get("worst", [])[:3]:
                    print("        intrusion %.4f mm @ %s mm" % (w["depth_mm"], w["centroid_mm"]))
        print("\n== layout ==")
        lay = rep["checks"].get("layout", {}).get("items", {})
        print("  nv %s tri %s morph %s bones %s | vbuf %s/%s | ibuf %s/%s | pool %s tiled=%s"
              % (lay.get("nv"), lay.get("tri"), lay.get("morph_channels"), lay.get("bones"),
                 lay.get("vertex_buffer_bytes"), lay.get("expected_vertex_buffer_bytes"),
                 lay.get("index_buffer_bytes"), lay.get("expected_index_buffer_bytes"),
                 lay.get("shape_pool_entries"), lay.get("shape_pool_tiled")))
        print("  weight_sum_err %.3g | bone_idx_max %s | normal_err %.3g | aabb_contains_all %s -> %s"
              % (lay.get("weight_sum_max_err", 0), lay.get("bone_index_max"),
                 lay.get("normal_unit_max_err", 0), lay.get("aabb_contains_all"),
                 rep["checks"]["layout"]["severity"]))
    print("\nRESULT %s%s" % (sev, "" if sev == PASS else
                             " (hard: %s ; review: %s)" % (rep["hard"], rep["review"])))
    if args.out:
        d = os.path.dirname(os.path.abspath(args.out))
        if d:
            os.makedirs(d, exist_ok=True)
        json.dump(rep, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("wrote %s" % args.out)
    return {PASS: 0, HARD: 1, REVIEW: 2}[sev]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
