# -*- coding: utf-8 -*-
"""Stack crops of bridge shots side by side for A/B reading.

  python tools/img_sheet.py out.jpg "out/bridge/roundN" <name1> <name2> ... --box 420,150,900,620
"""
import os
import sys

from PIL import Image, ImageDraw


def main(out, d, names, box, scale=1.0, cols=3):
    crops = []
    for n in names:
        p = os.path.join(d, n + '.png')
        im = Image.open(p).convert('RGB')
        c = im.crop(box)
        if scale != 1.0:
            c = c.resize((int(c.width * scale), int(c.height * scale)), Image.LANCZOS)
        crops.append((n, c))
    w, h = crops[0][1].size
    rows = (len(crops) + cols - 1) // cols
    sheet = Image.new('RGB', (w * cols, (h + 18) * rows), (30, 30, 30))
    dr = ImageDraw.Draw(sheet)
    for i, (n, c) in enumerate(crops):
        x = (i % cols) * w
        y = (i // cols) * (h + 18)
        sheet.paste(c, (x, y + 18))
        dr.text((x + 4, y + 3), n, fill=(255, 220, 120))
    sheet.save(out)
    print('wrote', out, sheet.size)


if __name__ == '__main__':
    a = sys.argv[1:]
    out, d = a[0], a[1]
    names = []
    box = (400, 140, 900, 620)
    scale = 1.0
    cols = 3
    i = 2
    while i < len(a):
        if a[i] == '--box':
            box = tuple(int(x) for x in a[i + 1].split(','))
            i += 2
        elif a[i] == '--scale':
            scale = float(a[i + 1])
            i += 2
        elif a[i] == '--cols':
            cols = int(a[i + 1])
            i += 2
        else:
            names.append(a[i])
            i += 1
    main(out, d, names, box, scale, cols)