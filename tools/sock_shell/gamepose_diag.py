# -*- coding: utf-8 -*-
"""游戏实拍姿态下：袜网格（BakeMesh dump）vs 素体（BakeMesh dump）的穿透诊断。

顶点有符号距离 + 面内重心采样（N=10）两条口径；输出 gamepose_diag2.json。
用法：python tools/sock_shell/gamepose_diag.py
读 HeadBridge_out 下的 dbg2_socks_pose.txt / dbg2_body_pose.txt（缺失时读 out/scratch/sock_foot）。
"""
import json
import os
import shutil
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
from mw.core import mesh as hm  # noqa: E402

GAME_OUT = r'D:\game_copy\HC\BepInEx\plugins\HeadBridge_out'
OUT = os.path.join(REPO, 'out', 'scratch', 'sock_foot')


def load_mesh_dump(path):
    vs, ts = [], []
    with open(path, encoding='utf-8', errors='replace') as f:
        for ln in f:
            if ln.startswith('v '):
                vs.append([float(x) for x in ln[2:].split(',')])
            elif ln.startswith('t '):
                ts.append([int(x) for x in ln[2:].replace(',', ' ').split()])
    return np.asarray(vs, float), np.asarray(ts, np.int64)


def main():
    os.makedirs(OUT, exist_ok=True)
    for fn in ('dbg2_socks_pose.txt', 'dbg2_body_pose.txt'):
        src = os.path.join(GAME_OUT, fn)
        if os.path.exists(src):
            shutil.copyfile(src, os.path.join(OUT, fn))
    Vs, Ts = load_mesh_dump(os.path.join(OUT, 'dbg2_socks_pose.txt'))
    Vb, Tb = load_mesh_dump(os.path.join(OUT, 'dbg2_body_pose.txt'))
    print('socks %d v %d t bbox %s .. %s' % (len(Vs), len(Ts), np.round(Vs.min(0), 3), np.round(Vs.max(0), 3)))
    print('body  %d v %d t bbox %s .. %s' % (len(Vb), len(Tb), np.round(Vb.min(0), 3), np.round(Vb.max(0), 3)))

    F = np.load(os.path.join(OUT, 'FINAL5.npz'))
    P0 = np.asarray(F['pos'], float); T0 = np.asarray(F['tri'], np.int64)
    print('FINAL5 verts %d tri %d bbox %s .. %s' % (len(P0), len(T0), np.round(P0.min(0), 3), np.round(P0.max(0), 3)))
    if len(Vs) == len(P0):
        d = Vs - P0
        print('dump - FINAL5: mean %s max|d| %.1f mm' % (np.round(d.mean(0) * 1000, 2), np.abs(d).max() * 1000))
        a = P0 - P0.mean(0); b = Vs - Vs.mean(0)
        s = (a * b).sum() / (a * a).sum()
        print('scale vs FINAL5 = %.5f' % s)

    sq = hm.SurfaceQuery(Vb, Tb)
    sd, cp, nrm, ti = sq.signed(Vs)
    print('sock verts sd to body (game pose): min %.3f p01 %.3f p05 %.3f p50 %.3f max %.3f mm' % (
        sd.min() * 1000, np.percentile(sd, 1) * 1000, np.percentile(sd, 5) * 1000,
        np.median(sd) * 1000, sd.max() * 1000))
    bad = sd < 0
    print('inside verts: %d / %d (%.2f%%)' % (bad.sum(), len(sd), bad.mean() * 100))
    if bad.any():
        idx = np.where(bad)[0]
        y = Vs[idx, 1] * 1000
        for lo, hi in ((0, 80), (80, 130), (130, 200), (200, 300), (300, 420), (420, 560), (560, 800)):
            m = (y >= lo) & (y < hi)
            print('  y %4d-%4d mm: inside %4d, min sd %.2f mm' % (
                lo, hi, m.sum(), sd[idx[m]].min() * 1000 if m.any() else 0.0))
        print('  worst verts:', [(int(i), round(float(sd[i] * 1000), 2), round(float(Vs[i, 1] * 1000), 1))
                                 for i in idx[np.argsort(sd[idx])[:10]]])

    # 面内采样（N=10 重心网格）
    ii = np.argwhere((np.arange(10)[:, None] + np.arange(10)[None, :]) <= 8)
    bary = np.stack([ii[:, 0] / 9.0, ii[:, 1] / 9.0, 1 - ii[:, 0] / 9.0 - ii[:, 1] / 9.0], 1)
    pts = np.einsum('sk,tkc->tsc', bary, Vs[Ts]).reshape(-1, 3)
    sdp = sq.signed(pts)[0].reshape(len(Ts), -1) * 1000
    fmin = sdp.min(1)
    print('faces with inside sample: %d / %d (%.2f%%), face min sd %.3f mm, inside samples %.3f%%' % (
        (fmin < 0).sum(), len(Ts), (fmin < 0).mean() * 100, fmin.min(), (sdp < 0).mean() * 100))
    cy = Vs[Ts].mean(1)[:, 1] * 1000
    for lo, hi in ((0, 80), (80, 130), (130, 200), (200, 300), (300, 420), (420, 560), (560, 800)):
        m = (cy >= lo) & (cy < hi)
        mb = m & (fmin < 0)
        print('  face y %4d-%4d: %4d / %4d inside  min %.3f mm' % (
            lo, hi, mb.sum(), m.sum(), fmin[mb].min() if mb.any() else 0.0))
    wf = np.argsort(fmin)[:12]
    print('  worst faces:', [(int(k), round(float(fmin[k]), 2), round(float(cy[k]), 1)) for k in wf])

    json_out = {
        'socks_verts': len(Vs), 'socks_tris': len(Ts), 'body_verts': len(Vb), 'body_tris': len(Tb),
        'vert_sd_min_mm': float(sd.min() * 1000), 'vert_sd_p05_mm': float(np.percentile(sd, 5) * 1000),
        'vert_sd_p50_mm': float(np.median(sd) * 1000),
        'inside_verts': int(bad.sum()), 'inside_frac': float(bad.mean()),
        'face_min_sd_mm': float(fmin.min()), 'face_inside_count': int((fmin < 0).sum()),
        'face_inside_frac': float((fmin < 0).mean()),
    }
    json.dump(json_out, open(os.path.join(OUT, 'gamepose_diag2.json'), 'w', encoding='utf-8'), indent=1)
    print('saved gamepose_diag2.json')


if __name__ == '__main__':
    main()
