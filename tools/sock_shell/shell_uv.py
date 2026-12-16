# -*- coding: utf-8 -*-
"""新脚壳 UV（v5 柱面共轭）：v=调和(踝环→趾尖)，u=共轭并相似对齐到源踝环 UV 线。

输入 out/scratch/sock_foot/GEO.npz，输出 out/scratch/sock_foot/FINAL5.npz。
"""
import os, sys, json
from collections import defaultdict
import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out/scratch/sock_foot')
sys.path.insert(0, HERE)
import geo_util as cp
from geo_util import cut_path, weld_local  # noqa

W, H = 2048, 1024
TGT_D = 1.15
DV = 0.004


def cot_pos(P, T):
    """正权(截断)cot 拉普拉斯权 + 顶点面积。"""
    w = defaultdict(float)
    for t in T:
        i0, i1, i2 = int(t[0]), int(t[1]), int(t[2])
        p = P[[i0, i1, i2]]
        cr = np.cross(p[1] - p[0], p[2] - p[0])
        a2 = np.linalg.norm(cr)
        if a2 < 1e-14:
            continue
        ids = (i0, i1, i2)
        for k, (i, j) in enumerate(((i1, i2), (i2, i0), (i0, i1))):
            kid = ids[k]
            cot = np.dot(P[i] - P[kid], P[j] - P[kid]) / a2
            w[(min(i, j), max(i, j))] += 0.5 * (max(cot, 0.0) + 0.05)
    return w


def solve_dirichlet(P, T, w, fixed):
    nv = len(P)
    free = np.ones(nv, bool)
    for k in fixed:
        free[k] = False
    fid = -np.ones(nv, int); fid[free] = np.arange(int(free.sum()))
    nfree = int(free.sum())
    rows, cols, vv = [], [], []
    rhs = np.zeros(nfree)
    for (a, b), ww in w.items():
        if free[a]:
            rows.append(fid[a]); cols.append(fid[a]); vv.append(ww)
            if free[b]:
                rows.append(fid[a]); cols.append(fid[b]); vv.append(-ww)
            else:
                rhs[fid[a]] += ww * fixed[b]
        if free[b]:
            rows.append(fid[b]); cols.append(fid[b]); vv.append(ww)
            if free[a]:
                rows.append(fid[b]); cols.append(fid[a]); vv.append(-ww)
            else:
                rhs[fid[b]] += ww * fixed[a]
    A = sp.csr_matrix((vv, (rows, cols)), shape=(nfree, nfree))
    x = spla.spsolve(A.tocsc(), rhs)
    out = np.zeros(nv)
    for k, val in fixed.items():
        out[k] = val
    out[free] = x
    return out


def conjugate_u(P, T, v, pin):
    nv = len(P)
    free = np.ones(nv, bool); free[pin] = False
    fid = -np.ones(nv, int); fid[free] = np.arange(int(free.sum()))
    rows, cols, vals, b = [], [], [], []
    r = 0
    for t in T:
        ids = [int(t[0]), int(t[1]), int(t[2])]
        p = P[ids]
        e1 = p[1] - p[0]; e2 = p[2] - p[0]
        cr = np.cross(e1, e2)
        a2 = np.linalg.norm(cr)
        if a2 < 1e-14:
            continue
        la = np.linalg.norm(e1)
        xh = e1 / la
        yh = np.cross(cr / a2, xh)
        pl = np.array([[0.0, 0.0], [la, 0.0], [e2 @ xh, e2 @ yh]])
        M = np.array([[1, pl[0, 0], pl[0, 1]], [1, pl[1, 0], pl[1, 1]], [1, pl[2, 0], pl[2, 1]]])
        Minv = np.linalg.inv(M)
        gx = Minv[1]; gy = Minv[2]
        wt = np.sqrt(0.5 * a2)
        vv = [v[ids[0]], v[ids[1]], v[ids[2]]]
        for e in range(2):
            if e == 0:
                cu_row, v_row, sgn = gx, gy, +1.0
            else:
                cu_row, v_row, sgn = gy, gx, -1.0
            for k in range(3):
                if free[ids[k]]:
                    rows.append(r); cols.append(int(fid[ids[k]])); vals.append(wt * cu_row[k])
                # pin 值=0 无贡献
            b.append(wt * sgn * float(np.dot(v_row, vv)))
            r += 1
    A = sp.csr_matrix((vals, (rows, cols)), shape=(r, int(free.sum())))
    x = spla.lsqr(A, np.array(b), atol=1e-14, btol=1e-14, iter_lim=60000)[0]
    u = np.zeros(nv)
    u[free] = x
    return u


def jac_stats(Pm, Tm, U, V):
    rr = []
    for t in Tm:
        ids = [int(t[0]), int(t[1]), int(t[2])]
        p = Pm[ids]
        e1 = p[1] - p[0]; e2 = p[2] - p[0]
        Ln = np.linalg.norm(e1)
        if Ln < 1e-9:
            continue
        nn = np.cross(e1, e2)
        if np.linalg.norm(nn) < 1e-14:
            continue
        nn /= np.linalg.norm(nn); xh = e1 / Ln; yh = np.cross(nn, xh)
        Pl = np.array([[Ln, 0.0], [e2 @ xh, e2 @ yh]])
        D = np.array([[U[ids[1]] - U[ids[0]], V[ids[1]] - V[ids[0]]],
                      [U[ids[2]] - U[ids[0]], V[ids[2]] - V[ids[0]]]])
        J = (np.linalg.inv(Pl) @ D) / 1e3  # per mm
        s = np.linalg.svd(J, compute_uv=False)
        rr.append((s[0], max(s[1], 1e-12)))
    return np.array(rr)


def grad_v_mag(P, T, v):
    """逐三角 |∇v| (1/mm) 与三角平均 v。"""
    out = []; vmid = []
    for t in T:
        ids = [int(t[0]), int(t[1]), int(t[2])]
        p = P[ids]
        e1 = p[1] - p[0]; e2 = p[2] - p[0]
        cr = np.cross(e1, e2); a2 = np.linalg.norm(cr)
        if a2 < 1e-14:
            continue
        la = np.linalg.norm(e1)
        if la < 1e-12:
            continue
        xh = e1 / la; yh = np.cross(cr / a2, xh)
        pl = np.array([[0.0, 0.0], [la, 0.0], [e2 @ xh, e2 @ yh]])
        M = np.array([[1, pl[0, 0], pl[0, 1]], [1, pl[1, 0], pl[1, 1]], [1, pl[2, 0], pl[2, 1]]])
        Minv = np.linalg.inv(M)
        vv3 = np.array([v[ids[0]], v[ids[1]], v[ids[2]]])
        vx = float(Minv[1] @ vv3); vy = float(Minv[2] @ vv3)
        out.append(np.hypot(vx, vy) * 1e3)
        vmid.append(float(vv3.mean()))
    return np.array(out), np.array(vmid)


def v_remap_uniform(P, T, v, nbins=16):
    """v -> g(v): g'(v) ∝ 1/|∇v|(v)，使 Y 方向纹素密度沿 v 均匀。"""
    mag, vm = grad_v_mag(P, T, v)
    edges = np.linspace(0.0, 1.0, nbins + 1)
    centers = 0.5 * (edges[:-1] + edges[1:])
    f = np.full(nbins, np.nan)
    for i in range(nbins):
        m = (vm >= edges[i]) & (vm < edges[i + 1] + (1e-9 if i == nbins - 1 else 0.0))
        if m.any():
            f[i] = float(mag[m].mean())
    good = np.isfinite(f)
    f = np.interp(centers, centers[good], f[good])
    med = float(np.median(f))
    f = np.clip(f, 0.4 * med, 2.5 * med)
    vg = np.linspace(0.0, 1.0, 2001)
    fg = np.interp(vg, centers, f)
    inv = 1.0 / fg
    cum = np.concatenate([[0.0], np.cumsum(0.5 * (inv[1:] + inv[:-1]) * np.diff(vg))])
    g = cum / cum[-1]
    print('  v_remap: |grad v| p50 %.4f /mm; bands f %s; L_eff %.0f mm' % (med, np.round(f / med, 2).tolist(), 1.0 / med))
    return np.interp(v, vg, g)


def conjugate_u_pin(P, T, v, ring, ring_vals):
    """u 最小二乘: u_x = v_y, u_y = −v_x (面积加权), 环上 u 固定为 ring_vals。"""
    nv = len(P)
    free = np.ones(nv, bool)
    pin = {}
    for vv, val in zip(ring, ring_vals):
        free[int(vv)] = False
        pin[int(vv)] = float(val)
    fid = -np.ones(nv, int); fid[free] = np.arange(int(free.sum()))
    rows, cols, vals, b = [], [], [], []
    r = 0
    for t in T:
        ids = [int(t[0]), int(t[1]), int(t[2])]
        p = P[ids]
        e1 = p[1] - p[0]; e2 = p[2] - p[0]
        cr = np.cross(e1, e2)
        a2 = np.linalg.norm(cr)
        if a2 < 1e-14:
            continue
        la = np.linalg.norm(e1)
        xh = e1 / la
        yh = np.cross(cr / a2, xh)
        pl = np.array([[0.0, 0.0], [la, 0.0], [e2 @ xh, e2 @ yh]])
        M = np.array([[1, pl[0, 0], pl[0, 1]], [1, pl[1, 0], pl[1, 1]], [1, pl[2, 0], pl[2, 1]]])
        Minv = np.linalg.inv(M)
        gx = Minv[1]; gy = Minv[2]
        wt = np.sqrt(0.5 * a2)
        vv = [v[ids[0]], v[ids[1]], v[ids[2]]]
        for e in range(2):
            if e == 0:
                cu_row, v_row, sgn = gx, gy, +1.0
            else:
                cu_row, v_row, sgn = gy, gx, -1.0
            rhs = wt * sgn * float(np.dot(v_row, vv))
            for k in range(3):
                vi = ids[k]
                if free[vi]:
                    rows.append(r); cols.append(int(fid[vi])); vals.append(wt * cu_row[k])
                else:
                    rhs -= wt * cu_row[k] * pin[vi]
            b.append(rhs)
            r += 1
    A = sp.csr_matrix((vals, (rows, cols)), shape=(r, int(free.sum())))
    x = spla.lsqr(A, np.array(b), atol=1e-14, btol=1e-14, iter_lim=60000)[0]
    u = np.zeros(nv)
    for k, val in pin.items():
        u[k] = val
    u[free] = x
    return u


def boundary_cycle_full(P, T):
    """有向边界欧拉回路（容忍 pinch 顶点: 回到起点后可继续走未用边；顶点可重复）。"""
    de = defaultdict(int)
    for t in T:
        a, b, c = int(t[0]), int(t[1]), int(t[2])
        for u, v in ((a, b), (b, c), (c, a)):
            de[(u, v)] += 1
    bnd = [(u, v) for (u, v), k in de.items() if k == 1 and de.get((v, u), 0) == 0]
    outd = defaultdict(list)
    for u, v in bnd:
        outd[u].append(v)
    used = set()
    itp = defaultdict(int)
    stack = [bnd[0][0]]
    path = []
    while stack:
        v = stack[-1]
        ov = outd.get(v, [])
        while itp[v] < len(ov) and (v, ov[itp[v]]) in used:
            itp[v] += 1
        if itp[v] < len(ov):
            w = ov[itp[v]]
            used.add((v, w)); itp[v] += 1
            stack.append(w)
        else:
            path.append(stack.pop())
    path = path[::-1]
    if len(used) != len(bnd) or len(path) != len(bnd) + 1 or path[0] != path[-1]:
        raise SystemExit('boundary_cycle_full: disconnected boundary %d/%d' % (len(used), len(bnd)))
    return np.array(path[:-1], np.int64)


def main():
    d = np.load(os.path.join(OUT, 'GEO.npz'))
    P = d['pos']; T = d['tri']; UV0 = d['uv']; NEWV = d['is_new_v']
    rings = json.load(open(os.path.join(OUT, 'GEO_rings.json')))
    nup = int((~NEWV).sum())
    final_pos = [P[:nup]]; final_tri = [T[NEWV[T].any(1) == False]]; final_uv = [UV0[:nup]]
    final_new = [np.zeros(nup, bool)]
    base = nup
    shells = {}
    for side in ('L', 'R'):
        rec = rings[side]
        a = np.array(rec['a'], int); b = np.array(rec['b'], int) + int(rec['base'])
        PA = P[a]; PB = P[b]
        ctr = PA.mean(0) * 0.5 + PB.mean(0) * 0.5
        angA = np.degrees(np.arctan2(PA[:, 2] - ctr[2], PA[:, 0] - ctr[0])) % 360
        srcA = UV0[a]
        u_min, u_max = float(srcA[:, 0].min()), float(srcA[:, 0].max())
        u_c = 0.5 * (u_min + u_max)
        v0 = float(srcA[:, 1].mean())
        du = np.abs(np.diff(np.r_[srcA[:, 0], srcA[0, 0]]))
        ju = int(np.argmax(du))
        dth = ((np.radians(angA[(ju + 1) % len(angA)] - angA[ju]) + np.pi) % (2 * np.pi)) - np.pi
        thseam = (np.radians(angA[ju]) + 0.5 * dth) % (2 * np.pi)
        alA = (np.radians(angA) - thseam) % (2 * np.pi)
        zero = np.where(alA < 1e-6)[0]
        if len(zero) >= 2:
            alA[zero[0]] = 0.0; alA[zero[1]] = 2 * np.pi
        oA = np.argsort(alA)
        alA_s = alA[oA]; uA_s = srcA[oA, 0]
        # ---- shell submesh (same as v4)
        adj = defaultdict(set)
        for t in T:
            if NEWV[t].all():
                for i in range(3):
                    adj[int(t[i])].add(int(t[(i + 1) % 3])); adj[int(t[(i + 1) % 3])].add(int(t[i]))
        seen = set(b.tolist()); st = list(seen)
        while st:
            u = st.pop()
            for vv in adj[u]:
                if vv not in seen:
                    seen.add(vv); st.append(vv)
        vs = np.array(sorted(seen))
        lm = -np.ones(len(P), int); lm[vs] = np.arange(len(vs))
        Ts = lm[T[NEWV[T].all(1) & (lm[T[:, 0]] >= 0)]]
        P3 = P[vs]
        P3, Ts, newid, nnew = weld_local(P3, Ts, 1e-4)
        ring_loc = sorted(set(int(x) for x in newid[lm[b]]))
        angR = np.degrees(np.arctan2(P3[ring_loc][:, 2] - ctr[2], P3[ring_loc][:, 0] - ctr[0])) % 360
        alR = (np.radians(angR) - thseam) % (2 * np.pi)
        b_seam = ring_loc[int(np.argmin(np.minimum(alR, 2 * np.pi - alR)))]
        apex = int(np.argmax(P3[:, 2]))
        pe = defaultdict(int)
        for t in Ts:
            for i in range(3):
                a2, c2 = int(t[i]), int(t[(i + 1) % 3])
                pe[(min(a2, c2), max(a2, c2))] += 1
        bedge = set(k for k, v in pe.items() if v == 1)
        import heapq as _hq
        adj2 = defaultdict(list)
        for t in Ts:
            for i in range(3):
                a2, c2 = int(t[i]), int(t[(i + 1) % 3])
                if (min(a2, c2), max(a2, c2)) in bedge:
                    continue
                w2 = float(np.linalg.norm(P3[a2] - P3[c2]))
                mid = 0.5 * (P3[a2] + P3[c2])
                if not (mid[1] < 0.070 or mid[2] < -0.070):
                    w2 *= 40.0
                adj2[a2].append((c2, w2)); adj2[c2].append((a2, w2))
        dist2 = {b_seam: 0.0}; prev2 = {}
        pq = [(0.0, b_seam)]
        while pq:
            dd, u = _hq.heappop(pq)
            if u == apex:
                break
            if dd > dist2.get(u, 1e18) + 1e-15:
                continue
            for vv, w2 in adj2[u]:
                nd = dd + w2
                if nd < dist2.get(vv, 1e18):
                    dist2[vv] = nd; prev2[vv] = u
                    _hq.heappush(pq, (nd, vv))
        path = [apex]
        while path[-1] != b_seam:
            path.append(prev2[path[-1]])
        path = path[::-1]
        P4, T4, dup, ndup = cp.cut_path(P3, Ts, path)
        loop = boundary_cycle_full(P4, T4)
        if os.environ.get('DBG_RING'):
            print('%s dbg: path %d edges; P3 %d T3 %d -> P4 %d T4 %d; ndup %d; loop %d' % (
                side, len(path), len(P3), len(Ts), len(P4), len(T4), ndup, len(loop)))
            de = defaultdict(int)
            for tt in T4:
                for i2 in range(3):
                    de[(int(tt[i2]), int(tt[(i2 + 1) % 3]))] += 1
            bnd = [(u2, v2) for (u2, v2), k2 in de.items() if k2 == 1 and de.get((v2, u2), 0) == 0]
            print('  %s dbg: boundary edges %d' % (side, len(bnd)))
        ring_set = set(int(x) for x in ring_loc)
        ring_dup = int(dup.get(b_seam, -1))
        is_ring = np.array([(int(v) in ring_set) or (int(v) == ring_dup) for v in loop])
        if not is_ring.all():
            i0 = int(np.where(~is_ring)[0][0])
            loop = np.roll(loop, -i0); is_ring = np.roll(is_ring, -i0)
        n = len(loop)
        ext = np.r_[is_ring, is_ring]
        runs = []
        i = 0
        while i < n:
            if ext[i]:
                j = i
                while j < i + n and ext[j]:
                    j += 1
                runs.append((i, j - i)); i = j
            else:
                i += 1
        if len(runs) != 1:
            if os.environ.get('DBG_RING'):
                print('dbg runs', runs, 'n', n, 'is_ring seq', ''.join('R' if x else '.' for x in is_ring))
                print('  loop head', loop[:6], 'tail', loop[-4:], 'ring_set size', len(ring_set), 'ring_dup', ring_dup)
                print('  loop[38:48]', loop[38:48].tolist(), 'ring_set', sorted(ring_set)[:8], '...\n  dup', dup)
            raise SystemExit('%s: ring runs %d' % (side, len(runs)))
        r0, rlen = runs[0]
        loop = np.roll(loop, -r0); is_ring = np.roll(is_ring, -r0)
        nring = int(is_ring.sum())
        ring = loop[:nring]
        apex_pts = np.where(np.linalg.norm(P4 - P3[apex], axis=1) < 1e-7)[0]
        r_apex = float(os.environ.get('R_APEX', 0.0))
        if r_apex > 0:
            apex_pts = np.where(np.linalg.norm(P4 - P3[apex], axis=1) < r_apex)[0]
        print('%s loop n=%d ring %d apex copies %d' % (side, n, nring, len(apex_pts)))
        # ---- v: harmonic ring 0 → apex 1
        fixed = {int(vv): 0.0 for vv in ring}
        for vv in apex_pts:
            fixed[int(vv)] = 1.0
        w = cot_pos(P4, T4)
        v = solve_dirichlet(P4, T4, w, fixed)
        if os.environ.get('VREMAP'):
            v = v_remap_uniform(P4, T4, v)
        # ---- 环目标 u (源 u 沿 α 分布) + 自然共轭 u
        def alpha_of(vv):
            d0 = P4[vv] - ctr
            return float(np.degrees(np.arctan2(d0[2], d0[0])) % 360)
        al_r = np.array([alpha_of(int(vv)) for vv in ring])
        alw = np.unwrap(np.radians(al_r)) * 180 / np.pi
        if alw[-1] - alw[0] < 0:
            raise SystemExit('%s ring chain α 递减' % side)
        # rel 必须和 alA 同一原点（thseam，踝环源 UV 缝中点），否则相位/分布错位
        rel_rad = (np.radians(al_r) - thseam) % (2 * np.pi)
        rel = np.degrees(np.unwrap(rel_rad - rel_rad[0]) + rel_rad[0])
        tgt = np.interp(rel, np.degrees(alA_s), uA_s)
        uu0 = conjugate_u(P4, T4, v, int(loop[0]))
        if os.environ.get('DBG_CONJ'):
            _rr = jac_stats(P4, T4, uu0, v)
            print('%s conj-unpinned aniso p50 %.2f p90 %.2f det p50 %.4f' % (side, np.median(_rr[:, 0] / _rr[:, 1]), np.percentile(_rr[:, 0] / _rr[:, 1], 90), np.median(np.sqrt(_rr[:, 0] * _rr[:, 1]))))
        ur0 = uu0[ring]
        nat_min, nat_max = float(ur0.min()), float(ur0.max())
        frac = np.clip((tgt - u_min) / max(u_max - u_min, 1e-12), 0.0, 1.0)
        if os.environ.get('PIN_UNIFORM'):
            frac = rel / max(float(rel.max()), 1e-12)
            frac = (frac - frac.min()) / max(frac.max() - frac.min(), 1e-12)
        cc = float(np.corrcoef(tgt, ur0)[0, 1])
        if cc < 0 and not os.environ.get('PIN_UNIFORM'):
            frac = 1.0 - frac
            sgn_u = -1.0
        else:
            sgn_u = 1.0
        ring_vals = nat_min + frac * (nat_max - nat_min)
        print('%s pin: ring n=%d nat u[%.3f..%.3f] corr %.3f sgn %+d tgt[%.3f..%.3f] tgt_span %.4f' % (
            side, len(ring), nat_min, nat_max, cc, int(sgn_u), tgt.min(), tgt.max(), tgt.max() - tgt.min()))
        uu = conjugate_u_pin(P4, T4, v, ring, ring_vals)
        # ---- 统计 raw (u,v): J sv (per mm) 与 aniso
        rr = jac_stats(P4, T4, uu, v)
        sv = rr[:, 0] / rr[:, 1]
        detm = np.sqrt(np.maximum(rr[:, 0] * rr[:, 1], 1e-30))
        print('%s raw (u,v): v[%.3f..%.3f] u[%.3f..%.3f]; aniso p50 %.2f p90 %.2f p99 %.2f; gm-mean %.4f (1/mm)' % (
            side, v.min(), v.max(), uu.min(), uu.max(), *np.percentile(sv, [50, 90, 99]), np.median(detm)))
        # ---- 像素放置: u 环 span → 源环 span; v: S_V px/unit
        span_u_px = (u_max - u_min) * W
        s_u = span_u_px / max(nat_max - nat_min, 1e-12)
        S_V = float(os.environ.get('S_V', 222.0))
        Xc = u_c * W
        Y0 = (1.0 - (v0 - DV)) * H
        u_ref = 0.5 * (nat_min + nat_max)  # 环中点 → 使 X(环) = 源 u 刻度(以 u_c 为中心)
        X = Xc + sgn_u * s_u * (uu - u_ref)
        Y = Y0 + S_V * v
        UVs = np.c_[X / W, 1.0 - Y / H]
        print('%s final uv bbox u[%.4f..%.4f] v[%.4f..%.4f] (px x[%.0f..%.0f] y[%.0f..%.0f]) s_u=%.1f S_V=%.1f' % (
            side, UVs[:, 0].min(), UVs[:, 0].max(), UVs[:, 1].min(), UVs[:, 1].max(), X.min(), X.max(), Y.min(), Y.max(), s_u, S_V))
        # 统计: area/density/neg
        x2 = UVs * [W, H]
        a3 = 0.5 * np.linalg.norm(np.cross(P4[T4[:, 1]] - P4[T4[:, 0]], P4[T4[:, 2]] - P4[T4[:, 0]]), axis=1) * 1e6
        cr = (x2[T4[:, 1], 0] - x2[T4[:, 0], 0]) * (x2[T4[:, 2], 1] - x2[T4[:, 0], 1]) - \
             (x2[T4[:, 2], 0] - x2[T4[:, 0], 0]) * (x2[T4[:, 1], 1] - x2[T4[:, 0], 1])
        dens = np.sqrt(0.5 * np.abs(cr) / np.maximum(a3, 1e-9))
        print('%s UV: area %.0f (3d %.0f) dens[%.2f %.2f %.2f] neg %d/%d' % (
            side, 0.5 * np.abs(cr).sum(), a3.sum(), *np.percentile(dens, [5, 50, 95]), int((cr < 0).sum()), len(cr)))
        shells[side] = dict(P4=P4, T4=T4, UV4=UVs, loop=loop, nring=nring)
    # ---- band & assemble (同 v4)
    for side in ('L', 'R'):
        sh = shells[side]
        rec = rings[side]
        a = np.array(rec['a'], int)
        PA = P[a]; PB = P[np.array(rec['b'], int) + int(rec['base'])]
        ctr = PA.mean(0) * 0.5 + PB.mean(0) * 0.5
        angA = np.degrees(np.arctan2(PA[:, 2] - ctr[2], PA[:, 0] - ctr[0])) % 360
        srcA = UV0[a]
        du = np.abs(np.diff(np.r_[srcA[:, 0], srcA[0, 0]]))
        ju = int(np.argmax(du))
        dth = ((np.radians(angA[(ju + 1) % len(angA)] - angA[ju]) + np.pi) % (2 * np.pi)) - np.pi
        thseam = (np.radians(angA[ju]) + 0.5 * dth) % (2 * np.pi)
        alA = (np.radians(angA) - thseam) % (2 * np.pi)
        zero = np.where(alA < 1e-6)[0]
        if len(zero) >= 2:
            alA[zero[0]] = 0.0; alA[zero[1]] = 2 * np.pi
        oA = np.argsort(alA)
        A_chain = list(a[oA]); alAw = np.degrees(alA[oA])
        nA = len(A_chain)
        loop = sh['loop']; nring = sh['nring']
        Bc = list(loop[:nring])
        PB4 = sh['P4']
        # 开链 zipper：按图集 x 坐标配对（两环 UV 均为沿 α 单调的开口折线，缝在两端）
        A_ord = sorted(A_chain, key=lambda vv: float(UV0[vv, 0]))  # x 升序
        B_ord = sorted(Bc, key=lambda vv: float(sh['UV4'][vv, 0]))
        xA = UV0[A_ord, 0] * W
        xB = sh['UV4'][B_ord, 0] * W
        if not (np.all(np.diff(xA) > -1e-6) and np.all(np.diff(xB) > -1e-6)):
            raise SystemExit('%s band: x not monotone; xA %s xB %s' % (side, np.round(xA, 1).tolist(), np.round(xB, 1).tolist()))
        if os.environ.get('DBG_BAND'):
            print('%s band dbg nA %d nB %d xA[%.1f..%.1f] xB[%.1f..%.1f]' % (side, nA, nring, xA[0], xA[-1], xB[0], xB[-1]))
        ia = ib = 0
        band = []
        while ia < nA - 1 or ib < nring - 1:
            if ia >= nA - 1:
                band.append((A_ord[ia], base + B_ord[ib], base + B_ord[ib + 1])); ib += 1
            elif ib >= nring - 1:
                band.append((A_ord[ia], base + B_ord[ib], A_ord[ia + 1])); ia += 1
            elif xA[ia + 1] <= xB[ib + 1]:
                band.append((A_ord[ia], base + B_ord[ib], A_ord[ia + 1])); ia += 1
            else:
                band.append((A_ord[ia], base + B_ord[ib], base + B_ord[ib + 1])); ib += 1
        band = np.array(band, np.int64)
        Ploc = np.vstack([P[:nup], PB4])
        loc_idx = np.where(band < nup, band, band - base + nup)
        fn = np.cross(Ploc[loc_idx[:, 1]] - Ploc[loc_idx[:, 0]], Ploc[loc_idx[:, 2]] - Ploc[loc_idx[:, 0]])
        mid = Ploc[loc_idx].mean(1)
        rad = mid - np.array([ctr[0], 0.0, ctr[2]])
        rad[:, 1] = 0.0
        if float(np.einsum('ij,ij->i', fn, rad).sum()) < 0:
            band = band[:, [0, 2, 1]]
        # band UV 检查
        print('%s band %d tris' % (side, len(band)))
        nv4 = len(PB4)
        final_pos.append(PB4)
        final_tri.append(band)
        final_tri.append(sh['T4'] + base)
        final_uv.append(sh['UV4'])
        final_new.append(np.ones(nv4, bool))
        base += nv4
    FP = np.vstack(final_pos); FT = np.vstack(final_tri); FU = np.vstack(final_uv); FN = np.concatenate(final_new)
    print('final5: %dv %dt; nan uv: %d' % (len(FP), len(FT), int(np.isnan(FU).sum())))
    np.savez(os.path.join(OUT, 'FINAL5.npz'), pos=FP, tri=FT, uv=FU, is_new_v=FN)
    print('saved FINAL5.npz')
    from PIL import Image, ImageDraw
    img = Image.new('RGB', (W, H), (18, 18, 22))
    dr = ImageDraw.Draw(img)
    for t in FT:
        pts = [(float(FU[i, 0]) * W, float((1 - FU[i, 1])) * H) for i in t]
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        if max(xs) - min(xs) > 500 or max(ys) - min(ys) > 500:
            continue
        dr.line([pts[0], pts[1], pts[2], pts[0]], fill=(120, 220, 120))
    img.save(os.path.join(OUT, 'uv_layout_final5.png'))


if __name__ == '__main__':
    main()
