# -*- coding: utf-8 -*-
"""Decode cf_anmShapeHead_00 (TextAsset binary) -> per-bone keyframe table.

Layout (verified: record stride 41, parses to exact EOF):
    byte   version (1)
    int32  92                      ? (constant)
    repeated blocks:
        int32  A                   per-bone flag/unknown (first = -19, others negative)
        int32  nameLen; str name
        int32  count;  count x record
    record (41 B):
        byte  flag (4)
        int32 index                face-shape slider 0..50
        float pos[3]
        float rot[3]               radians (euler)
        float scl[3]
"""
import struct, sys, json, math

SRC = sys.argv[1] if len(sys.argv) > 1 else r"out/scratch/anm_shape_head.bin"
d = open(SRC, "rb").read()
ver = d[0]
hdr = struct.unpack("<i", d[1:5])[0]
pos = 5
blocks = []
while pos + 4 <= len(d):
    a = struct.unpack("<i", d[pos:pos + 4])[0]; pos += 4
    nlen = struct.unpack("<i", d[pos:pos + 4])[0]; pos += 4
    if not (1 <= nlen <= 64) or pos + nlen > len(d):
        print("!! bad nameLen %d at %d" % (nlen, pos)); break
    name = d[pos:pos + nlen].decode("latin-1"); pos += nlen
    cnt = struct.unpack("<i", d[pos:pos + 4])[0]; pos += 4
    recs = []
    for i in range(cnt):
        flag = d[pos]
        idx = struct.unpack("<i", d[pos + 1:pos + 5])[0]
        f = struct.unpack("<9f", d[pos + 5:pos + 41])
        recs.append((flag, idx, f[0:3], f[3:6], f[6:9]))
        pos += 41
    blocks.append((name, a, recs))
print("ver=%d hdr=%d blocks=%d end=%d/%d %s" % (ver, hdr, len(blocks), pos, len(d), "OK" if pos == len(d) else "MISMATCH"))

sliders = {}
for name, a, recs in blocks:
    for flag, idx, p, r, s in recs:
        sliders.setdefault(idx, []).append((name, flag, p, r, s))
print("sliders: %d  range %d..%d" % (len(sliders), min(sliders), max(sliders)))
print("flags:", sorted({f for _, _, rs in blocks for f, *_ in rs}))
print("A values:", sorted({a for _, a, _ in blocks})[:10], "...count", len({a for _, a, _ in blocks}))
print()
print("%-22s %5s %3s  %s" % ("bone", "A", "n", "slider:pos_mm/rot_deg/scl"))
for name, a, recs in blocks:
    parts = []
    for flag, idx, p, r, s in recs:
        parts.append("%d:%s" % (idx, "p" if any(abs(x) > 1e-6 for x in p) else ("r" if any(abs(x) > 1e-6 for x in r) else "s")))
    print("%-22s %5d %3d  %s" % (name, a, len(recs), " ".join(parts[:8]) + (" ..." if len(parts) > 8 else "")))
json.dump([{"bone": n, "A": a, "recs": [[f, i, list(p), list(r), list(s)] for f, i, p, r, s in rs]} for n, a, rs in blocks],
          open("out/hc/shape/anm_head_decode.json", "w", encoding="utf-8"), indent=1)
print("\nwrote out/hc/shape/anm_head_decode.json")
and_dump = [0, 1, 2, 3, 13, 24, 26, 44, 47, 49]
for idx in and_dump:
    if idx not in sliders:
        continue
    print("--- slider %d" % idx)
    for name, flag, p, r, s in sliders[idx][:4]:
        f3 = lambda t: " ".join("%.4g" % x for x in t)
        print("   %-22s pos=(%s) rot=(%s)deg=(%.2f,%.2f,%.2f) scl=(%s)" % (
            name, f3(p), f3(r), math.degrees(r[0]), math.degrees(r[1]), math.degrees(r[2]), f3(s)))