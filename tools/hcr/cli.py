# -*- coding: utf-8 -*-
"""HC 离线内核（T03）命令行。

  cli.py snapshot --bundle <pkg> --prefab <name> --out <json>
  cli.py lists    [--out <json>]
  cli.py selftest
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

DEFAULT_GAME = os.environ.get("HC_ROOT", r"D:\game_copy\HC")


def _dump(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
    return path


def cmd_snapshot(a):
    from tools.hcr import lists, snapshot as snap, samples as smp
    if a.all_samples:
        db = lists.ListDB(a.game).load_all()
        ok = True
        for s in smp.SAMPLES:
            try:
                info, snapdata, path = smp.build_one(a.game, db, s, a.out)
            except smp.AnchorError as e:
                print("ERROR", s["id"], e)
                ok = False
                continue
            n_skin = sum(1 for n in snapdata["nodes"]
                         if n.get("renderer") and n["renderer"].get("skinnedVerticesWorld"))
            print("%-12s %-26s nodes=%-4d skinned=%-3d unknown=%-3d  %s"
                  % (info["id"], info["bundleRel"], len(snapdata["nodes"]), n_skin,
                     len(snapdata["unknown"]), path))
        return 0 if ok else 1
    s = snap.build(a.bundle, a.prefab, a.game)
    _dump(s, a.out)
    n_skin = sum(1 for n in s["nodes"] if n.get("renderer") and n["renderer"].get("skinnedVerticesWorld"))
    print("snapshot %s  nodes=%d  skinnedRenderers=%d  unknown=%d"
          % (a.out, len(s["nodes"]), n_skin, len(s["unknown"])))
    return 0


def cmd_lists(a):
    from tools.hcr import lists
    db = lists.ListDB(a.game).load_all()
    print("files rows=%d errors=%d" % (db.rows_seen, len(db.errors)))
    for err in db.errors:
        print("  ERR", err["file"], err["error"])
    if a.out:
        out = {lists.CATEGORY_NAME.get(c, str(c)): {str(i): dict(sorted(r.values.items()))
                                                    for i, r in sorted(t.items())}
               for c, t in sorted(db.tables.items())}
        _dump(out, a.out)
        print("wrote", a.out)
    return 1 if db.errors else 0


def cmd_selftest(a):
    from tools.hcr import selftest
    return selftest.run(a)


def main(argv=None):
    p = argparse.ArgumentParser(prog="hcr", description="HC 离线内核")
    p.add_argument("--game", default=DEFAULT_GAME)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("snapshot", help="导出与 C1 §5 同 schema 的快照")
    s.add_argument("--bundle")
    s.add_argument("--prefab")
    s.add_argument("--out", required=True)
    s.add_argument("--all-samples", action="store_true",
                   help="按 tools/hcr/samples.py 的样件表批量导出到 --out 目录")
    s.set_defaults(func=cmd_snapshot)

    l = sub.add_parser("lists", help="校验/导出列表链")
    l.add_argument("--out")
    l.set_defaults(func=cmd_lists)

    t = sub.add_parser("selftest", help="不依赖游戏的真值自检")
    t.add_argument("--bundle", default=None)
    t.set_defaults(func=cmd_selftest)

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())