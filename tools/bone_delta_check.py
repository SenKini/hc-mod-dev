# -*- coding: utf-8 -*-
"""Compare two bridge bone dumps against a delta json (mm / degrees / scale)."""
import io
import json
import sys


def load(p):
    d = {}
    for ln in io.open(p, encoding="utf-8", errors="replace"):
        t = ln.split()
        if len(t) >= 7 and t[0] == "b":
            d[t[2]] = [float(x) for x in t[4].split(",")] + [float(x) for x in t[5].split(",")] + [float(x) for x in t[6].split(",")]
    return d


def main():
    base = load(sys.argv[1])
    got = load(sys.argv[2])
    delta = json.load(io.open(sys.argv[3], encoding="utf-8")) if len(sys.argv) > 3 else {}
    delta = {k: v for k, v in delta.items() if not k.startswith("_")}
    print("%-22s %-24s %-24s" % ("bone", "expected dp (mm)", "measured dp (mm)"))
    bad = 0
    for name in sorted(delta):
        e = delta[name][0:3]
        if name not in base or name not in got:
            print("%-22s  missing in dump" % name)
            bad += 1
            continue
        m = [(got[name][i] - base[name][i]) * 1000.0 for i in range(3)]
        err = max(abs(m[i] - e[i] * 1000.0) for i in range(3))
        flag = "" if err < 0.05 else "   <-- %.3f mm off" % err
        if flag:
            bad += 1
        print("%-22s %7.3f %7.3f %7.3f    %7.3f %7.3f %7.3f%s"
              % (name, e[0] * 1000, e[1] * 1000, e[2] * 1000, m[0], m[1], m[2], flag))
    moved = [n for n in got if n in base and max(abs((got[n][i] - base[n][i]) * 1000.0) for i in range(3)) > 0.02]
    extra = [n for n in moved if n not in delta]
    print("\nbones moved: %d (expected %d)" % (len(moved), len(delta)))
    if extra:
        print("unexpected movers: %s" % extra)
    print("RESULT: %s" % ("OK" if bad == 0 and not extra else "MISMATCH %d" % bad))


if __name__ == "__main__":
    main()