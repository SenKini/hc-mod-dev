# -*- coding: utf-8 -*-
"""Pairwise A/B table for bridge shots: how much two shots differ, and only where it matters.

  python tools/img_ab.py --dir out/bridge/roundN --ref <ref.png> --cand <a.png> <b.png> ...

Diff is reported twice: over the whole frame and over the pixels that belong to the garment
(the reference shot's non-background, non-skin pixels), so a change that only touches skin
(pose/lighting drift) cannot be mistaken for a garment change.
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image


def load(p):
    return np.asarray(Image.open(p).convert('RGB'), np.float32) / 255.0


def skin_mask(rgb):
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    mx = rgb.max(axis=2)
    mn = rgb.min(axis=2)
    sat = (mx - mn) / np.maximum(mx, 1e-6)
    # HC skin sits high in red, mid sat, bright; background is flat grey (sat ~ 0)
    return (r > g + 0.04) & (r > b + 0.04) & (sat > 0.08) & (mx > 0.35)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', required=True)
    ap.add_argument('--ref', required=True)
    ap.add_argument('--cand', nargs='+', required=True)
    ap.add_argument('--region', default=None, help='x0,y0,x1,y1')
    a = ap.parse_args(argv)
    ref = load(os.path.join(a.dir, a.ref))
    if a.region:
        x0, y0, x1, y1 = [int(v) for v in a.region.split(',')]
    else:
        y0, y1, x0, x1 = 0, ref.shape[0], 0, ref.shape[1]
    sub = ref[y0:y1, x0:x1]
    grey = np.abs(sub[:, :, 0] - sub[:, :, 1]) + np.abs(sub[:, :, 1] - sub[:, :, 2]) < 0.02
    flatbg = (sub.max(axis=2) - sub.min(axis=2) < 0.01)
    body = (~flatbg) & (~skin_mask(sub))
    print('mask: garment-ish pixels %d / %d (%.1f%%), skin %d' % (
        body.sum(), body.size // 3, 100.0 * body.sum() / (body.size // 3), skin_mask(sub).sum()))
    print('%-26s %9s %9s %9s' % ('candidate', 'all', 'garment', 'maxabs'))
    for c in a.cand:
        im = load(os.path.join(a.dir, c))
        d = np.abs(im[y0:y1, x0:x1] - sub).mean(axis=2)
        print('%-26s %9.4f %9.4f %9.3f' % (
            c, d.mean(), d[body].mean() if body.any() else float('nan'), d.max()))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))