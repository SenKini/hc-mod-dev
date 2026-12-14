# -*- coding: utf-8 -*-
"""Deterministic registration of the panty: character scale + waist band + depth centre.

No search: the panty is a small band, so its placement is fully determined by three
anchors that can be read off the body -- the top edge must sit on the waist line, the
band must be centred on the body's hip depth, and the scale is the character scale that
the top needed (1.31; the hair needed 1.249, so the source model really is ~1/4 smaller
than the HC body).

The waist line is `cf_s_waist02` = 1.016, not the hip (0.947). The source panty's top
edge is 5.49 cm above the hip joint, which is the same place: 0.947 + 0.0549*1.31 = 1.019.
Anchoring it at 0.966 instead (5 cm low) buried the band 51 mm into the buttocks.
"""
import json
import sys

import numpy as np

sys.path.insert(0, "tools")
from mw.core import mesh as hm

S = float(sys.argv[4]) if len(sys.argv) > 4 else 1.31
WAIST_Y = float(sys.argv[5]) if len(sys.argv) > 5 else 1.016  # cf_s_waist02

g = hm.load_src(sys.argv[1])
b = hm.load_npz(sys.argv[2])
V = S * np.stack([g["V"][:, 0], g["V"][:, 2], -g["V"][:, 1]], axis=1)
T = g["T"]
# body depth centre at the hip band
by = b["V"][:, 1]
band = (by > 0.85) & (by < 0.95)
bz = 0.5 * (b["V"][band, 2].min() + b["V"][band, 2].max())
# garment depth centre at its own mid height
ymid = 0.5 * (V[:, 1].min() + V[:, 1].max())
gm = np.abs(V[:, 1] - ymid) < 0.02
gz = V[gm, 2].mean()

t = np.array([-0.5 * (V[:, 0].min() + V[:, 0].max()), WAIST_Y - V[:, 1].max(), bz - gz])
V2 = V + t
sq = hm.SurfaceQuery(b["V"], b["T"])
sd, cp, nrm, ti = sq.signed(V2)
d = np.linalg.norm(V2 - cp, axis=1)
pen = np.where(sd < 0, d, 0.0)
print("panty s=%.4f t=(%.4f, %.4f, %.4f)" % (S, *t))
print("  bbox y %.4f..%.4f  z %+.4f..%+.4f" % (V2[:, 1].min(), V2[:, 1].max(), V2[:, 2].min(), V2[:, 2].max()))
print("  penetrating %d (%.1f%%) max %.2f mm  median sd %.2f mm"
      % (int((pen > 0).sum()), 100 * (pen > 0).mean(), pen.max() * 1000, np.median(sd) * 1000))
json.dump({"s": S, "tx": float(t[0]), "ty": float(t[1]), "tz": float(t[2]),
           "order": "p_game = s*(x, z, -y) + t",
           "note": "character scale from the top's fit; waist band on y=%.3f; depth centred on the body's hip cross-section" % WAIST_Y},
          open(sys.argv[3], "w", encoding="utf-8"), indent=1)
print("  wrote", sys.argv[3])
