# -*- coding: utf-8 -*-
"""Point every delivered list row's MainManifest column at the product's own manifest bundle.

Why: the list row's MainManifest column (KeyType 33) selects the AssetBundleManifest the loader
uses to resolve that row's bundles. A row that keeps the stock value ("abdata" and friends) while
its bundles are only listed in the product's own manifest resolves to nothing, and the failure is
silent (readers fall back to stock entries). Pair this tool with tools/ab_manifest_build.py.

What it does, and nothing else:
  * walks `<product-dir>/abdata/list/characustom/*.unity3d`
  * decodes each list TextAsset (tools/ab/hc_list.py codec), and for **every row** sets
    values[index(col 33)] = <manifest-name>; rows whose value already matches are left untouched
  * re-encodes, writes the bundle back, then re-reads it and asserts every row now carries the name
  * idempotent: a second run reports 0 changes

usage:
  py tools/ab_list_manifest_patch.py --product-dir dist/<product> --manifest-name add9NN_00
                                     [--dry-run] [--report out.json]
"""
import argparse
import json
import os
import shutil
import sys

import UnityPy

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "ab"))
import hc_list  # noqa: E402
import hc_package as HP  # noqa: E402

MAIN_MANIFEST_COL = 33


def save_env(env, out):
    tmp = os.path.join(_HERE, "..", "out", "scratch", "_lrsave")
    os.makedirs(tmp, exist_ok=True)
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    env.save(pack="lz4", out_path=tmp)
    produced = [os.path.join(tmp, f) for f in os.listdir(tmp) if f.endswith(".unity3d")]
    if not produced:
        sys.exit("bundle save produced no file in %s" % tmp)
    produced = max(produced, key=os.path.getsize)
    shutil.copyfile(produced, out)
    return out


def patch_bundle(path, manifest_name, dry_run):
    env = UnityPy.load(path)
    changed = rows = 0
    seen_cols = set()
    for o in env.objects:
        if o.type.name != "TextAsset":
            continue
        raw = HP.textasset_bytes(o)
        try:
            ld, consumed = hc_list.ListData.decode(raw)
        except Exception as e:
            print("  skip %s: %s" % (path, e))
            continue
        if consumed != len(raw):
            continue
        if MAIN_MANIFEST_COL not in ld.cols:
            continue
        ci = ld.cols.index(MAIN_MANIFEST_COL)
        seen_cols.add(tuple(ld.cols))
        for r in ld.rows:
            rows += 1
            if str(r["values"][ci]) != manifest_name:
                r["values"][ci] = manifest_name
                changed += 1
        if not dry_run and changed:
            new = ld.encode()
            t = o.read_typetree()
            t["m_Script"] = new.decode("utf-8", "surrogateescape")
            o.save_typetree(t)
    if dry_run or not changed:
        return rows, changed
    save_env(env, path)
    # verify by re-reading
    chk = UnityPy.load(path)
    bad = 0
    for o in chk.objects:
        if o.type.name != "TextAsset":
            continue
        raw = HP.textasset_bytes(o)
        try:
            ld2, consumed = hc_list.ListData.decode(raw)
        except Exception:
            continue
        if consumed != len(raw) or MAIN_MANIFEST_COL not in ld2.cols:
            continue
        ci = ld2.cols.index(MAIN_MANIFEST_COL)
        for r in ld2.rows:
            if str(r["values"][ci]) != manifest_name:
                bad += 1
    if bad:
        sys.exit("%s: %d rows still not pointing at %s" % (path, bad, manifest_name))
    return rows, changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--product-dir", required=True)
    ap.add_argument("--manifest-name", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report", default=None)
    a = ap.parse_args()
    lst = os.path.join(a.product_dir, "abdata", "list", "characustom")
    if not os.path.isdir(lst):
        sys.exit("no list dir: %s" % lst)
    report = {"manifest": a.manifest_name, "files": [], "rows": 0, "changed": 0}
    for fn in sorted(os.listdir(lst)):
        if not fn.endswith(".unity3d"):
            continue
        p = os.path.join(lst, fn)
        rows, changed = patch_bundle(p, a.manifest_name, a.dry_run)
        if rows:
            report["files"].append(fn)
            report["rows"] += rows
            report["changed"] += changed
            print("%-46s rows=%-3d changed=%d" % (fn, rows, changed))
    print("total rows=%d changed=%d files=%d%s" % (
        report["rows"], report["changed"], len(report["files"]),
        " (dry-run)" if a.dry_run else ""))
    if a.report:
        json.dump(report, open(a.report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
