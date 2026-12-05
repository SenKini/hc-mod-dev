# -*- coding: utf-8 -*-
"""Skin leakage inside the sock's own footprint: pixels that were fabric at +0 mm and
become body once the body is pushed out."""
import subprocess
import sys

import numpy as np
from PIL import Image

PY = sys.executable
ATLAS = "work/socks/tex/tex_pad.png"
SOCK = "work/socks/pose_sock.npz"
SKIN = np.array([228, 196, 180], float)
VIEWS = ["legs", "legL", "legR"]


def shot(mm, view):
    tag = "skin_%02d" % int(mm * 10)
    out = "work/view/legs/%s_%s" % (tag, view)
    subprocess.run([PY, "-X", "utf8", "tools/tex_render.py", "--atlas", ATLAS,
                    "--body", "work/socks/pose_body_%04d.npz" % int(mm * 10),
                    "--sock", SOCK, "--views", view, "--size", "1100",
                    "--out", out, "--tag", tag], capture_output=True, text=True)
    img = np.asarray(Image.open("%s/%s_%s.png" % (out, tag, view)).convert("RGB")).astype(float)
    return img


def main():
    base = {v: shot(0.0, v) for v in VIEWS}
    footprint = {v: ~np.all(base[v] > 245, axis=2) & ~np.all(np.abs(base[v] - SKIN) < 6, axis=2)
                 for v in VIEWS}
    print("offset  fabric px  leaked px  leaked/footprint")
    for mm in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0):
        fab = leak = 0
        for v in VIEWS:
            img = base[v] if mm == 0.0 else shot(mm, v)
            f = footprint[v]
            is_skin = np.all(np.abs(img - SKIN) < 6, axis=2)
            leak += int((f & is_skin).sum())
            fab += int((f & ~is_skin).sum())
        print("  +%.1f mm  %8d  %8d   %5.2f %%" % (mm, fab, leak, 100.0 * leak / max(fab + leak, 1)))


if __name__ == "__main__":
    main()
