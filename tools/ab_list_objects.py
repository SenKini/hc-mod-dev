# -*- coding: utf-8 -*-
"""List every object in a Unity bundle: type, name, size. For hunting the shape-table asset.

usage: python tools/ab_list_objects.py <bundle.unity3d> [--grep Shape] [--type Controller,TextAsset]
"""
import argparse
import os
import sys

import UnityPy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bundle")
    ap.add_argument("--grep", default=None)
    ap.add_argument("--type", default=None)
    a = ap.parse_args()
    env = UnityPy.load(a.bundle)
    want = set(x.strip().lower() for x in a.type.split(",")) if a.type else None
    print("== %s (%d B)" % (a.bundle, os.path.getsize(a.bundle)))
    n = 0
    for o in env.objects:
        t = o.type.name
        if want and t.lower() not in want:
            continue
        try:
            d = o.read()
        except Exception as e:
            print("   %-18s <read fail %s>" % (t, e))
            continue
        nm = getattr(d, "m_Name", None) or getattr(d, "name", None) or ""
        if a.grep and a.grep.lower() not in str(nm).lower():
            continue
        size = ""
        for attr in ("m_Script", "m_Size", "byteSize"):
            v = getattr(d, attr, None)
            if v is not None:
                size = len(v) if hasattr(v, "__len__") else v
                break
        print("   %-18s name=%-32s size=%s pathid=%d" % (t, str(nm), size, o.path_id))
        n += 1
    print("   objects shown: %d / total %d" % (n, len(env.objects)))


if __name__ == "__main__":
    main()