# -*- coding: utf-8 -*-
"""Paint the leaked skin pixels (body +0.5 mm) on the +0 mm render, cropped to the legs."""
import numpy as np
from PIL import Image

SKIN = np.array([228, 196, 180], float)
VIEWS = ["legs", "legL", "legR"]
OUT = "work/view/legs/leak_10_map.png"


def load(mm, view):
    tag = "skin_%02d" % int(mm * 10)
    p = "work/view/legs/%s_%s/%s_%s.png" % (tag, view, tag, view)
    return np.asarray(Image.open(p).convert("RGB"))


def main():
    tiles = []
    for v in VIEWS:
        base = load(0.0, v)
        moved = load(1.0, v)
        foot = ~np.all(base > 245, axis=2) & ~np.all(np.abs(base.astype(float) - SKIN) < 6, axis=2)
        leak = foot & np.all(np.abs(moved.astype(float) - SKIN) < 6, axis=2)
        img = base.copy()
        img[leak] = [0, 200, 255]
        ys, xs = np.nonzero(foot)
        y0, y1 = ys.min(), ys.max()
        x0, x1 = max(xs.min() - 20, 0), min(xs.max() + 20, img.shape[1])
        crop = Image.fromarray(img[y0:y1, x0:x1]).resize(
            ((x1 - x0) * 2, (y1 - y0) * 2), Image.NEAREST)
        tiles.append(crop)
        print(v, "leaked px", int(leak.sum()), "crop", crop.size)
    w = sum(t.width for t in tiles) + 20 * (len(tiles) - 1)
    h = max(t.height for t in tiles)
    sheet = Image.new("RGB", (w, h), (255, 255, 255))
    x = 0
    for t in tiles:
        sheet.paste(t, (x, 0))
        x += t.width + 20
    sheet.save(OUT)
    print("->", OUT, sheet.size)


if __name__ == "__main__":
    main()
