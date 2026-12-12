# -*- coding: utf-8 -*-
"""Decode Texture2D objects out of a bundle without UnityPy's export chain.

UnityPy 1.25's `Texture2D.image` goes through `UnityPy.export`, which imports the audio
converter and therefore the optional `fmod_toolkit` / `archspec` packages. They are not
installed here, so the pixels are decoded directly from `m_ImageData` with texture2ddecoder.

    from hc_tex import decode_tex
    img = decode_tex(texobj.read())        # -> HxWx4 uint8, RGBA, top-down

CLI:
  python tools/hc_tex.py list <bundle>
  python tools/hc_tex.py save <bundle> <textureName> <out.png>
"""
import struct
import sys

import numpy as np
import texture2ddecoder
import UnityPy
from UnityPy.enums import TextureFormat


def _updown(a):
    """m_ImageData rows are bottom-up; every decoder path here returns them flipped once."""
    return a[::-1].copy()


def _bc_data(raw, w, h, fmt):
    """Level-0 BCn bytes, un-crunched when the bundle stores crunch-compressed mips."""
    if fmt in (TextureFormat.DXT1Crunched, TextureFormat.DXT5Crunched):
        raw = texture2ddecoder.unpack_crunch(raw, w, h, 1 if fmt == TextureFormat.DXT1Crunched else 2)
    return raw


def decode_tex(t):
    """t = UnityPy Texture2D object -> (h, w, 4) uint8 RGBA array, **top-down**.

    The rows in `m_ImageData` are bottom-up (Unity's upload order), so every branch below
    flips once before returning: without it, a PNG saved from this array is upside down and
    writing it back with `bundle_tex_replace.py` (which flips on write) produces a vertically
    mirrored texture - the atlas islands land on the wrong geometry.
    """
    w, h = int(t.m_Width), int(t.m_Height)
    fmt = TextureFormat(int(t.m_TextureFormat))
    raw = t.get_image_data()          # image_data is the empty field; get_image_data() follows m_StreamData
    if isinstance(raw, str):
        raw = raw.encode('latin-1')
    raw = bytes(raw)
    # m_ImageData holds every mip level; the decoders want level 0 only and crash on extra bytes.
    blocks = max(1, (w + 3) // 4) * max(1, (h + 3) // 4)
    need = {TextureFormat.DXT1: blocks * 8, TextureFormat.DXT1Crunched: blocks * 8,
            TextureFormat.DXT5: blocks * 16, TextureFormat.DXT5Crunched: blocks * 16,
            TextureFormat.BC7: blocks * 16,
            TextureFormat.RGBA32: w * h * 4, TextureFormat.ARGB32: w * h * 4,
            TextureFormat.RGB24: w * h * 3, TextureFormat.Alpha8: w * h,
            TextureFormat.R8: w * h, TextureFormat.RHalf: w * h * 2}.get(fmt)
    if need and len(raw) > need:
        raw = raw[:need]
    if fmt in (TextureFormat.DXT1, TextureFormat.DXT1Crunched):
        bgra = texture2ddecoder.decode_bc1(_bc_data(raw, w, h, fmt), w, h)
        a = np.frombuffer(bgra, np.uint8).reshape(h, w, 4)
        return _updown(a[:, :, [2, 1, 0, 3]])
    if fmt in (TextureFormat.DXT5, TextureFormat.DXT5Crunched):
        bgra = texture2ddecoder.decode_bc3(_bc_data(raw, w, h, fmt), w, h)
        a = np.frombuffer(bgra, np.uint8).reshape(h, w, 4)
        return _updown(a[:, :, [2, 1, 0, 3]])
    if fmt in (TextureFormat.BC7,):
        bgra = texture2ddecoder.decode_bc7(raw, w, h)
        a = np.frombuffer(bgra, np.uint8).reshape(h, w, 4)
        return _updown(a[:, :, [2, 1, 0, 3]])
    if fmt in (TextureFormat.RGBA32,):
        return _updown(np.frombuffer(raw, np.uint8).reshape(h, w, 4))
    if fmt in (TextureFormat.ARGB32,):
        a = np.frombuffer(raw, np.uint8).reshape(h, w, 4)
        return _updown(a[:, :, [1, 2, 3, 0]])
    if fmt in (TextureFormat.RGB24,):
        a = np.frombuffer(raw, np.uint8).reshape(h, w, 3)
        return _updown(np.concatenate([a, np.full((h, w, 1), 255, np.uint8)], axis=2))
    if fmt in (TextureFormat.Alpha8, TextureFormat.R8):
        a = np.frombuffer(raw, np.uint8).reshape(h, w, 1)
        out = np.full((h, w, 4), 255, np.uint8)
        out[:, :, 3] = a[:, :, 0]
        return _updown(out)
    if fmt in (TextureFormat.RHalf,):
        a = np.frombuffer(raw, np.float16).reshape(h, w, 1).astype(np.float32)
        out = np.full((h, w, 4), 255, np.uint8)
        out[:, :, 0] = np.clip(a[:, :, 0] * 255.0, 0, 255).astype(np.uint8)
        out[:, :, 1] = out[:, :, 0]
        out[:, :, 2] = out[:, :, 0]
        return _updown(out)
    raise NotImplementedError('texture format %s (%d)' % (fmt.name, int(fmt)))


def load_texprops(path):
    """name -> decoded RGBA array for every Texture2D in a bundle."""
    env = UnityPy.load(path)
    out = {}
    for o in env.objects:
        if o.type.name != 'Texture2D':
            continue
        t = o.read()
        try:
            out[t.m_Name] = decode_tex(t)
        except Exception as e:
            out[t.m_Name] = e
    return out


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == 'list':
        env = UnityPy.load(argv[1])
        for o in env.objects:
            if o.type.name != 'Texture2D':
                continue
            t = o.read()
            try:
                a = decode_tex(t)
                m = a.reshape(-1, 4).mean(axis=0)
                print('%-30s %4dx%-4d %-14s mean=%s' % (t.m_Name, t.m_Width, t.m_Height,
                                                        TextureFormat(int(t.m_TextureFormat)).name,
                                                        np.round(m, 1).tolist()))
            except Exception as e:
                print('%-30s %4dx%-4d %-14s FAIL %s' % (t.m_Name, t.m_Width, t.m_Height,
                                                        TextureFormat(int(t.m_TextureFormat)).name, e))
        return 0
    if cmd == 'save':
        from PIL import Image
        env = UnityPy.load(argv[1])
        for o in env.objects:
            if o.type.name != 'Texture2D':
                continue
            t = o.read()
            if t.m_Name != argv[2]:
                continue
            Image.fromarray(decode_tex(t)).save(argv[3])
            print('wrote %s' % argv[3])
            return 0
        print('texture %s not found' % argv[2])
        return 1
    print('unknown command %s' % cmd)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))