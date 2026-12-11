# -*- coding: utf-8 -*-
"""Diff two bridge bone dumps (`b <idx> <bone> <parent> <pos> <quat> <scale>` lines) in mm.

usage: python tools/bone_dump_diff.py <base.txt> <a.txt> [b.txt ...]
"""
import sys


def load(p):
    d = {}
    for ln in open(p, encoding="utf-8", errors="replace"):
        t = ln.split()
        if len(t) >= 7 and t[0] == "b":
            d[t[2]] = dict(parent=t[3], pos=[float(x) for x in t[4].split(",")],
                           scl=[float(x) for x in t[6].split(",")])
    return d


def main():
    base = load(sys.argv[1])
    print("base bones %d  (%s)" % (len(base), sys.argv[1]))
    for f in sys.argv[2:]:
        cur = load(f)
        print("== %s  bones %d" % (f, len(cur)))
        n = 0
        for k, v in cur.items():
            if k not in base:
                continue
            dp = [(v["pos"][i] - base[k]["pos"][i]) * 1000 for i in range(3)]
            ds = [v["scl"][i] - base[k]["scl"][i] for i in range(3)]
            if max(abs(x) for x in dp) > 0.02 or max(abs(x) for x in ds) > 1e-4:
                print("   %-22s dpos=(%7.2f,%7.2f,%7.2f)  dscl=(%+.5f,%+.5f,%+.5f)"
                      % (k, dp[0], dp[1], dp[2], ds[0], ds[1], ds[2]))
                n += 1
        if n == 0:
            print("   (identical)")


if __name__ == "__main__":
    main()