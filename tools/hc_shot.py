"""截取游戏客户区（或其中一块）并标注坐标尺，供人工/视觉核对。

用法:
  python tools/hc_shot.py out.png                        # 全屏原尺寸
  python tools/hc_shot.py out.png --box 0,0,700,90       # 局部 1:1
  python tools/hc_shot.py out.png --box 1500,0,1920,120 --zoom 2
  python tools/hc_shot.py out.png --ruler 50             # 每 50 px 一条绿线并标坐标
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image, ImageDraw  # noqa: E402

import hc_ui as u  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--box", default="")
    ap.add_argument("--zoom", type=float, default=1.0)
    ap.add_argument("--ruler", type=int, default=0)
    ap.add_argument("--grid", type=int, default=0)
    ap.add_argument("--delay", type=float, default=0.0)
    args = ap.parse_args()

    u.set_dpi_aware()
    hwnd = u.find_window()
    if args.delay:
        import time

        time.sleep(args.delay)
    img, _cr = u.capture(hwnd)
    ox = oy = 0
    if args.box:
        x0, y0, x1, y1 = (int(v) for v in args.box.split(","))
        img = img.crop((x0, y0, x1, y1))
        ox, oy = x0, y0
    if args.zoom != 1.0:
        img = img.resize((int(img.width * args.zoom), int(img.height * args.zoom)), Image.LANCZOS)
    d = ImageDraw.Draw(img)
    step = args.ruler or args.grid
    if step:
        for y in range(0, img.height, step):
            real = oy + int(y / args.zoom)
            d.line([(0, y), (26, y)], fill=(0, 255, 0), width=1)
            d.text((28, y - 5), str(real), fill=(0, 255, 0))
        for x in range(0, img.width, step):
            real = ox + int(x / args.zoom)
            d.line([(x, 0), (x, 22)], fill=(0, 160, 255), width=1)
            d.text((x + 2, 24), str(real), fill=(0, 160, 255))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    img.save(args.out)
    print(f"{args.out} {img.size} origin=({ox},{oy})")


if __name__ == "__main__":
    main()
