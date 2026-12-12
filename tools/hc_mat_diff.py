# -*- coding: utf-8 -*-
"""Full typetree diff of two Materials, including the shader-keyword set Unity 2021 stores.

`m_ShaderKeywords` is gone in Unity 2021: the keywords live in `m_ValidKeywords` /
`m_InvalidKeywords`, and a bundle-authored keyword set is what decides whether the shader
takes the rim-light / receive-shadow / normal-map branches at all. A mod material that is
missing a keyword renders flat no matter what the float knobs say, so the diff has to show
those fields.

  python tools/hc_mat_diff.py <bundleOrAssetA> <materialNameA> <bundleB> <materialNameB>
"""
import sys

import UnityPy


def find(path, mat):
    env = UnityPy.load(path)
    for o in env.objects:
        if o.type.name != 'Material':
            continue
        t = o.read_typetree()
        if t.get('m_Name') == mat:
            return t
    raise SystemExit('material %r not in %s' % (mat, path))


def flat(d, prefix=''):
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out.update(flat(v, prefix + '/' + str(k)))
    elif isinstance(d, list):
        for i, v in enumerate(d):
            out.update(flat(v, prefix + '[%d]' % i))
    else:
        out[prefix] = d
    return out


def main(argv):
    a = flat(find(argv[0], argv[1]))
    b = flat(find(argv[2], argv[3]))
    keys = sorted(set(a) | set(b))
    print('%-60s %-28s %-28s' % ('key', argv[1], argv[3]))
    n = 0
    for k in keys:
        va, vb = a.get(k, '<absent>'), b.get(k, '<absent>')
        if va != vb:
            print('%-60s %-28s %-28s' % (k, va, vb))
            n += 1
    print('--- %d differing keys ---' % n)
    for k in ('/m_ValidKeywords', '/m_InvalidKeywords', '/m_ShaderKeywords', '/m_CustomRenderQueue'):
        print('%-24s A=%s' % (k, a.get(k, '<absent>')))
        print('%-24s B=%s' % (k, b.get(k, '<absent>')))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))