# -*- coding: utf-8 -*-
"""重出 dist/Sparkle_Socks/preview 的交付预览图（素体 + FINAL5 + 新图集，离线中间件逐像素渲染）。

用法：python tools/sock_shell/shell_preview.py
输出 dist/Sparkle_Socks/preview/{01_legs_f,02_foot_side,04_ankle_l,04_atlas,05_cmp_source_ankle}.png
"""
import os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
from mw.core import mesh as hm  # noqa: E402
import tex_render as tr  # noqa: E402

OUT = os.path.join(REPO, 'out', 'scratch', 'sock_foot')
PREV = os.path.join(REPO, 'dist', 'Sparkle_Socks', 'preview')
SRC_TEX = os.path.join(OUT, '..', 'sock_fresh', 'tex', 'mat_衣服.png')
NEW_TEX = os.path.join(OUT, 'tex_new.png')
SKIN = np.array([228, 196, 180], float)

VIEWS = {
    'legs': ((0.0, 0.45, 0.95), (0.0, 0.28, 0.0), 30.0),
    'footside': ((-0.42, 0.14, 0.22), (-0.09, 0.07, 0.02), 26.0),
    'ankleL': ((-0.42, 0.42, 0.52), (-0.085, 0.17, 0.0), 26.0),
}


def main():
    body = hm.load_npz(os.path.join(REPO, 'work', 'verify', 'body.npz'))
    F = np.load(os.path.join(OUT, 'FINAL5.npz'))
    S = np.load(os.path.join(OUT, 'src_flatfoot.npz'))
    atlas = np.asarray(Image.open(NEW_TEX).convert('RGB'), float)
    atlas_s = np.asarray(Image.open(SRC_TEX).convert('RGB'), float)
    P = F['pos']; T = F['tri']; UV = F['uv']

    for name, fn in (('legs', '01_legs_f.png'), ('footside', '02_foot_side.png'),
                     ('ankleL', '04_ankle_l.png')):
        eye, tgt, fov = VIEWS[name]
        img = tr.render([(body['V'], body['T'], None, SKIN, None),
                         (P, T, UV, np.array([200., 200, 200]), None)],
                        np.asarray(eye), np.asarray(tgt), fov, 1024, 1024, atlas=atlas)
        Image.fromarray(img).save(os.path.join(PREV, fn))
        print('saved preview', fn)

    Image.fromarray(np.array(Image.open(NEW_TEX).convert('RGB'))).save(os.path.join(PREV, '04_atlas.png'))

    # ---- 05 三联：源(回平足、源图集) | 交付 | 差异(|Δ|>16 红)
    eye, tgt, fov = VIEWS['ankleL']
    a = tr.render([(np.asarray(S['pos'], float), np.asarray(S['tri'], int),
                    np.asarray(S['uv'], float), np.array([200., 200, 200]), None)],
                  np.asarray(eye), np.asarray(tgt), fov, 900, 900, atlas=atlas_s)
    b = tr.render([(P, T, UV, np.array([200., 200, 200]), None)],
                  np.asarray(eye), np.asarray(tgt), fov, 900, 900, atlas=atlas)
    d = np.abs(a.astype(int) - b.astype(int)).max(2)
    c = b.copy(); c[d > 16] = np.array([220, 30, 30])
    pan = np.full((926, 2700, 3), 255, np.uint8)
    pan[26:, 0:900] = a; pan[26:, 900:1800] = b; pan[26:, 1800:2700] = c
    im = Image.fromarray(pan); dr = ImageDraw.Draw(im)
    try:
        fnt = ImageFont.truetype('arial.ttf', 20)
    except Exception:
        fnt = ImageFont.load_default()
    dr.text((8, 3), 'source sock (flat-foot, source atlas)', fill=(0, 0, 0), font=fnt)
    dr.text((908, 3), 'delivery FINAL5 + tex_new', fill=(0, 0, 0), font=fnt)
    dr.text((1808, 3), 'diff |d|>16 px  (n=%d, %.1f%%)' % (int((d > 16).sum()), 100.0 * (d > 16).mean()),
            fill=(0, 0, 0), font=fnt)
    im.save(os.path.join(PREV, '05_cmp_source_ankle.png'))
    print('saved 05 cmp; diff px', int((d > 16).sum()), '%.2f%%' % (100.0 * (d > 16).mean()))


if __name__ == '__main__':
    main()
