# -*- coding: utf-8 -*-
"""样件表 + 两条硬锚校验 + 批量出快照。

每个样件的三项硬事实必须同时成立才算可交付：
  1. 列表行存在（key = 类别/条目 id）；
  2. 该行的 `MainAB`（或 `MainManifest` 回退）在 `<game>/abdata/` 下真实存在；
  3. 该行的 `MainData`（或 `MainData` 同义的 prefab 名）在 AB 的 GameObject 名集合里存在。
任一不成立就报错并带行号（列表文件 + 行索引），不生成快照。
"""
import json
import os

from . import lists

SAMPLES = [
    {"id": "co_top_001", "category": "co_top", "row": 1},
    {"id": "co_top_003", "category": "co_top", "row": 3},
    {"id": "ao_head_000", "category": "ao_head", "row": 0},
    {"id": "ao_head_007", "category": "ao_head", "row": 7},
    {"id": "bo_hair_f_001", "category": "bo_hair_f", "row": 1},
    {"id": "bo_hair_f_002", "category": "bo_hair_f", "row": 2},
]

PREFAB_KEYS = ("MainData", "MainAB", "Manifest", "MainManifest")


class AnchorError(Exception):
    pass


def ab_path(game, rel):
    return lists.ab_file(game, rel)


def gameobject_names(bundle_path):
    import UnityPy
    env = UnityPy.load(bundle_path)
    names = set()
    for o in env.objects:
        if o.type.name == "GameObject":
            names.add(o.read_typetree().get("m_Name"))
    return names


def resolve(game, db, sample):
    cat = sample["category"]
    row = db.get(cat, sample["row"])
    if row is None:
        raise AnchorError("硬锚失败：%s 行 %s 不存在" % (cat, sample["row"]))
    rel = row.get("MainAB")
    if not rel:
        raise AnchorError("硬锚失败：%s[%s] 没有 MainAB" % (cat, sample["row"]))
    path = ab_path(game, rel)
    if not os.path.isfile(path):
        raise AnchorError("硬锚失败：%s[%s] 的 MainAB=%s 在 abdata 下不存在"
                          % (cat, sample["row"], rel))
    prefab = row.get("MainData")
    if not prefab:
        raise AnchorError("硬锚失败：%s[%s] 没有 MainData（prefab 名）" % (cat, sample["row"]))
    names = gameobject_names(path)
    if prefab not in names:
        raise AnchorError("硬锚失败：%s[%s] 的 MainData=%s 不是 %s 里的 GameObject"
                          % (cat, sample["row"], prefab, rel))
    return {"id": sample["id"], "category": cat, "row": sample["row"],
            "bundle": path, "bundleRel": rel, "prefab": prefab, "rowData": row}


def build_one(game, db, sample, out_dir):
    from . import snapshot as snap
    info = resolve(game, db, sample)
    s = snap.build(info["bundle"], info["prefab"], game)
    s["source"]["sample"] = info["id"]
    s["source"]["category"] = info["category"]
    s["source"]["row"] = info["row"]
    s["source"]["listRow"] = {k: v for k, v in info["rowData"].values.items()}
    s["source"]["bundleRel"] = info["bundleRel"]
    path = os.path.join(out_dir, info["id"] + ".json")
    os.makedirs(out_dir, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1, sort_keys=True)
    return info, s, path