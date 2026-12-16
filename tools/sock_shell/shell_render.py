# -*- coding: utf-8 -*-
"""用新图集渲染 FINAL5 多视角（逐像素 UV 采样，tools/tex_render.py 的光栅器）。

用法：python tools/sock_shell/shell_render.py [视角名 ...]（默认全部）
输出 out/scratch/sock_foot/RN_<视角>.png；接缝近景视角输出 SM_<视角>.png。
"""
import os, sys
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
OUT = os.path.join(REPO, 'out', 'scratch', 'sock_foot')
sys.path.insert(0, os.path.join(HERE, '..'))
import tex_render as tr  # noqa: E402

VIEWS = {
    'legs': ((0.0, 0.45, 0.95), (0.0, 0.28, 0.0), 30.0, 900),
    'Lside': ((-0.42, 0.14, 0.22), (-0.09, 0.07, 0.02), 26.0, 1000),
    'Lside2': ((-0.30, 0.10, -0.12), (-0.09, 0.06, 0.02), 26.0, 1000),
    'Lfront': ((-0.12, -0.35, 0.20), (-0.09, 0.04, 0.01), 26.0, 1000),
    'Lback': ((-0.05, 0.45, 0.18), (-0.09, 0.06, 0.02), 26.0, 1000),
    'Lsole': ((-0.09, -0.30, 0.28), (-0.09, 0.04, 0.0), 30.0, 1000),
    'Rside': ((0.42, 0.14, 0.22), (0.09, 0.07, 0.02), 26.0, 1000),
    'Rfront': ((0.12, -0.35, 0.20), (0.09, 0.04, 0.01), 26.0, 1000),
    'Rback': ((0.05, 0.45, 0.18), (0.09, 0.06, 0.02), 26.0, 1000),
    'Rsole': ((0.09, -0.30, 0.28), (0.09, 0.04, 0.0), 30.0, 1000),
    'Lankle': ((-0.30, 0.50, 0.42), (-0.085, 0.18, 0.0), 26.0, 1000),
    # 踝口接缝近景
    'seamL_a': ((-0.45, 0.14, 0.28), (-0.085, 0.112, 0.0), 10.0, 900),
    'seamL_b': ((-0.45, 0.14, -0.28), (-0.085, 0.112, 0.0), 10.0, 900),
    'seamL_c': ((-0.05, 0.17, 0.42), (-0.085, 0.112, 0.0), 10.0, 900),
    'seamL_d': ((-0.20, 0.50, 0.15), (-0.085, 0.112, 0.0), 10.0, 900),
}


def main():
    F = np.load(os.path.join(OUT, 'FINAL5.npz'))
    P = F['pos']; T = F['tri']; UV = F['uv']
    tex = np.asarray(Image.open(os.path.join(OUT, 'tex_new.png')).convert('RGB')).astype(np.float64)
    sel = sys.argv[1:] or list(VIEWS)
    for name in sel:
        eye, tgt, fov, size = VIEWS[name]
        img = tr.render([(P, T, UV, np.array([200.0, 200, 200]), None)],
                        np.asarray(eye), np.asarray(tgt), fov, size, size, atlas=tex)
        pre = 'SM' if name.startswith('seam') else 'RN'
        Image.fromarray(img).save(os.path.join(OUT, '%s_%s.png' % (pre, name)))
        print('saved', name)


if __name__ == '__main__':
    main()
