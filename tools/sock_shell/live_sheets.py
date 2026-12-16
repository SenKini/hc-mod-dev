# -*- coding: utf-8 -*-
"""桥接实拍图 → dist/Sparkle_Socks/preview/live/ 并拼 4 张总览。

用法：python tools/sock_shell/live_sheets.py [实拍目录]（默认 out/scratch/sock_live）
"""
import os
import shutil
import sys
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(REPO, 'out', 'scratch', 'sock_live')
DST = os.path.join(REPO, 'dist', 'Sparkle_Socks', 'preview', 'live')

SHEETS = {
    'live_sheet_01_whole.png': ['live_whole_%03d.png' % a for a in
                                (0, 45, 90, 135, 180, 225, 270, 315)],
    'live_sheet_02_foot_L.png': ['live_foot_L_%s.png' % s for s in
                                 ('000', '045', '090', '135', '180', '270', 'top', 'bot')],
    'live_sheet_03_foot_R.png': ['live_foot_R_%s.png' % s for s in
                                 ('000', '045', '090', '135', '180', '270', 'top', 'bot')],
    'live_sheet_04_cuff.png': ['live_cuff_knee_front.png', 'live_cuff_knee_side.png',
                               'live_cuff_knee_back.png', 'live_cuff_thigh_front.png',
                               'live_cuff_thigh_side.png', 'live_cuff_thigh_back.png'],
}
CELL_W, CELL_H = 640, 360


def main():
    os.makedirs(DST, exist_ok=True)
    for fn in sorted(os.listdir(SRC)):
        if fn.lower().endswith('.png'):
            shutil.copyfile(os.path.join(SRC, fn), os.path.join(DST, fn))
    for name, items in SHEETS.items():
        cols = 2 if len(items) <= 8 else 3
        rows = (len(items) + cols - 1) // cols
        img = Image.new('RGB', (cols * CELL_W, rows * CELL_H), (32, 32, 32))
        dr = ImageDraw.Draw(img)
        for k, fn in enumerate(items):
            im = Image.open(os.path.join(SRC, fn)).convert('RGB').resize((CELL_W, CELL_H), Image.LANCZOS)
            x, y = (k % cols) * CELL_W, (k // cols) * CELL_H
            img.paste(im, (x, y))
            dr.rectangle([x, y, x + 230, y + 18], fill=(0, 0, 0))
            dr.text((x + 4, y + 3), fn.replace('live_', '').replace('.png', ''), fill=(255, 255, 255))
        img.save(os.path.join(DST, name))
        print('saved', name, img.size)
    print('copied %d shots -> %s' % (
        len([f for f in os.listdir(DST) if f.startswith('live_')]), DST))


if __name__ == '__main__':
    main()
