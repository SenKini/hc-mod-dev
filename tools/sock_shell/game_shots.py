# -*- coding: utf-8 -*-
"""交付包（离线游戏口径）多角度出图：整袜 8 方位 + 脚部 / 踝口 / 袜口近景。

数据来源：`mw preview render --bundle` 解出的快照（含包内贴图），与游戏同一套
z-buffer / 背面剔除 / 颜色槽乘色口径（`mw.preview.render.compose(..., 'game')`）。
机位为自定义正交相机（绕 Y 转 turn、绕 X 抬 elev），取景按样本件包围盒自动收紧。

用法：先 `python -m mw preview render --bundle <交付 bundle> --mode game --out out/scratch/sock_prev`
     再 `python tools/sock_shell/game_shots.py [快照 json]`（默认 out/scratch/sock_prev/hanabi_socks.json）
输出 dist/Sparkle_Socks/preview/game/*.png + shots.json；总览另跑 game_sheets.py。
"""
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.environ.get('MW_ROOT', r'C:/Users/SenKini/文件/pi_workspace/hc-mw'))
from mw.preview import snapshot as ps  # noqa: E402
from mw.preview import render as pr  # noqa: E402
from mw.preview.render import compose, SAMPLE, SKIN  # noqa: E402

PREV = os.path.join(REPO, 'out', 'scratch', 'sock_prev')
SNAP = sys.argv[1] if len(sys.argv) > 1 else os.path.join(PREV, 'hanabi_socks.json')
OUT = os.path.join(REPO, 'dist', 'Sparkle_Socks', 'preview', 'game')
BODY_NPZ = os.path.join(REPO, 'work', 'verify', 'body.npz')
W = H = 1024


class ShotCam(object):
    source = 'shots'

    def __init__(self, name, turn, target, unit, elev=0.0):
        self.view = name
        a, b = math.radians(turn), math.radians(elev)
        Ry = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
        Rx = np.array([[1, 0, 0], [0, math.cos(b), math.sin(b)], [0, -math.sin(b), math.cos(b)]])
        self.R = Rx @ Ry
        self.f = 1300.0 * min(W, H) / 1024.0
        self.unit = float(unit)
        self.target = np.asarray(target, float)
        self.mirror = True
        self.W, self.H = W, H
        self.turn, self.elev = float(turn), float(elev)

    def project(self, verts, ss=1.0):
        p = (np.asarray(verts, float) - self.target) @ self.R.T
        depth = self.unit - p[:, 2]
        sx = -self.f * p[:, 0] / self.unit * ss + self.W * ss / 2.0
        sy = -self.f * p[:, 1] / self.unit * ss + self.H * ss / 2.0
        return sx, sy, depth

    def describe(self):
        return {"source": self.source, "view": self.view, "type": "orthographic",
                "target": [round(float(v), 4) for v in self.target], "focalPx": self.f,
                "cameraDistance": self.unit, "size": [self.W, self.H],
                "turnDeg": self.turn, "elevDeg": self.elev}


def fit_unit(span, coverage=0.86):
    """单位世界长度占 f/unit 像素：让 span 占画布 coverage。"""
    return 1300.0 * span / (coverage * H)


def main():
    os.makedirs(OUT, exist_ok=True)
    site = ps.site_of_snapshot(SNAP)
    snap = ps.Snapshot(SNAP)
    base, frames = ps.load_frames(site, None, ps.DEFAULT_GAME, build=False)
    prefab = site.get('prefab')
    src_prefab = (snap.data.get('source') or {}).get('prefab')
    if src_prefab and (not prefab or not any(
            (n.get('path') or '').startswith(prefab + '/')
            or (n.get('path') or '') == prefab
            for n in snap.data.get('nodes') or [])):
        prefab = src_prefab
    sample = snap.parts(prefab=prefab, meshes=site.get('meshes'), role='sample',
                        tint=SAMPLE, base=base)
    if not sample:
        sample = snap.parts(prefab=prefab, meshes=None, role='sample', tint=SAMPLE, base=base)
    refs = pr.body_refs(snap, site, base, None)
    if not refs:
        b = np.load(BODY_NPZ, allow_pickle=True)
        refs = [ps.Part('body', '', np.asarray(b['positions'], float),
                        np.asarray(b['triangles'], np.int64).reshape(-1, 3),
                        [], SKIN, None, None, 'body')]
    V = np.concatenate([p.verts for p in sample])
    lo = V.min(0)
    hi = V.max(0)
    print('sample: %d part(s), verts %d, bbox x[%.3f..%.3f] y[%.3f..%.3f] z[%.3f..%.3f]' % (
        len(sample), len(V), lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))

    shots = []
    # --- A 整袜 8 方位：取袜子 y 全高 + 周围留白
    cy = 0.5 * (lo[1] + hi[1])
    span_y = float(hi[1] - lo[1])
    for turn, nm in ((0, 'a0'), (45, 'a45'), (90, 'a90'), (135, 'a135'),
                     (180, 'a180'), (225, 'a225'), (270, 'a270'), (315, 'a315')):
        shots.append(('sock_%s' % nm, turn, 0.0, [0.0, cy, 0.0],
                      fit_unit(span_y * 1.04, 0.92)))
    # --- B 脚部（y<=0.13）
    fm = V[:, 1] <= 0.13
    flo, fhi = V[fm].min(0), V[fm].max(0)
    fcy = 0.5 * (flo[1] + fhi[1])
    fcx = 0.5 * (flo[0] + fhi[0])
    fspan = max(float(fhi[1] - flo[1]), float(fhi[0] - flo[0]), float(fhi[2] - flo[2])) * 1.15
    for turn, elev, nm in ((0, 0, 'b0'), (45, 0, 'b45'), (90, 0, 'b90'),
                           (180, 0, 'b180'), (270, 0, 'b270'), (0, -78, 'bsole')):
        shots.append(('foot_%s' % nm, turn, elev, [fcx, fcy, 0.0], fit_unit(fspan, 0.92)))
    # --- C 踝口（y 0.08..0.20）
    am = (V[:, 1] >= 0.08) & (V[:, 1] <= 0.20)
    alo, ahi = V[am].min(0), V[am].max(0)
    acy = 0.5 * (alo[1] + ahi[1])
    aspan = max(float(ahi[1] - alo[1]), float(ahi[0] - alo[0]), float(ahi[2] - alo[2])) * 1.15
    for turn, nm in ((0, 'c0'), (60, 'c60'), (135, 'c135'), (180, 'c180'), (270, 'c270')):
        shots.append(('ankle_%s' % nm, turn, 0.0, [0.0, acy, 0.0], fit_unit(aspan, 0.92)))
    # --- D 袜口细节（整袜上段：y > 0.24 的两侧袜口）
    for side, sgn, nm in (('L', -1, 'dL'), ('R', 1, 'dR')):
        m = (V[:, 1] > 0.24) & (np.sign(V[:, 0]) == sgn)
        if m.sum() < 20:
            continue
        slo, shi = V[m].min(0), V[m].max(0)
        cyy = 0.5 * (slo[1] + shi[1])
        cx = 0.5 * (slo[0] + shi[0])
        ssp = max(float(shi[1] - slo[1]), float(shi[0] - slo[0])) * 1.25
        for turn, tnm in ((0, 'front'), (90 if sgn < 0 else 270, 'side'), (180, 'back')):
            shots.append(('cuff_%s_%s' % (nm, tnm), turn, 0.0, [cx, cyy, 0.0],
                          fit_unit(ssp, 0.92)))

    report = []
    for name, turn, elev, target, unit in shots:
        cam = ShotCam(name, turn, target, unit, elev)
        png = os.path.join(OUT, name + '.png')
        info = compose(sample, refs, cam, 'game', png, snap, None, None, None)
        print('%-18s turn %5.1f elev %5.1f  bbox=%s px=%d' % (
            name, turn, elev, info['bbox'], info['pixels']))
        report.append({'name': name, 'png': os.path.relpath(png, REPO), 'turn': turn,
                       'elev': elev, 'target': cam.describe()['target'], 'unit': unit,
                       'bbox': info['bbox'], 'pixels': info['pixels']})
    json.dump({'snapshot': os.path.relpath(SNAP, REPO), 'site': site['id'], 'size': [W, H],
               'shots': report},
              open(os.path.join(OUT, 'shots.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('saved %d shots -> %s' % (len(report), OUT))


if __name__ == '__main__':
    main()
