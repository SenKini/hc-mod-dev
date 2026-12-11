# -*- coding: utf-8 -*-
"""cf_anmShapeHead_* shape-table codec (read + write).

Decoded layout (verified against the in-game slider probe):
    byte   version = 1
    int32  92                       (constant in the shipped table; preserved verbatim)
    repeated blocks:
        int32  A                    per-bone int32 flag (-9..-19), preserved verbatim
        int32  nameLen; str name
        int32  count
        count x record (41 B):
            byte  flag = 4
            int32 index             sample slot 0..count-1
            float pos[3]            local position delta (m)
            float rot[3]            local euler rotation delta (degrees)
            float scl[3]            local scale
A bone block holds `count` (25) samples; slot 12 sits at the slider's neutral value (v=0.5).
To rebake a face, add the fitted delta to every sample of the bone (see bake()).
"""
import struct

MAGIC_HDR = 92


class Block:
    __slots__ = ("name", "a", "flag", "samples")

    def __init__(self, name, a, flag, samples):
        self.name = name
        self.a = a
        self.flag = flag
        self.samples = samples          # list of (pos3, rot3, scl3)

    def __repr__(self):
        return "Block(%s a=%d n=%d)" % (self.name, self.a, len(self.samples))


class ShapeTable:
    def __init__(self, version=1, hdr=MAGIC_HDR, blocks=None):
        self.version = version
        self.hdr = hdr
        self.blocks = blocks or []

    # ---- io ----
    @staticmethod
    def load(path):
        return ShapeTable.load_bytes(open(path, "rb").read())

    @staticmethod
    def load_bytes(d):
        ver = d[0]
        hdr = struct.unpack("<i", d[1:5])[0]
        pos = 5
        blocks = []
        while pos + 4 <= len(d):
            a = struct.unpack("<i", d[pos:pos + 4])[0]; pos += 4
            nlen = struct.unpack("<i", d[pos:pos + 4])[0]; pos += 4
            if not (1 <= nlen <= 64) or pos + nlen > len(d):
                raise ValueError("bad nameLen %d at %d" % (nlen, pos))
            name = d[pos:pos + nlen].decode("latin-1"); pos += nlen
            cnt = struct.unpack("<i", d[pos:pos + 4])[0]; pos += 4
            samples = []
            for _ in range(cnt):
                flag = d[pos]
                pos += 1 + 4
                f = struct.unpack("<9f", d[pos:pos + 36]); pos += 36
                samples.append((f[0:3], f[3:6], f[6:9]))
            blocks.append(Block(name, a, flag, samples))
        if pos != len(d):
            raise ValueError("trailing %d bytes" % (len(d) - pos))
        return ShapeTable(ver, hdr, blocks)

    def dumps(self):
        out = [bytes([self.version]), struct.pack("<i", self.hdr)]
        for b in self.blocks:
            nm = b.name.encode("latin-1")
            out.append(struct.pack("<ii", b.a, len(nm)))
            out.append(nm)
            out.append(struct.pack("<i", len(b.samples)))
            for k, (p, r, s) in enumerate(b.samples):
                out.append(bytes([b.flag]))
                out.append(struct.pack("<i", k))
                out.append(struct.pack("<9f", *(tuple(p) + tuple(r) + tuple(s))))
        return b"".join(out)

    def save(self, path):
        open(path, "wb").write(self.dumps())

    # ---- query ----
    def bone(self, name):
        for b in self.blocks:
            if b.name == name:
                return b
        return None

    def neutral_slot(self):
        n = len(self.blocks[1].samples) if len(self.blocks) > 1 else 25
        return n // 2


def bake(src, dst, delta, neutral=None):
    """Copy `src` table to `dst`, adding delta[bone] = (dpos3, drot3, dscl3|None) to every sample.

    Adding the same delta to every sample shifts the whole curve, so every slider value keeps its
    original excursion while the neutral pose becomes the fitted face.
    """
    t = ShapeTable.load(src)
    k = t.neutral_slot() if neutral is None else neutral
    missing = []
    for b in t.blocks:
        if b.name not in delta:
            continue
        dp, dr, ds = delta[b.name]
        ns = []
        for p, r, s in b.samples:
            ns.append((tuple(p[i] + dp[i] for i in range(3)),
                       tuple(r[i] + dr[i] for i in range(3)),
                       tuple(s[i] * ds[i] for i in range(3)) if ds is not None else s))
        b.samples = ns
    for nm in delta:
        if t.bone(nm) is None:
            missing.append(nm)
    if missing:
        print("  ! bones not in table:", missing)
    t.save(dst)
    return t


if __name__ == "__main__":
    import sys
    src = sys.argv[1] if len(sys.argv) > 1 else "out/scratch/anm_shape_head.bin"
    t = ShapeTable.load(src)
    raw = open(src, "rb").read()
    out = t.dumps()
    print("blocks=%d bytes=%d roundtrip=%s" % (len(t.blocks), len(out), "IDENTICAL" if out == raw else "DIFF(%d)" % (len(out) - len(raw))))
    if out != raw:
        for i, (a, b) in enumerate(zip(raw, out)):
            if a != b:
                print("  first diff at %d: %02x vs %02x" % (i, a, b)); break
    b = t.blocks[1]
    print("sample block:", b, "neutral slot", t.neutral_slot())