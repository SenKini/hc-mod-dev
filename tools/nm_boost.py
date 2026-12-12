# -*- coding: utf-8 -*-
"""Re-scale a cloth normal map's relief and re-encode it in the layout the shader reads.

HC's cloth shader unpacks `_Normal_map` with the DXT5nm convention: X in the alpha channel,
Y in green (red/blue are dummies). A normal map authored for that layout can be strengthened
by scaling X/Y and renormalising, which keeps every painted fold but makes it catch light the
way the game's own garments do.

  # how strong is it now / how strong should it be?
  python tools/nm_boost.py stats <nm.png>
  # scale to a target tilt (degrees at p95, taken from a vanilla garment) for a runtime A/B
  python tools/nm_boost.py scale <in.png> <out.png> --p95 <vanilla p95>
  # plain multiplier
  python tools/nm_boost.py scale <in.png> <out.png> --gain 1.9
"""
import argparse
import sys

import numpy as np
from PIL import Image


def decode(path):
    """-> (x, y) in [-1,1], taken from the channels the shader uses (A=X, G=Y)."""
    a = np.asarray(Image.open(path).convert('RGBA'), np.float32) / 255.0
    return a[:, :, 3] * 2.0 - 1.0, a[:, :, 1] * 2.0 - 1.0


def tilt_deg(x, y):
    nz = np.sqrt(np.clip(1.0 - x * x - y * y, 0, 1))
    return np.degrees(np.arccos(np.clip(nz, -1, 1)))


def encode(x, y, path):
    n = np.sqrt(x * x + y * y + 1.0)
    x, y = x / n, y / n
    nz = np.sqrt(np.clip(1.0 - x * x - y * y, 0, 1))
    out = np.empty(x.shape + (4,), np.uint8)
    out[:, :, 0] = 255                                     # dummy, matches stock
    out[:, :, 1] = np.clip((y * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    out[:, :, 2] = out[:, :, 1]
    out[:, :, 3] = np.clip((x * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    Image.fromarray(out).save(path)


def pct(v, p):
    return float(np.percentile(v, p))


def main(argv):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('stats')
    s.add_argument('png')
    c = sub.add_parser('scale')
    c.add_argument('png')
    c.add_argument('out')
    c.add_argument('--gain', type=float, default=None)
    c.add_argument('--p95', type=float, default=None, help='target tilt in degrees at p95')
    a = ap.parse_args(argv)

    x, y = decode(a.png)
    t = tilt_deg(x, y)
    if a.cmd == 'stats':
        print('%-22s mean=%.2f p50=%.2f p95=%.2f p99=%.2f max=%.2f  >3deg=%.1f%%' % (
            a.png.split('/')[-1].split('\\')[-1], t.mean(), pct(t, 50), pct(t, 95), pct(t, 99),
            t.max(), 100.0 * (t > 3).mean()))
        return 0

    if a.gain is None and a.p95 is None:
        sys.exit('need --gain or --p95')
    if a.p95 is not None:
        cur = pct(t, 95)
        gain = np.tan(np.radians(a.p95)) / max(np.tan(np.radians(cur)), 1e-6)
        print('p95 %.2f deg -> %.2f deg : gain %.3f' % (cur, a.p95, gain))
    else:
        gain = a.gain
    x2, y2 = x * gain, y * gain
    mag = np.sqrt(x2 * x2 + y2 * y2)
    over = mag > 0.98
    if over.any():                        # keep the slopes, clamp the magnitude
        k = np.where(over, 0.98 / np.maximum(mag, 1e-6), 1.0)
        x2, y2 = x2 * k, y2 * k
        print('clamped %d texels (%.2f%%)' % (int(over.sum()), 100.0 * over.mean()))
    t2 = tilt_deg(x2, y2)
    print('tilt: mean %.2f -> %.2f, p95 %.2f -> %.2f, p99 %.2f -> %.2f' % (
        t.mean(), t2.mean(), pct(t, 95), pct(t2, 95), pct(t, 99), pct(t2, 99)))
    encode(x2, y2, a.out)
    print('wrote', a.out)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))