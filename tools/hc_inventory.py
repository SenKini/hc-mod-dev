# -*- coding: utf-8 -*-
"""Inventory HC characustom list rows -> which AssetBundle each item lives in, with file size.

usage: python tools/hc_inventory.py [category_prefix]   e.g. co_top
"""
import sys, os, json, collections
import UnityPy

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ab"))
import hc_list

ROOT = r"D:\game_copy\HC"
LISTDIR = os.path.join(ROOT, "abdata", "list", "characustom")
want = sys.argv[1] if len(sys.argv) > 1 else "co_top"

rows_out = []
for fn in sorted(os.listdir(LISTDIR)):
    if not fn.endswith(".unity3d"):
        continue
    p = os.path.join(LISTDIR, fn)
    try:
        env = UnityPy.load(p)
    except Exception as e:
        print("LOADERR", fn, e)
        continue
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
        try:
            ld, _ = hc_list.ListData.decode(bytes(raw))
        except Exception as e:
            print("DECERR", fn, name, e)
            continue
        for r in ld.rows:
            v = r["values"]
            # 0 id, 3 name, 5 mainAB, 6 mainData
            ab = str(v[5]) if len(v) > 6 else "?"
            rows_out.append({
                "listfile": fn, "textasset": name, "id": r["id"],
                "name": str(v[3]) if len(v) > 3 else "?", "ab": ab,
                "data": str(v[6]) if len(v) > 6 else "?",
                "size": os.path.getsize(os.path.join(ROOT, "abdata", ab)) if os.path.exists(os.path.join(ROOT, "abdata", ab)) else -1,
            })

# group by AB
byab = collections.defaultdict(list)
for r in rows_out:
    byab[r["ab"]].append(r)

print(f"{'AB':70s} {'MB':>7s} n  ids")
for ab, rs in sorted(byab.items(), key=lambda kv: -len(kv[1])):
    sz = rs[0]["size"]
    print(f"{ab:70s} {sz/1048576:7.2f} {len(rs):2d}  " + ",".join(str(r['id']) for r in rs)[:80])
    if sz >= 0 and sz < 30 * 1048576 and ab not in ("chara/co_top_00.unity3d",):
        for r in rs:
            print(f"    row id={r['id']:>8} name={r['name'][:28]:28s} data={r['data'][:34]:34s} list={r['listfile']}")
