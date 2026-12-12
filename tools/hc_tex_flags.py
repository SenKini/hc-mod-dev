# -*- coding: utf-8 -*-
"""Texture import flags of a bundle, next to the ones the game's own garments ship with.

Colour space and mip/streaming flags change what the shader samples, so a cloth bundle that
carries a normal map flagged sRGB (or an albedo flagged linear) renders wrong while every
"look" knob still reads normal in the material.

  python tools/hc_tex_flags.py <bundle> [<bundle> ...]
"""
import sys

import UnityPy

KEYS = ('m_Name', 'm_Width', 'm_Height', 'm_TextureFormat', 'm_ColorSpace', 'm_MipCount',
        'm_IsReadable', 'm_CompleteImageSize', 'm_StreamData')


def main(paths):
    for path in paths:
        env = UnityPy.load(path)
        print('=' * 100)
        print(path)
        print('%-30s %6s %6s %-14s %-4s %-4s %-6s' % ('name', 'w', 'h', 'format', 'cs', 'mips', 'compSize'))
        for o in env.objects:
            if o.type.name != 'Texture2D':
                continue
            t = o.read_typetree()
            print('%-30s %6s %6s %-14s %-4s %-4s %-8s' % (
                t.get('m_Name'), t.get('m_Width'), t.get('m_Height'),
                t.get('m_TextureFormat'), t.get('m_ColorSpace'),
                len(t.get('m_MipImages') or []) or t.get('m_MipCount'), t.get('m_CompleteImageSize')))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))