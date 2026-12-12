# -*- coding: utf-8 -*-
"""Measure how much surface detail a rendered shot carries (fabric-vs-plastic read).

Same camera, same character, only the worn garment differs, so the skin band cancels out;
what changes is how much fine structure and specular the cloth puts on screen.

  python tools/img_detail.py shots a.png b.png [more.png ...] [--region x0,y0,x1,y1]

Reported per image (restricted to the region):
  hf      mean |Laplacian| of luminance / mean luminance  -> fine fabric structure
  hf_hp   mean |Laplacian| after subtracting a 9px box blur (band-passed) / mean
  spec    % pixels whose luminance is above p99 of the whole set (specular sparks)
  sat     mean HSV saturation of the cloth pixels
  mean    mean luminance

The point is relative comparison, not absolute values: a painted flat surface reads
hf ~ 0.015, a stock garment with a real normal map reads 0.03+.
"""
import argparse
import sys

import numpy as np
from PIL import Image, ImageFilter


def load(path):
    a = np.asarray(Image.open(path).convert('RGB'), np.float32) / 255.0
    return a


def box_blur(g, k):
    img = Image.fromarray(np.clip(g * 255.0, 0, 255).astype(np.uint8), 'L')
    return np.asarray(img.filter(ImageFilter.BoxBlur(k // 2)), np.float32) / 255.0


def region_of(shape, box):
    h, w = shape[:2]
    if box is None:
        return 0, 0, w, h
    x0, y0, x1, y1 = box
    return max(0, x0), max(0, y0), min(w, x1), min(h, y1)


def laplacian(g):
    l = -4.0 * g
    l[1:, :] += g[:-1, :]
    l[:-1, :] += g[1:, :]
    l[:, 1:] += g[:, :-1]
    l[:, :-1] += g[:, 1:]
    return l


def stats(path, box):
    rgb = load(path)
    x0, y0, x1, y1 = region_of(rgb.shape, box)
    sub = rgb[y0:y1, x0:x1]
    lum = sub[:, :, 0] * 0.299 + sub[:, :, 1] * 0.587 + sub[:, :, 2] * 0.114
    mean = float(lum.mean())
    lap = np.abs(laplacian(lum))
    hf = float(lap.mean() / max(mean, 1e-6))
    hp = lum - box_blur(lum, 9)
    hf_hp = float(np.abs(hp).mean() / max(mean, 1e-6))
    mx = sub.max(axis=2)
    mn = sub.min(axis=2)
    sat = float(((mx - mn) / np.maximum(mx, 1e-6)).mean())
    return dict(path=path, mean=mean, hf=hf, hf_hp=hf_hp, sat=sat, lum=lum)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('paths', nargs='+')
    ap.add_argument('--region', default=None, help='x0,y0,x1,y1')
    ap.add_argument('--spec-pct', type=float, default=99.0)
    a = ap.parse_args(argv)
    box = [int(v) for v in a.region.split(',')] if a.region else None
    rows = [stats(p, box) for p in a.paths]
    alllum = np.concatenate([r['lum'].ravel() for r in rows])
    thr = float(np.percentile(alllum, a.spec_pct))
    print('%-38s %7s %7s %7s %7s %7s' % ('image', 'mean', 'hf', 'hf_hp', 'spec%', 'sat'))
    for r in rows:
        spec = 100.0 * float((r['lum'] > thr).mean())
        print('%-38s %7.3f %7.4f %7.4f %7.2f %7.3f' % (r['path'].split('/')[-1].split('\\')[-1],
                                                       r['mean'], r['hf'], r['hf_hp'], spec, r['sat']))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
