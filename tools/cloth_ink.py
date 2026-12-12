# -*- coding: utf-8 -*-
"""DetailMask candidates from a garment's own albedo: md.R = line, md.G = shadow, md2.R = second shading.

Stock garments prove the layout: their albedo is a near-white colour mask, the `...md` texture
carries every fold (green) and every seam line (red), and `...md2` carries a second broad
shading pass (red). A hand-made garment whose md is a flat placeholder has no shading ink at
all — that alone makes the cloth render as smooth plastic.

  python tools/cloth_ink.py <garment bundle> <outdir>
"""
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hc_tex import load_texprops  # noqa: E402


def blur(g, times, sigma_k=(1, 4, 6, 4, 1)):
    k = np.array(sigma_k, np.float32) / float(sum(sigma_k))
    for _ in range(times):
        g = np.apply_along_axis(lambda m: np.convolve(m, k, mode='same'), 0, g)
        g = np.apply_along_axis(lambda m: np.convolve(m, k, mode='same'), 1, g)
    return g


def norm01(x, lo, hi):
    return np.clip((x - lo) / max(hi - lo, 1e-6), 0, 1)


def pack(r, g):
    h, w = r.shape
    out = np.zeros((h, w, 4), np.uint8)
    out[:, :, 0] = np.clip(r * 255.0, 0, 255).astype(np.uint8)
    out[:, :, 1] = np.clip(g * 255.0, 0, 255).astype(np.uint8)
    out[:, :, 3] = 255
    return out


def main(bundle, outdir):
    os.makedirs(outdir, exist_ok=True)
    a = load_texprops(bundle)['t_cf_top_parker01'].astype(np.float32) / 255.0
    lum = a[:, :, 0] * 0.299 + a[:, :, 1] * 0.587 + a[:, :, 2] * 0.114

    # shadow: painted dark = shadow ink (same convention the stock mask uses)
    sm = blur(lum, 3)
    shade = 1.0 - norm01(sm, np.percentile(sm, 2), np.percentile(sm, 98))
    shade = np.clip(shade, 0, 1)

    # line: thin dark seams/edges. Difference of two blurs catches the painted linework
    # without copying the broad gradients that are already in the albedo.
    fine = blur(lum, 1)
    coarse = blur(lum, 6)
    edge = np.clip(coarse - fine, 0, None)
    edge = norm01(blur(edge, 1), np.percentile(edge, 92), np.percentile(edge, 99.7))

    Image.fromarray(pack(np.zeros_like(shade), shade)).save(os.path.join(outdir, 'md_g.png'))
    Image.fromarray(pack(edge, np.zeros_like(shade))).save(os.path.join(outdir, 'md_r.png'))
    Image.fromarray(pack(edge, shade)).save(os.path.join(outdir, 'md_gr.png'))
    Image.fromarray(pack(shade, np.zeros_like(shade))).save(os.path.join(outdir, 'md2_r.png'))
    print('shade mean=%.3f  edge mean=%.4f  edge>0.3: %.2f%%' % (shade.mean(), edge.mean(), (edge > 0.3).mean() * 100))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])