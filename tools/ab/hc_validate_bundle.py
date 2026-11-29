#!/usr/bin/env python
"""Validate a built .unity3d against the mistakes that crash HoneyCome at load time.

Checks (all of these have actually bitten us):
  1. AssetBundle.m_Container[i].preloadIndex/preloadSize must fall inside m_PreloadTable,
     and the slice it names must hold no pathID that is missing from the file.
  2. every container asset pathID must exist in the serialized file.
  3. no PPtr may point outside the file (m_FileID == 0) or past the externals list.
  4. every Texture2D that still declares m_StreamData.size > 0 must have a matching .resS entry.

Usage: python tools/hc_validate_bundle.py <bundle> [...]
"""
import os
import sys

import UnityPy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hc_package import serialized_file  # noqa: E402


def check(path):
    env = UnityPy.load(path)
    sf = serialized_file(env)
    bf = list(env.files.values())[0]
    inner = list(bf.files.keys())
    res = [k for k in inner if k.endswith(".resS")]
    ab = [o for o in env.objects if o.type.name == "AssetBundle"][0].read_typetree()
    pre = ab.get("m_PreloadTable", [])
    cont = ab.get("m_Container", [])
    problems = []

    for name, e in cont:
        idx, size = e.get("preloadIndex", 0), e.get("preloadSize", 0)
        if idx + size > len(pre):
            problems.append("container %r preload range %d+%d > preload table %d" % (name, idx, size, len(pre)))
        if e.get("asset", {}).get("m_PathID") not in sf.objects:
            problems.append("container %r asset pathID missing" % name)
        # the loader walks every entry of a used slice: one dangling pathID in it crashes the
        # player when the asset is requested (slices outside the table are never walked)
        if size and idx + size <= len(pre):
            dead = [q.get("m_PathID") for q in pre[idx:idx + size]
                    if q.get("m_FileID") == 0 and q.get("m_PathID") not in sf.objects]
            if dead:
                problems.append("container %r preload slice [%d,+%d) holds %d dangling pathIDs (first %d)"
                                % (name, idx, size, len(dead), dead[0]))

    n_ext = len(getattr(sf, "externals", []) or [])
    for pid, obj in sf.objects.items():
        try:
            t = obj.read_typetree()
        except Exception as ex:              # noqa: BLE001
            problems.append("object %d (%s) unreadable: %s" % (pid, obj.type.name, ex))
            continue
        stack = [t]
        while stack:
            v = stack.pop()
            if isinstance(v, dict):
                if "m_PathID" in v and "m_FileID" in v:
                    fid = v.get("m_FileID", 0)
                    if fid != 0 and fid > n_ext:
                        problems.append("object %d (%s) PPtr fileID %d > externals %d" % (pid, obj.type.name, fid, n_ext))
                else:
                    stack.extend(v.values())
            elif isinstance(v, list):
                stack.extend(v)
        if obj.type.name == "Texture2D":
            sd = t.get("m_StreamData") or {}
            if int(sd.get("size", 0)) and not res:
                problems.append("texture %r streams %d bytes but bundle has no .resS" % (t.get("m_Name"), sd["size"]))

    print("== %s  %.0f B  objects %d  inner %s  externals %d  preload %d  container %d"
          % (path, os.path.getsize(path), len(sf.objects), inner, n_ext, len(pre), len(cont)))
    if problems:
        for p in problems:
            print("   FAIL", p)
        return False
    print("   OK")
    return True


def main():
    bad = 0
    for p in sys.argv[1:]:
        if not check(p):
            bad += 1
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
