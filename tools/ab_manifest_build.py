# -*- coding: utf-8 -*-
"""Build a standalone AssetBundleManifest bundle for a product directory.

Why: ILLGAMES/HC resolves a bundle through the manifest named by the list row's MainManifest
column; a bundle that appears in no AssetBundleManifest cannot be reached on any path that goes
through `AssetBundleManager` (TextAsset/table loads in particular fail with "TextAssetData none"),
no matter that the file exists and its assets are named correctly. Shipped products therefore have
to carry their own manifest and point every row's MainManifest at it.

What this tool does, and nothing else:
  * scans `<product-dir>` for delivered bundles under `abdata/`:
      abdata/list/characustom/*.unity3d  -> `list/characustom/<file>`
      abdata/chara/**/*.unity3d          -> `chara/<...>`
    (BepInEx/ and anything outside abdata/ is ignored)
  * clones a stock manifest bundle as the container (arg --template) and rewrites its
    AssetBundleManifest typetree:
      AssetBundleNames      = [(index, bundleName)]
      AssetBundleInfos      = [(index, {AssetBundleHash{16 bytes}, AssetBundleDependencies []})]
      AssetBundlesWithVariant = []
  * writes `<product-dir>/abdata/<manifest-name>` (no extension, same naming rule as stock
    `addNNN_NN` files) and re-reads it to verify the name list.

Hash column: the manifest's per-bundle hash is only consumed as a cache key by the loader; the
delivered bundles were not produced by Unity's build pipeline, so no "official" hash exists.
`--hash md5` (default) derives 16 deterministic bytes from the file content, `--hash zero` writes
all zeroes, `--hash template` repeats the template's first hash. All three are self-consistent;
switch only if the loader turns out to compare them.

usage:
  py tools/ab_manifest_build.py --product-dir dist/<product> --manifest-name add9NN_00
                                [--template <stock manifest>] [--hash md5|zero|template]
                                [--list-only] [--report out.json]
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

import UnityPy

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "ab"))
import hc_package as HP  # noqa: E402

DEFAULT_TEMPLATE = r"D:\game_copy\HC\abdata\add007_45-ao_waist_skullball"


def save_env(env, out):
    """UnityPy save into a scratch dir, then copy to `out`.

    Manifest bundles carry no file extension, so hc_package.save's *.unity3d filter does not apply.
    """
    tmp = os.path.join(_HERE, "..", "out", "scratch", "_mfsave")
    os.makedirs(tmp, exist_ok=True)
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    env.save(pack="lz4", out_path=tmp)
    produced = [os.path.join(tmp, f) for f in os.listdir(tmp)]
    if not produced:
        sys.exit("bundle save produced no file in %s" % tmp)
    produced = max(produced, key=os.path.getsize)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    shutil.copyfile(produced, out)
    return out


def scan_bundles(product_dir):
    """Every delivered abdata bundle, as the loader names it (path under abdata/, forward slashes)."""
    root = os.path.join(product_dir, "abdata")
    out = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            if not fn.endswith(".unity3d"):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            out.append((rel, full))
    out.sort()
    return out


def hash16(path, mode, template_hash):
    if mode == "zero":
        return [0] * 16
    if mode == "template":
        return list(template_hash)
    raw = hashlib.md5(open(path, "rb").read()).digest()
    return list(raw)


def build(product_dir, manifest_name, template, mode, names_only=False, report=None):
    bundles = scan_bundles(product_dir)
    if not bundles:
        sys.exit("no abdata bundles under %s" % product_dir)
    env = UnityPy.load(template)
    man_obj = None
    for o in env.objects:
        if o.type.name == "AssetBundleManifest":
            man_obj = o
            break
    if man_obj is None:
        sys.exit("template %s carries no AssetBundleManifest" % template)
    tree = man_obj.read_typetree()
    tpl_hash = None
    infos0 = tree.get("AssetBundleInfos") or []
    if infos0:
        tpl_hash = [infos0[0][1]["AssetBundleHash"]["bytes[%d]" % i] for i in range(16)]

    names, infos = [], []
    for i, (rel, full) in enumerate(bundles):
        names.append((i, rel))
        if names_only:
            infos.append((i, {"AssetBundleHash": {"bytes[%d]" % k: 0 for k in range(16)},
                              "AssetBundleDependencies": []}))
        else:
            h = hash16(full, mode, tpl_hash)
            infos.append((i, {"AssetBundleHash": {"bytes[%d]" % k: h[k] for k in range(16)},
                              "AssetBundleDependencies": []}))
    tree["AssetBundleNames"] = names
    tree["AssetBundleInfos"] = infos
    tree["AssetBundlesWithVariant"] = []
    man_obj.save_typetree(tree)

    out = os.path.join(product_dir, "abdata", manifest_name)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    path = save_env(env, out)
    # A cloned container keeps the template's internal CAB name; Unity refuses a second bundle that
    # carries the same files ("another AssetBundle with the same files is already loaded"), and the
    # stock manifest we cloned is loaded by the game itself. Give every clone its own CAB names.
    HP.rename_cabs(path)
    print("wrote %s (%d B), bundles=%d" % (path, os.path.getsize(path), len(names)))

    chk = UnityPy.load(path)
    got = None
    for o in chk.objects:
        if o.type.name == "AssetBundleManifest":
            got = [n for _i, n in o.read_typetree()["AssetBundleNames"]]
    assert got == [n for _i, n in names], "manifest round-trip mismatch"
    for rel, _full in bundles:
        assert rel in got, rel
    print("readback ok: %d names, all delivered bundles present" % len(got))
    if report:
        json.dump({"manifest": manifest_name, "file": path, "bytes": os.path.getsize(path),
                   "hash_mode": mode, "bundles": [n for _i, n in names]},
                  open(report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return got


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--product-dir", required=True)
    ap.add_argument("--manifest-name", default=None,
                    help="file name under abdata/ (no extension), e.g. add9NN_00")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE,
                    help="stock manifest bundle cloned as the container")
    ap.add_argument("--hash", default="md5", choices=["md5", "zero", "template"])
    ap.add_argument("--list-only", action="store_true",
                    help="print the bundle list and exit without writing")
    ap.add_argument("--report", default=None)
    a = ap.parse_args()
    if a.list_only:
        for rel, full in scan_bundles(a.product_dir):
            print("%-60s %d B" % (rel, os.path.getsize(full)))
        return
    if not a.manifest_name:
        sys.exit("--manifest-name is required unless --list-only")
    build(a.product_dir, a.manifest_name, a.template, a.hash, False, a.report)


if __name__ == "__main__":
    main()
