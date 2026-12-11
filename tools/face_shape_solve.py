# -*- coding: utf-8 -*-
"""Solve the face-shape sliders that best reproduce a bone-space fit.

The head shape table binds bone channels to sliders; `shape_probe.txt` is a measured dump of all 51
sliders at v = 0,.25,.5,.75,1 with the local TRS of all 42 face bones, so the mapping is *measured*
from the game. Several sliders hit the same bone channel (eye width also lifts the ring), so this is
solved as one linear least-squares problem over all sliders at once instead of channel by channel:

    min ||A v - b||^2 + lambda * ||v - 0.5||^2,   v in [0, 1]

with A[c][s] = d(channel c)/dv for slider s, b = the wanted channel deltas, and the ridge term
keeping untouched sliders at their neutral 0.5.

usage: python tools/face_shape_solve.py [--delta out/hc/fit/delta_hanabi.json] [--out ...]
"""
import argparse
import io
import json
import math
import os

import numpy as np

AXES = ("x", "y", "z")


def parse_probe(path):
    table = {}
    step = None
    for ln in io.open(path, encoding="utf-8", errors="replace"):
        t = ln.split()
        if not t:
            continue
        if t[0] == "step":
            step = (int(t[1]), float(t[2]))
            table.setdefault(step, {})
            continue
        if t[0] == "b" and step is not None:
            table[step][t[2]] = ([float(x) for x in t[4].split(",")],
                                 [float(x) for x in t[5].split(",")],
                                 [float(x) for x in t[6].split(",")])
    return table


def quat_angle(q):
    return math.degrees(2.0 * math.acos(max(-1.0, min(1.0, abs(q[3])))))


def channel_key(bone, ch):
    return bone + "|" + ch


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", default="out/hc/shape/shape_probe.txt")
    ap.add_argument("--delta", default="out/hc/fit/delta_hanabi.json")
    ap.add_argument("--out", default="out/hc/fit/shape_values.json")
    ap.add_argument("--lam", type=float, default=0.05, help="ridge towards the neutral 0.5")
    a = ap.parse_args()

    probe = parse_probe(a.probe)
    delta = {k: v for k, v in json.load(io.open(a.delta, encoding="utf-8")).items() if not k.startswith("_")}
    sliders = sorted({s for s, _ in probe})
    steps = sorted({v for _, v in probe})
    if 0.5 not in steps:
        raise SystemExit("probe has no v=0.5 baseline")
    bones = sorted(probe[(sliders[0], 0.5)].keys())

    # measured slope of every channel against every slider (per unit v)
    chans = []
    for bone in bones:
        for ax in AXES:
            chans.append((bone, "p" + ax))
        for ax in AXES:
            chans.append((bone, "s" + ax))
        chans.append((bone, "qr"))
    ci = {c: i for i, c in enumerate(chans)}
    A = np.zeros((len(chans), len(sliders)))
    for sj, s in enumerate(sliders):
        base = probe[(s, 0.5)]
        for bone in bones:
            for ai, ax in enumerate(AXES):
                cur = [probe[(s, v)][bone][0][ai] for v in steps]
                A[ci[(bone, "p" + ax)], sj] = np.polyfit(steps, cur, 1)[0]
                curs = [probe[(s, v)][bone][2][ai] for v in steps]
                A[ci[(bone, "s" + ax)], sj] = np.polyfit(steps, curs, 1)[0]
            curq = [quat_angle(probe[(s, v)][bone][1]) for v in steps]
            A[ci[(bone, "qr")], sj] = np.polyfit(steps, curq, 1)[0]

    b = np.zeros(len(chans))
    w = np.zeros(len(chans))
    for bone, d in delta.items():
        for ai, ax in enumerate(AXES):
            if bone + "|p" + ax in ci:
                b[ci[(bone, "p" + ax)]] = d[ai]
                w[ci[(bone, "p" + ax)]] = 1.0
            if bone + "|s" + ax in ci:
                b[ci[(bone, "s" + ax)]] = d[6 + ai] - 1.0
                w[ci[(bone, "s" + ax)]] = 1.0
        if bone + "|qr" in ci and (abs(d[3]) + abs(d[4]) + abs(d[5])) > 0:
            b[ci[(bone, "qr")]] = math.sqrt(d[3] ** 2 + d[4] ** 2 + d[5] ** 2)
            w[ci[(bone, "qr")]] = 1.0
    # keep every untouched channel at zero, but with a light weight
    w = np.where(w > 0, w, 0.15)

    n = len(sliders)
    Aw = A * w[:, None]
    bw = b * w
    lam = a.lam
    M = np.vstack([Aw, math.sqrt(lam) * np.eye(n)])
    rhs = np.concatenate([bw, math.sqrt(lam) * 0.5 * np.ones(n)])
    v = np.linalg.lstsq(M, rhs, rcond=None)[0]
    v = np.clip(v, 0.0, 1.0)

    fit = A @ v
    res = fit - b
    print("sliders (nonzero):")
    vals = {}
    for sj, s in enumerate(sliders):
        if abs(v[sj] - 0.5) > 1e-4:
            vals[s] = round(float(v[sj]), 5)
            print("  %2d = %.4f" % (s, v[sj]))
    print("\nchannel residuals for the requested bones:")
    worst = 0.0
    for bone, d in sorted(delta.items()):
        parts = []
        for ai, ax in enumerate(AXES):
            k = ci.get((bone, "p" + ax))
            if k is None:
                continue
            parts.append("p%s %+.2f/%+.2fmm" % (ax, fit[k] * 1000, d[ai] * 1000))
            if abs(d[ai]) * 1000 > 0.5:
                worst = max(worst, abs(res[k]) * 1000)
        print("  %-22s %s" % (bone, "  ".join(parts)))
    print("\nworst position residual: %.2f mm" % worst)

    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump({"values": {str(k): v for k, v in vals.items()}, "worst_mm": worst},
              io.open(a.out, "w", encoding="utf-8"), indent=1)
    print("wrote " + a.out)


if __name__ == "__main__":
    main()