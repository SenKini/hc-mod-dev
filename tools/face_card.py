# -*- coding: utf-8 -*-
"""Edit an HC character / preset card's face parameters (Custom rec0) and rebuild the container.

The card is a PNG with an appended `【HCPChara】` container:
  [u32 product][u8 taglen][tag][u8 verlen][ver]
  [u32 len][seg0 PNG] [u32 len][seg1 lstInfo msgpack] [u32 groupslen][u32 0][groups bytes]
groups bytes = 8 groups laid out per lstInfo {name,version,pos,size}; the Custom group is two
[u32 len][msgpack] records (rec0 = face 40 keys, rec1 = body 23 keys).

We re-serialize rec0 with msgpack (use_single_float so floats stay f32), keep every other group
byte-identical, and recompute lstInfo pos/size + the segment length fields. headId may exceed 127
because lengths are rebuilt (no in-place constraint).

Usage:
  python tools/face_card.py --src CARD.png --out CARD.png --shape out/hc/fit2 --head-id 845070
  python tools/face_card.py --src CARD.png --dump
"""
import argparse
import json
import os
import struct
import sys

import msgpack

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(_HERE, ".."))
sys.path.insert(0, _HERE)


def png_append_start(data):
    pos = 8
    while pos < len(data):
        ln = struct.unpack_from(">I", data, pos)[0]
        typ = data[pos + 4:pos + 8]
        end = pos + 12 + ln
        if typ == b"IEND":
            return end
        pos = end
    raise ValueError("no IEND")


def parse(data):
    a0 = png_append_start(data)
    ap = data[a0:]
    product = struct.unpack_from("<I", ap, 0)[0]
    tl = ap[4]
    tag = ap[5:5 + tl]
    p = 5 + tl
    vl = ap[p]
    ver = ap[p + 1:p + 1 + vl]
    p += 1 + vl
    header = ap[:p]
    segs = []
    for _ in range(3):
        ln = struct.unpack_from("<I", ap, p)[0]
        segs.append(ap[p + 4:p + 4 + ln])
        p += 4 + ln
    seg0, seg1, seg2raw = segs
    # seg2raw as declared = groups bytes; the u32 zero prefix sits between the len field and groups
    # reconstruct: after seg1, [u32 groupslen][u32 0][groups]. segs[2] captured groupslen bytes
    # starting right after the len field -> that includes the u32 0 prefix + groups minus tail.
    # Easier: re-read from the raw append using explicit offsets.
    gpos = a0 + p - 4 - len(seg2raw)  # start of seg2 len field
    groupslen = struct.unpack_from("<I", data, gpos)[0]
    zero = struct.unpack_from("<I", data, gpos + 4)[0]
    groups = data[gpos + 8:gpos + 8 + groupslen]
    assert zero == 0, zero
    lst = msgpack.unpackb(seg1, raw=False)
    entries = lst["lstInfo"]
    raw = {}
    for e in entries:
        raw[e["name"]] = groups[e["pos"]:e["pos"] + e["size"]]
    cust = raw["Custom"]
    l0 = struct.unpack_from("<I", cust, 0)[0]
    rec0 = msgpack.unpackb(cust[4:4 + l0], raw=False)
    l1 = struct.unpack_from("<I", cust, 4 + l0)[0]
    rec1_raw = cust[4 + l0 + 4:4 + l0 + 4 + l1]
    return dict(png=data[:a0], header=header, seg0=seg0, entries=entries, groups_raw=raw,
                rec0=rec0, rec1_raw=rec1_raw, groupslen=groupslen)


def build(c, rec0):
    rec0b = msgpack.packb(rec0, use_single_float=True)
    cust = struct.pack("<I", len(rec0b)) + rec0b + struct.pack("<I", len(c["rec1_raw"])) + c["rec1_raw"]
    groups = bytearray()
    entries = []
    for e in c["entries"]:
        nm = e["name"]
        blob = cust if nm == "Custom" else c["groups_raw"][nm]
        entries.append(dict(name=nm, version=e["version"], pos=len(groups), size=len(blob)))
        groups += blob
    seg1 = msgpack.packb({"lstInfo": entries}, use_single_float=True)
    seg2 = struct.pack("<I", len(groups)) + struct.pack("<I", 0) + bytes(groups)
    ap = c["header"]
    ap += struct.pack("<I", len(c["seg0"])) + c["seg0"]
    ap += struct.pack("<I", len(seg1)) + seg1
    ap += seg2
    return c["png"] + ap


def full_shape(shape_dir):
    import face_forward as ff
    base = ff.FaceModel().base.copy()
    sv = json.load(open(os.path.join(shape_dir, "shape_values.json"), encoding="utf-8"))
    sv = sv.get("values", sv)
    for k, v in sv.items():
        base[int(k)] = float(v)
    return [float(x) for x in base]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out")
    ap.add_argument("--shape", help="dir with shape_values.json (active sliders)")
    ap.add_argument("--head-id", type=int)
    ap.add_argument("--set", action="append", default=[], help="key=jsonvalue (rec0)")
    ap.add_argument("--skin", help="r,g,b,a skinMainColor (rec1 not edited; use --set-rec1)")
    ap.add_argument("--set-rec1", action="append", default=[])
    ap.add_argument("--dump", action="store_true")
    a = ap.parse_args()
    data = open(a.src, "rb").read()
    c = parse(data)
    if a.dump:
        for k, v in c["rec0"].items():
            s = json.dumps(v, ensure_ascii=False)
            print("%-20s %s" % (k, s[:90]))
        return
    rec0 = c["rec0"]
    if a.shape:
        rec0["shapeValueFace"] = full_shape(a.shape)
    if a.head_id is not None:
        rec0["headId"] = a.head_id
    for kv in a.set:
        k, v = kv.split("=", 1)
        rec0[k] = json.loads(v)
    rec1 = msgpack.unpackb(c["rec1_raw"], raw=False)
    for kv in a.set_rec1:
        k, v = kv.split("=", 1)
        rec1[k] = json.loads(v)
    if a.skin:
        rec1["skinMainColor"] = [float(x) for x in a.skin.split(",")]
    c["rec1_raw"] = msgpack.packb(rec1, use_single_float=True)
    out = build(c, rec0)
    # verify round-trip
    c2 = parse(out)
    f32 = lambda xs: [struct.unpack(">f", struct.pack(">f", x))[0] for x in xs]
    assert f32(c2["rec0"]["shapeValueFace"]) == f32(rec0["shapeValueFace"])
    assert c2["rec0"]["headId"] == rec0["headId"]
    assert len(c2["groups_raw"]) == 8
    open(a.out, "wb").write(out)
    print("wrote %s  %d B  headId=%s  shape[0:6]=%s" % (
        a.out, len(out), rec0["headId"], [round(x, 3) for x in rec0["shapeValueFace"][:6]]))


if __name__ == "__main__":
    main()