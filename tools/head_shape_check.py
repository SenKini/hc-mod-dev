# -*- coding: utf-8 -*-
"""Cross-check the decoded shape table against the in-game probe.

Model to verify: bone b's local TRS = table_b(slot) where slot = round(v*24) interpolated linearly,
v being the value of the one slider that drives b, plus a constant offset from the other sliders.

The probe varied slider i over v in {0,.25,.5,.75,1} with all other sliders held at the character's
saved values, so for every (bone, slider) pair we can compare *differences* against the table
differences and thereby (a) confirm the interpolation law and (b) recover slider -> bone.
"""
import json
import math
import numpy as np

TABLE = json.load(open("out/hc/shape/anm_head_decode.json", encoding="utf-8"))
PROBE = "out/hc/shape/shape_probe.txt"

tab = {}
for b in TABLE:
    tab[b["bone"]] = np.array([list(p) + list(s) for _f, _i, p, r, s in b["recs"]])  # (25,6) pos+scl

orig = None
steps = {}
bones = []
for ln in open(PROBE, encoding="utf-8").read().splitlines():
    if ln.startswith("orig "):
        orig = np.array([float(x) for x in ln.split()[1].split(",")])
    elif ln.startswith("step "):
        a = ln.split(); cur = (int(a[1]), float(a[2]))
        steps[cur] = {}
    elif ln.startswith("b "):
        a = ln.split()
        if len(a) < 7:
            continue
        pos = [float(x) for x in a[4].split(",")]
        scl = [float(x) for x in a[6].split(",")]
        steps[cur][a[2]] = np.array(pos + scl)
        if a[2] not in bones:
            bones.append(a[2])

vals = [0.0, 0.25, 0.5, 0.75, 1.0]


def table_at(name, v):
    t = tab[name]
    x = v * 24.0
    k = int(math.floor(x))
    if k >= 24:
        return t[24]
    f = x - k
    return t[k] * (1 - f) + t[k + 1] * f


print("bones in probe: %d, in table: %d" % (len(bones), len(tab)))
rows = []
for i in range(51):
    hits = []
    for name in bones:
        if name not in tab:
            continue
        # measured delta from v=0 to every other v, vs table delta
        m0 = steps[(i, 0.0)][name]
        err = 0.0
        amp = 0.0
        for v in vals[1:]:
            m = steps[(i, v)][name]
            t = table_at(name, v) - table_at(name, 0.0)
            err = max(err, float(np.abs((m - m0) - t).max()))
            amp = max(amp, float(np.abs(m - m0).max()))
        if amp > 1e-6:
            hits.append((err, amp, name))
    hits.sort()
    good = [h for h in hits if h[0] < 2e-4]
    bad = [h for h in hits if h[0] >= 2e-4]
    rows.append((i, good, bad))
    g = ", ".join("%s(%.1fmm)" % (n, a * 1000) for _e, a, n in good) or "-"
    b = "  BAD:" + ",".join("%s(%.2g)" % (n, e) for e, _a, n in bad) if bad else ""
    print("slider %2d  ok: %s%s" % (i, g, b))