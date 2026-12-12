# -*- coding: utf-8 -*-
"""Add fabric-sized grain to a cloth normal map, calibrated against the game's own garments.

Measured on the installed garments (energy of the sub-4px component of the tangent-space
normal, `tools/nm_boost.py grain`), the vanilla tops land in 0.045~0.12 and a painted-only
normal map lands around 0.02~0.03. The gap is not about fold depth: the folds are there, the
*fabric* is not — nothing at the 1-3 texel scale to catch the light, which is exactly the
"airbrushed plastic" read. This tool keeps the painted folds and adds a calibrated
small-scale perturbation on top, in the layout the shader reads (A=X, G=Y).

  python tools/nm_grain.py in.png out.png --target <vanilla baseline, e.g. 0.048> [--aniso 3] [--seed 7]
"""
import argparse
import sys

import numpy as np
from PIL import Image, ImageFilter

from nm_boost import decode, encode, tilt_deg


def value_noise(h, w, cell, rng):
    """Tileable multi-octave value noise, roughly unit RMS."""
    acc = np.zeros((h, w), np.float32)
    amp = 1.0
    total = 0.0
    c = max(2, int(cell))
    while c < min(h, w) // 2:
        gh, gw = max(2, h // c), max(2, w // c)
        grid = rng.standard_normal((gh, gw)).astype(np.float32)
        img = Image.fromarray(((grid - grid.min()) / (np.ptp(grid) + 1e-6) * 255).astype(np.uint8), 'L')
        up = np.asarray(img.resize((w, h), Image.BICUBIC), np.float32) / 255.0
        up = up - up.mean()
        acc += up * amp
        total += amp
        amp *= 0.55
        c = int(c * 2.1)
    acc /= max(total, 1e-6)
    s = acc.std()
    return acc / s if s > 1e-6 else acc


def grain_metric(x, y, radius=1.5):
    def blur(g):
        im = Image.fromarray(np.clip((g * 0.5 + 0.5) * 255, 0, 255).astype(np.uint8), 'L')
        return np.asarray(im.filter(ImageFilter.GaussianBlur(radius)), np.float32) / 255.0 * 2 - 1
    bx, by = blur(x), blur(y)
    return float(np.sqrt(((x - bx) ** 2 + (y - by) ** 2).mean()))


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('inp')
    ap.add_argument('out')
    ap.add_argument('--target', type=float, default=0.048, help='target grain energy (see docstring)')
    ap.add_argument('--aniso', type=float, default=1.0, help='>1 stretches the grain vertically (weave)')
    ap.add_argument('--cell', type=float, default=1.4, help='noise cell size in texels')
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--gain', type=float, default=1.0, help='scale the existing fold relief too')
    a = ap.parse_args(argv)

    x, y = decode(a.inp)
    h, w = x.shape
    print('in  : grain=%.4f  tilt mean=%.2f p95=%.2f' % (grain_metric(x, y), tilt_deg(x, y).mean(),
                                                          np.percentile(tilt_deg(x, y), 95)))
    rng = np.random.default_rng(a.seed)

    cell = a.cell
    if a.aniso > 1.0:
        gh = max(2, int(h / (cell * a.aniso)))
        gw = max(2, int(w / cell))
        grid = rng.standard_normal((gh, gw)).astype(np.float32)
        img = Image.fromarray(((grid - grid.min()) / (np.ptp(grid) + 1e-6) * 255).astype(np.uint8), 'L')
        up = np.asarray(img.resize((w, h), Image.BICUBIC), np.float32) / 255.0
        gx = up - up.mean()
        gx /= max(gx.std(), 1e-6)
        gy = value_noise(h, w, max(2.0, cell * 2.2), rng) * 0.6
    else:
        gx = value_noise(h, w, cell, rng)
        gy = value_noise(h, w, cell, rng)

    x0, y0 = x * a.gain, y * a.gain
    base = grain_metric(x0, y0)
    print('base after gain: grain=%.4f  (target %.4f)' % (base, a.target))
    if base >= a.target:
        print('already at or above target; writing unchanged relief')
        k = 0.0
    else:
        # energy adds in quadrature for independent fields
        need = np.sqrt(max(a.target ** 2 - base ** 2, 0.0))
        probe_x, probe_y = x0 + gx * 1.0, y0 + gy * 1.0
        k = need / max(grain_metric(probe_x, probe_y) - base, 1e-6)
        k = float(np.clip(k, 0.0, 4.0))
        print('grain amplitude k=%.3f' % k)
    gx, gy = gx * k, gy * k

    x2, y2 = x0 + gx, y0 + gy
    mag = np.sqrt(x2 * x2 + y2 * y2)
    over = mag > 0.985
    if over.any():
        f = np.where(over, 0.985 / np.maximum(mag, 1e-6), 1.0)
        x2, y2 = x2 * f, y2 * f
        print('clamped %.2f%% texels' % (100.0 * over.mean()))
    print('out : grain=%.4f  tilt mean=%.2f p95=%.2f' % (grain_metric(x2, y2), tilt_deg(x2, y2).mean(),
                                                          np.percentile(tilt_deg(x2, y2), 95)))
    encode(x2, y2, a.out)
    print('wrote', a.out)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))