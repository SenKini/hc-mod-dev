# -*- coding: utf-8 -*-
"""Build the Hanabi character card on the native route (head 845060 = stock mesh + stock shape table).

Carries: fitted shapeValueFace (51), pale skin, and Hanabi-like parametric makeup (thin brow,
red almond lower lash, pink iris, teardrop mole). The face shape comes from out/hc/fit2; the
makeup uses the game's own type libraries (see out/scratch/makeup contact sheets). Unique source
art (four-petal iris light, exact almond sweep) needs custom makeup texture items - see docs 26C.

Usage:
  python tools/face_card_hanabi.py --base out/scratch/card/base.png --shape out/hc/fit2 \
      --out dist/Hanabi_Native/Hanabi_native.png
"""
import argparse
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import face_card as fc

PINK = [0.969, 0.557, 0.808, 1.0]      # F78ECE iris body
RING = [0.255, 0.004, 0.114, 1.0]      # 41011D outer ring
PURPLE = [0.400, 0.259, 0.443, 1.0]    # 664271 upper shadow
PEACH = [0.996, 0.780, 0.706, 1.0]     # FEC7B4 inner petal light
RED = [0.725, 0.180, 0.220, 1.0]       # B92E38 lower lash
TEAR = [0.875, 0.137, 0.188, 1.0]      # DF2330 teardrop
BROW = [0.420, 0.240, 0.200, 1.0]


def hanabi_pupil(src):
    p = dict(src)
    p.update(id=5, overId=3, baseColor=PINK, subColor=RING,
             gradBlend=0.34, gradOffsetY=0.41, gradScale=0.50,
             eyeGradColor=PURPLE, eyeGradPosition=0.62, eyeGradSize=0.68,
             eye01Color=PEACH, eye02Color=PURPLE, eye03Color=[1.0, 0.90, 0.95, 1.0],
             pupil01Color=RING, pupil02Color=[0.996, 0.78, 0.706, 0.5],
             pupil03Color=[0.97, 0.80, 0.98, 0.0])
    hl = []
    for h in src.get("highlightInfos", []):
        h = dict(h)
        h["color"] = [1.0, 0.92, 0.95, h["color"][3]]
        hl.append(h)
    p["highlightInfos"] = hl
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--shape", default="out/hc/fit2")
    ap.add_argument("--head-id", type=int, default=845060)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    c = fc.parse(open(a.base, "rb").read())
    r = c["rec0"]
    r["shapeValueFace"] = fc.full_shape(a.shape)
    r["headId"] = a.head_id
    r["eyebrowId"] = 1
    r["eyebrowWidth"] = 0.5
    r["eyebrowHeight"] = 0.40
    r["eyebrowColor"] = BROW
    r["eyebrowColor2"] = [0.55, 0.35, 0.30, 0.30]
    r["eyelineUpId"] = 4
    r["eyelineUpWeight"] = 1.0
    r["eyelineDownId"] = 9
    r["eyelineColor"] = [0.09, 0.05, 0.07, 1.0]
    r["eyelineColor2"] = [0.12, 0.06, 0.09, 1.0]
    r["eyelineColor3"] = [0.18, 0.07, 0.10, 1.0]
    r["whiteId"] = 2
    r["whiteBaseColor"] = [1.0, 1.0, 1.0, 1.0]
    r["whiteSubColor"] = [0.85, 0.88, 1.0, 1.0]
    r["pupilWidth"] = 0.40
    r["pupilHeight"] = 0.45
    r["pupil"] = [hanabi_pupil(r["pupil"][0]), hanabi_pupil(r["pupil"][1])]
    r["moleInfo"] = {"layoutID": 0, "ID": 0, "color": TEAR, "layout": [0.62, 0.55, 0.18, 0.5]}
    r["lipLineId"] = 0
    import msgpack
    rec1 = msgpack.unpackb(c["rec1_raw"], raw=False)
    rec1["skinMainColor"] = [1.0, 0.93, 0.90, 1.0]
    c["rec1_raw"] = msgpack.packb(rec1, use_single_float=True)
    out = fc.build(c, r)
    c2 = fc.parse(out)
    assert c2["rec0"]["headId"] == a.head_id
    assert len(c2["rec0"]["shapeValueFace"]) == 51
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    open(a.out, "wb").write(out)
    print("wrote %s  %d B  headId=%d" % (a.out, len(out), a.head_id))


if __name__ == "__main__":
    main()