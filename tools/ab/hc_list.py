# -*- coding: utf-8 -*-
"""HC characustom list (ChaListData) binary codec.

Layout (little endian), verified by a byte-exact round trip on
abdata/list/characustom/000_00.unity3d -> bo_hair_f[000_00]:

    u8      version            // 4
    i32     category           // bo_hair_f = 102, co_top = 105 ...
    i32     unknown            // 0
    i32     ncol
    i32     colIds[ncol]       // hair: 26,27,58,42,33,31,32,67,68,109,110,111
    i32     nrow
    row[nrow]:
        i32  id                // column 26, duplicated for fast lookup
        i32  kind              // column 27
        val  values[ncol]      // one value per column, **all strings** in practice

    val := i32 n >= 0         -> integer n
         | i32 n < 0          -> string: utf8 bytes = -n-1,
                                        then i32 utf16 char count, then the bytes

Hair rows carry the important fields at fixed positions:

    [0] id as text        [3] display name
    [4] main manifest     [5] main AB        [6] main data (prefab name)
    [7] thumb AB          [8] thumb texture / prefab name
    [9][10][11] state strings, e.g. "0/1/2/3/4/5"
"""
import struct


class ListData:
    def __init__(self, version=4, category=102, unknown=0, cols=None, rows=None):
        self.version = version
        self.category = category
        self.unknown = unknown
        self.cols = cols or []
        self.rows = rows or []      # [{"id": int, "kind": int, "values": [ ... ]}]

    @staticmethod
    def decode(data):
        off = [1]

        def i32():
            v = struct.unpack_from("<i", data, off[0])[0]
            off[0] += 4
            return v

        ver = data[0]
        cat = i32(); unk = i32(); ncol = i32()
        cols = [i32() for _ in range(ncol)]
        nrow = i32()
        rows = []
        for _ in range(nrow):
            rid = i32(); kind = i32(); vals = []
            for _ in range(ncol):
                v = i32()
                if v >= 0:
                    vals.append(v)
                else:
                    n = -v - 1
                    _chars = i32()
                    vals.append(data[off[0]:off[0] + n].decode("utf-8"))
                    off[0] += n
            rows.append({"id": rid, "kind": kind, "values": vals})
        return ListData(ver, cat, unk, cols, rows), off[0]

    def encode(self):
        out = bytearray()
        out.append(self.version)
        out += struct.pack("<i", self.category)
        out += struct.pack("<i", self.unknown)
        out += struct.pack("<i", len(self.cols))
        for c in self.cols:
            out += struct.pack("<i", c)
        out += struct.pack("<i", len(self.rows))
        for r in self.rows:
            out += struct.pack("<i", r["id"])
            out += struct.pack("<i", r["kind"])
            for v in r["values"]:
                if isinstance(v, str):
                    b = v.encode("utf-8")
                    chars = len(v.encode("utf-16-le")) // 2
                    out += struct.pack("<i", -(len(b) + 1))
                    out += struct.pack("<i", chars)
                    out += b
                else:
                    out += struct.pack("<i", int(v))
        return bytes(out)
