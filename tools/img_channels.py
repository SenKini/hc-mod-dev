# -*- coding: utf-8 -*-
"""Channel statistics of a texture, in the terms the cloth shader actually consumes.

  python tools/img_channels.py <tex.png>

Reports per-channel min/max/mean/std, then reconstructs the two candidate normal-map
encodings so it is visible which one carries the art:
  asAG : X=alpha, Y=green   (UnpackNormalmapRGorAG on D3D11 - what HC's cloth shader uses)
  asRG : X=red,   Y=green   (plain RGB normal map)
and prints the angle (degrees) each encoding deflects from (0,0,1).
"""
import sys

import numpy as np
from PIL import Image


def main(path):
    a = np.asarray(Image.open(path).convert('RGBA'), np.float32) / 255.0
    names = 'RGBA'
    print('%-4s %7s %7s %7s %8s' % ('ch', 'min', 'max', 'mean', 'std'))
    for i in range(4):
        c = a[:, :, i]
        print('%-4s %7.3f %7.3f %7.3f %8.5f' % (names[i], c.min(), c.max(), c.mean(), c.std()))

    def deflect(x, y):
        nx, ny = x * 2 - 1, y * 2 - 1
        nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0, 1))
        return np.degrees(np.arccos(np.clip(nz, -1, 1)))

    for tag, (x, y) in (('asAG', (a[:, :, 3], a[:, :, 1])), ('asRG', (a[:, :, 0], a[:, :, 1]))):
        d = deflect(x, y)
        print('%-6s tilt deg: mean=%.2f p50=%.2f p95=%.2f p99=%.2f max=%.2f' % (
            tag, d.mean(), np.percentile(d, 50), np.percentile(d, 95), np.percentile(d, 99), d.max()))
    # how much of the art is "alive" - fraction of texels that tilt more than 3 degrees
    d = deflect(a[:, :, 3], a[:, :, 1])
    print('asAG useful texels (>3 deg): %.2f%%' % (100.0 * (d > 3).mean()))
    d = deflect(a[:, :, 0], a[:, :, 1])
    print('asRG useful texels (>3 deg): %.2f%%' % (100.0 * (d > 3).mean()))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))