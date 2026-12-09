# -*- coding: utf-8 -*-
"""Lay the bridge head shots next to the source-model renders, scale-matched, for item-by-item review.

Both sides are rendered on a flat 50% grey background, so the head silhouette is found by
thresholding away the background and each panel is cropped to that silhouette and scaled to a
common height - without this the two sides differ in scale and every feature comparison lies.

Usage
-----
  python tools/head_compare.py --src out\\scratch\\srcref_wide --game out\\bridge\\round7 ^
      --views front=front,three=three,side=left --out out\\compare\\hanabi_front_three_side.png
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

BG = 128
PAD = 0.06
HEIGHT = 700


def silhouette(img):
    a = np.asarray(img.convert("RGB")).astype(np.int16)
    mask = (np.abs(a - BG).max(axis=2) > 8)
    ys, xs = np.where(mask)
    if len(ys) == 0:
        return (0, 0, img.width, img.height)
    return (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)


def crop_scaled(path, height):
    img = Image.open(path).convert("RGB")
    x0, y0, x1, y1 = silhouette(img)
    px = int((x1 - x0) * PAD)
    py = int((y1 - y0) * PAD)
    box = (max(0, x0 - px), max(0, y0 - py), min(img.width, x1 + px), min(img.height, y1 + py))
    img = img.crop(box)
    w = int(round(img.width * height / img.height))
    return img.resize((w, height), Image.LANCZOS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="directory of source renders")
    ap.add_argument("--game", required=True, help="directory of bridge shots")
    ap.add_argument("--views", required=True, help="label=srcname:gamename,... e.g. front=front:g_front")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    pairs = []
    for spec in a.views.split(","):
        label, _, rest = spec.partition("=")
        src_name, _, game_name = rest.partition(":")
        pairs.append((label, os.path.join(a.src, src_name + ".png"), os.path.join(a.game, game_name + ".png")))

    panels = []
    for label, sp, gp in pairs:
        for path in (sp, gp):
            if not os.path.exists(path):
                sys.exit("missing %s" % path)
        panels.append((label, crop_scaled(sp, HEIGHT), crop_scaled(gp, HEIGHT)))

    cell_w = max(max(s.width, g.width) for _l, s, g in panels) + 40
    gap = 24
    row_h = HEIGHT + 54
    out_w = cell_w * 2 + gap + 40
    out_h = row_h * len(panels) + 20
    canvas = Image.new("RGB", (out_w, out_h), (30, 30, 32))
    d = ImageDraw.Draw(canvas)
    d.text((20, 8), "SOURCE (.blend, flat texture)", fill=(220, 220, 220))
    d.text((20 + cell_w + gap, 8), "IN GAME (bridge head crop)", fill=(220, 220, 220))
    for i, (label, s, g) in enumerate(panels):
        y = 40 + i * row_h
        d.text((20, y), label, fill=(255, 210, 120))
        for j, im in enumerate((s, g)):
            x = 20 + j * (cell_w + gap) + (cell_w - im.width) // 2
            canvas.paste(im, (x, y + 22))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    canvas.save(a.out)
    print("WROTE %s %dx%d" % (a.out, canvas.width, canvas.height))


if __name__ == "__main__":
    main()