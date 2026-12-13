# -*- coding: utf-8 -*-
"""Sync AssetBundle.m_Container keys with the m_Name of the objects they point to.

Why: Unity's `AssetBundle.LoadAsset(name)` resolves through the bundle's container map (full path
key, or the path's file name without extension, case-insensitively). It never consults an object's
`m_Name`. A bundle whose materials were renamed (`cf_m_head_00` -> `<own_material_name>`, ...) while
the container keys stayed old carries the objects *inside* the file - prefabs reference them by
PathID and render fine - but every by-name load fails, which is exactly the "load error / assetName"
abort the game hits when a list row points at the new name. Cloned objects (`<prefix>_*` materials)
get no container entry at all, so they are reference-only forever.

What this tool does, and nothing else:
  * every container entry whose asset is a Material or TextAsset is re-keyed to that object's
    `m_Name` (old keys are REPLACED, not kept as stale duplicates; same-PathID duplicate keys are
    folded into one);
  * every Material/TextAsset that has NO container entry at all gets a bare-name entry, with a real
    dependency-closure block appended to m_PreloadTable (never a borrowed slice: a dangling preload
    entry inside a used slice crashes the native loader, see hc_package.rebuild_preload);
  * PathIDs, existing preload slices, and all other objects are untouched;
  * --ab-name additionally sets AssetBundle.m_Name AND m_AssetBundleName to the given bundle path
    (HC's own TextAssetData table is keyed by that name - a bundle stored as bare 'x.unity3d' while
    callers use 'chara/MOD/.../x.unity3d' loads fine through Unity's container yet HC reports
    "TextAssetData none" for shape tables read out of it). Re-running the tool is idempotent:
    keys already equal to m_Name stay, and no container/preload entries are ever duplicated.

After writing, the output bundle is re-read and every `--require` name must resolve through the
Unity rule (full key or path basename, extension stripped, case-insensitive) to its object.

usage:
  py tools/head_container_sync.py --bundle in.unity3d --out out.unity3d \
     --report out.json --ab-name chara/MOD/<mod>/<bundle>.unity3d \
     --require <renamed_material> --require <cloned_material> ...
"""
import argparse
import copy
import json
import os
import sys

import UnityPy

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "ab"))
from hc_package import dependency_closure, serialized_file  # noqa: E402

SYNC_TYPES = ("Material", "TextAsset")


def resolve_key(key):
    """The two strings Unity indexes a container path under (both lowercased)."""
    out = [key.lower()]
    base = key.rsplit("/", 1)[-1]
    dot = base.find(".")
    if dot > 0:
        out.append(base[:dot].lower())
    return out


def object_index(env):
    """path_id -> (type, m_Name)."""
    idx = {}
    for o in env.objects:
        try:
            t = o.read_typetree()
        except Exception:
            continue
        idx[o.path_id] = (o.type.name, t.get("m_Name") or "")
    return idx


def container_of(env):
    for o in env.objects:
        if o.type.name == "AssetBundle":
            return o, o.read_typetree()
    raise SystemExit("no AssetBundle object in bundle")


def sync(bundle, out, report_path, requires, ab_name=None):
    env = UnityPy.load(bundle)
    o_ab, ab = container_of(env)
    ab_name_before = (ab.get("m_AssetBundleName"), ab.get("m_Name"))
    if ab_name:
        ab["m_AssetBundleName"] = ab_name
        ab["m_Name"] = ab_name
    idx = object_index(env)
    live = set(idx)
    cont = ab.get("m_Container", [])
    table = ab.get("m_PreloadTable", [])
    proto = copy.deepcopy(cont[0][1]) if cont else \
        {"preloadIndex": 0, "preloadSize": 0,
         "asset": {"m_FileID": 0, "m_PathID": 0}, "labels": []}

    replaced, added, kept, dropped = [], [], [], []
    by_key = {}
    for key, info in cont:
        pid = (info.get("asset") or {}).get("m_PathID")
        typ, nm = idx.get(pid, ("?", ""))
        if typ in SYNC_TYPES and nm and nm.lower() not in resolve_key(key):
            # re-key to the object's own m_Name (replace, not alias); fold duplicate PathIDs
            if nm.lower() in by_key:
                dropped.append([key, pid, "duplicate of existing key"])
                continue
            replaced.append([key, nm, pid, typ])
            by_key[nm.lower()] = (nm, info)
            continue
        kept.append(key)
        if key.lower() in by_key:
            dropped.append([key, pid, "duplicate key"])
            continue
        by_key[key.lower()] = (key, info)

    # objects that no key resolves to -> bare-name entries with their own preload closure
    reachable = set()
    for key, (_k, info) in by_key.items():
        reachable.add((info.get("asset") or {}).get("m_PathID"))
    for pid, (typ, nm) in sorted(idx.items()):
        if typ in SYNC_TYPES and nm and pid not in reachable:
            clo = sorted(dependency_closure(env, [pid]) & live)
            entry = copy.deepcopy(proto)
            entry["asset"] = {"m_FileID": 0, "m_PathID": pid}
            entry["preloadIndex"] = len(table)
            entry["preloadSize"] = len(clo)
            table.extend({"m_FileID": 0, "m_PathID": p} for p in clo)
            if nm.lower() in by_key:
                raise SystemExit("m_Name %r collides with another container key for pathID %d"
                                 % (nm, pid))
            replaced_or_added = [nm, pid, typ, len(clo)]
            by_key[nm.lower()] = (nm, entry)
            added.append(replaced_or_added)

    ab["m_Container"] = [[kk, i] for kk, i in sorted(by_key.values(), key=lambda x: x[0].lower())]
    ab["m_PreloadTable"] = table
    o_ab.save_typetree(ab)

    data = env.file.save(packer="lz4")
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "wb") as f:
        f.write(data)
    del env

    # ---- read-back verify: requires resolve, sync types are keyed by m_Name ----
    env2 = UnityPy.load(out)
    idx2 = object_index(env2)
    _o, ab2 = container_of(env2)
    res = {}
    stale = []
    for key, info in ab2.get("m_Container", []):
        for r in resolve_key(key):
            res.setdefault(r, (info.get("asset") or {}).get("m_PathID"))
        pid = (info.get("asset") or {}).get("m_PathID")
        typ, nm = idx2.get(pid, ("?", ""))
        if typ in SYNC_TYPES and nm and nm.lower() not in resolve_key(key):
            stale.append([key, nm])
    verify = {}
    for req in requires:
        pid = res.get(req.lower())
        verify[req] = ("OK pathID=%d type=%s name=%s" % (pid, idx2[pid][0], idx2[pid][1])
                       if pid in idx2 else "FAIL unresolvable")
    abname_after = (ab2.get("m_AssetBundleName"), ab2.get("m_Name"))
    if ab_name and (abname_after[0] != ab_name or abname_after[1] != ab_name):
        raise SystemExit("ab-name read-back mismatch: want %s got m_AssetBundleName=%r m_Name=%r"
                         % (ab_name, abname_after[0], abname_after[1]))
    report = {
        "bundle": bundle, "out": out, "size": len(data),
        "ab_name": {"want": ab_name, "before": list(ab_name_before), "after": list(abname_after)},
        "container_before": len(cont), "container_after": len(ab2.get("m_Container", [])),
        "preload_before": len(table) - sum(a[3] for a in added), "preload_after": len(table),
        "replaced": [{"old": o, "new": n, "pathID": str(p), "type": t} for o, n, p, t in replaced],
        "added": [{"key": n, "pathID": str(p), "type": t, "closure": c} for n, p, t, c in added],
        "dropped_duplicates": [{"key": k, "pathID": str(p), "why": w} for k, p, w in dropped],
        "stale_keys_after": stale,
        "verify": verify,
    }
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    print("CONTAINER-SYNC> %s -> %s (%d B)" % (bundle, out, len(data)))
    print("CONTAINER-SYNC> ab_name before=%r after=%r (want %r)"
          % (list(ab_name_before), list(abname_after), ab_name))
    print("CONTAINER-SYNC> replaced %d, added %d, dropped %d, container %d -> %d, preload %d -> %d"
          % (len(replaced), len(added), len(dropped), len(cont),
             report["container_after"], report["preload_before"], report["preload_after"]))
    for o, n, p, t in replaced:
        print("  swap  %-28s -> %s (%s %s)" % (o, n, t, p))
    for n, p, t, c in added:
        print("  add   %-28s %s %s (closure %d)" % (n, t, p, c))
    for k, nm in stale:
        print("  STALE-AFTER %s != %s" % (k, nm))
    fail = False
    for req, line in verify.items():
        print(("  ok    " if line.startswith("OK") else "  FAIL  ") + req + ": " + line)
        fail = fail or not line.startswith("OK")
    if fail or stale:
        raise SystemExit("container sync verification failed")
    print("WROTE %s" % out)
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--require", action="append", default=[],
                    help="asset name that must resolve in the output (repeatable)")
    ap.add_argument("--ab-name", default=None,
                    help="set AssetBundle m_Name + m_AssetBundleName to this bundle path")
    a = ap.parse_args()
    sync(a.bundle, a.out, a.report, a.require, a.ab_name)


if __name__ == "__main__":
    main()
