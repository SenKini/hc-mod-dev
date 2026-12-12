# -*- coding: utf-8 -*-
"""Read `characustom` list rows: enumerate a category, print every column, or diff two rows.

The list row drives more of the in-game look than the material does: shadow receiving, rim
light, line art and alpha-mask-UV are switched per row, and a hand-built row that copies only
the obvious columns renders with a stripped-down shader variant. Diffing a mod row against the
vanilla row it was copied from is the fastest way to see what was left behind.

  python tools/hc_list_row.py list <bundleOrDir> <cat> [--grep name,mainData]
  python tools/hc_list_row.py show <bundle> <cat> <id>
  python tools/hc_list_row.py diff <bundleA> <cat> <idA> <bundleB> <cat> <idB>

  # 例：原版上衣全表 / 某一行逐列 / 与自制件的行逐列 diff
  python tools/hc_list_row.py list "D:\\game_copy\\HC\\abdata\\list\\characustom\\000_00.unity3d" co_top --grep ワンピ
  python tools/hc_list_row.py show "...\\000_00.unity3d" co_top 18
  python tools/hc_list_row.py diff "...\\000_00.unity3d" co_top 18 "...\\list\\characustom" co_top <mod-row-id>
"""
import os
import sys

import UnityPy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'ab'))
import hc_list  # noqa: E402

COL_ID = 26
COL_NAME = 42
COL_MAIN_AB = 31
COL_MAIN_DATA = 32


def iter_rows(path, cat):
    """(source file, ListData, row) for every TextAsset of `cat` in a bundle or a directory."""
    if os.path.isdir(path):
        files = [os.path.join(path, f) for f in sorted(os.listdir(path)) if f.lower().endswith('.unity3d')]
    else:
        files = [path]
    for p in files:
        try:
            env = UnityPy.load(p)
        except Exception:
            continue
        for o in env.objects:
            if o.type.name != 'TextAsset':
                continue
            ta = o.read()
            if not ta.m_Name.startswith(cat + '['):
                continue
            raw = ta.m_Script.encode('utf-8', 'surrogateescape') if isinstance(ta.m_Script, str) else ta.m_Script
            try:
                ld, _ = hc_list.ListData.decode(raw)
            except Exception as e:
                print('DECODE FAIL %s %s: %s' % (os.path.basename(p), ta.m_Name, e))
                continue
            for r in ld.rows:
                yield os.path.basename(p), ld, r


def row_of(bundle, cat, rid):
    for _fn, ld, r in iter_rows(bundle, cat):
        if int(r['id']) == int(rid):
            return ld, r
    return None, None


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == 'list':
        path, cat = argv[1], argv[2]
        grep = None
        rest = argv[3:]
        if rest and rest[0] == '--grep':
            grep = [k.lower() for k in rest[1].split(',') if k]
        n = 0
        print('%-8s %-34s %-34s %-38s %s' % ('id', 'name', 'mainData', 'mainAB', 'file'))
        for fn, ld, r in iter_rows(path, cat):
            v = dict(zip(ld.cols, r['values']))
            nm, md, ab = v.get(COL_NAME, '?'), v.get(COL_MAIN_DATA, '?'), v.get(COL_MAIN_AB, '?')
            if grep and not any(k in str(nm).lower() or k in str(md).lower() for k in grep):
                continue
            print('%-8s %-34s %-34s %-38s %s' % (r['id'], nm, md, ab, fn if os.path.isdir(path) else ''))
            n += 1
        print('--- %d row(s) ---' % n)
        return 0
    if cmd == 'show':
        ld, r = row_of(argv[1], argv[2], argv[3])
        if r is None:
            sys.exit('row %s not found' % argv[3])
        print('row %s kind=%s cols=%s' % (r['id'], r['kind'], ld.cols))
        for cid, v in zip(ld.cols, r['values']):
            print('  %-5s %r' % (cid, v))
        return 0
    if cmd == 'diff':
        la, ra = row_of(argv[1], argv[2], argv[3])
        lb, rb = row_of(argv[4], argv[5], argv[6])
        if ra is None or rb is None:
            sys.exit('row missing')
        print('cols only in A: %s' % sorted(set(la.cols) - set(lb.cols)))
        print('cols only in B: %s' % sorted(set(lb.cols) - set(la.cols)))
        va = dict(zip(la.cols, ra['values']))
        vb = dict(zip(lb.cols, rb['values']))
        print('%-6s %-32s %-32s' % ('col', 'A=' + argv[3], 'B=' + argv[6]))
        n = 0
        for c in sorted(set(va) | set(vb)):
            a, b = va.get(c, '<absent>'), vb.get(c, '<absent>')
            if a != b:
                print('%-6s %-32r %-32r' % (c, a, b))
                n += 1
        print('--- %d differing columns ---' % n)
        return 0
    sys.exit('unknown command ' + cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))