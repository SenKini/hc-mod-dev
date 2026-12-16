# -*- coding: utf-8 -*-
"""把 preview/game/*.png 拼成 3 张总览图（带标注）。"""
import os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..', '..'))
D = os.path.join(REPO, 'dist', 'Sparkle_Socks', 'preview', 'game')

SHEETS = {
    'sheet_01_whole.png': [
        ('sock_a0', '0 deg front'), ('sock_a45', '45 deg'), ('sock_a90', '90 deg side'),
        ('sock_a135', '135 deg'), ('sock_a180', '180 deg back'), ('sock_a225', '225 deg'),
        ('sock_a270', '270 deg side'), ('sock_a315', '315 deg'),
    ],
    'sheet_02_foot.png': [
        ('foot_b0', 'foot 0 front'), ('foot_b45', 'foot 45'), ('foot_b90', 'foot 90'),
        ('foot_b180', 'foot 180 back'), ('foot_b270', 'foot 270'), ('foot_bsole', 'sole -78'),
    ],
    'sheet_03_ankle_cuff.png': [
        ('ankle_c0', 'ankle 0'), ('ankle_c60', 'ankle 60'), ('ankle_c135', 'ankle 135'),
        ('ankle_c180', 'ankle 180 back'), ('ankle_c270', 'ankle 270'),
        ('cuff_dL_front', 'short-cuff front'), ('cuff_dL_back', 'short-cuff back'),
        ('cuff_dR_front', 'long-cuff front'), ('cuff_dR_side', 'long-cuff side'),
        ('cuff_dR_back', 'long-cuff back'),
    ],
}
CELL = 512


def main():
    for name, items in SHEETS.items():
        cols = 4 if len(items) > 6 else 3
        rows = (len(items) + cols - 1) // cols
        img = Image.new('RGB', (cols * CELL, rows * CELL), (255, 255, 255))
        dr = ImageDraw.Draw(img)
        for k, (stem, label) in enumerate(items):
            p = os.path.join(D, stem + '.png')
            im = Image.open(p).convert('RGB').resize((CELL, CELL), Image.LANCZOS)
            x, y = (k % cols) * CELL, (k // cols) * CELL
            img.paste(im, (x, y))
            dr.rectangle([x, y, x + 170, y + 20], fill=(0, 0, 0))
            dr.text((x + 4, y + 4), '%s  %s' % (label, stem), fill=(255, 255, 255))
        img.save(os.path.join(D, name))
        print('saved', name, img.size)


if __name__ == '__main__':
    main()
