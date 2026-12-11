# -*- coding: utf-8 -*-
"""Dump every column of bo_head list rows (default 头 vs mod 头) to inspect the shape-table column."""
import sys, os
import UnityPy

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ab"))
import hc_list

ROOT = r"D:\game_copy\HC"
LISTDIR = os.path.join(ROOT, "abdata", "list", "characustom")
want = sys.argv[1] if len(sys.argv) > 1 else "bo_head"

for fn in sorted(os.listdir(LISTDIR)):
    if not fn.endswith(".unity3d"):
        continue
    env = UnityPy.load(os.path.join(LISTDIR, fn))
    for o in env.objects:
        if o.type.name != "TextAsset":
            continue
        d = o.read()
        name = getattr(d, "m_Name", "?")
        if not name.startswith(want + "["):
            continue
        raw = d.m_Script if hasattr(d, "m_Script") else getattr(d, "script", b"")
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "surrogateescape")
        ld, info = hc_list.ListData.decode(bytes(raw))
        print("==", fn, name, "rows=", len(ld.rows), info)
        for r in ld.rows:
            v = r["values"]
            print("  id=%s ncol=%d" % (r["id"], len(v)))
            for i, x in enumerate(v):
                s = str(x)
                if len(s) > 70:
                    s = s[:70] + "..."
                print("     [%2d] %s" % (i, s))
