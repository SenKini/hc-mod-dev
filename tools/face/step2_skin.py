# -*- coding: utf-8 -*-
"""Face step 2: put the face's baked skin on the game character's skin tone.

Problem it fixes: the pack's albedo is the source art, and the *face front* was
painted for the source character -- it carries a tan the game's skin does not
have.  The stock face does not carry a baked tone at all: the game builds a skin
render texture per character (`_Create_jm_main_skin_head`) and never pushes it
into a third-party face material (bridge log: `skinreg
slot=_Create_jm_main_skin_head noTexture`, even with the slot present), so a
custom head cannot follow the skin slider at run time.  What it can do is sit on
the delivered character's tone.

The atlas is *not* one tone: the face front is 240,188,178..247,223,221 while
the rest of the shell (back of the skull, scalp cap, ears, neck) is the
near-neutral 249,245,245 that already matches the body.  Only the face front is
off, so only the face front moves -- the makeup and the rest of the head must
come out of this step bit for bit as they went in.

How -- a weighted, detail-preserving recolour in linear space:

    base  = low pass of the atlas' plain-skin texels (the *large scale* cast)
    dev   = max_c |log(texel_c / base_c)|          (how far this texel is
                                                    from the local skin)
    w_sat = 1 for saturated skin, 0 for the near-neutral shell fill
    w_fea = 1 for plain skin, 0 for painted features (blush, lip line, liner,
            tear, dark line art) -- they are small-scale, so `dev` catches them
    new   = texel * (target / base) ** (w_sat * w_fea)

`target` is the game's own face skin albedo (the plain cells of the runtime skin
render texture, 1.000, 0.882, 0.847 linear = the character's skin colour),
warmed by one closed-loop iteration against the stock head's render.

A second, small region is done the same way: the back and sides of the skull are
UV-pinched onto one point of the atlas background, so that whole shell samples a
single near-neutral texel.  It is skin too, and it gets the full weight --
otherwise the head is two tones with a seam at the hairline.

Everything the two weights reject is multiplied by 1 (bit-exact), and the
weights are smooth, so no step can appear in the soft gradients they follow.
The texture is uncompressed RGBA32 with a single mip, so the edit is a byte
write into `image data` -- no re-encode, no resampling.

`--dry` reports the tone before / after, the texels changed and the per-zone
invariance checks (features and shell fill must not move) without writing.
"""
import argparse
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bundle import Bundle, diff                                  # noqa: E402
from meshio import CH_UV0, FaceMesh                              # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEF_IN = os.path.join(ROOT, "dist/Sparkle_Head/abdata/chara/MOD/hanabi"
                            "/hanabi_head01.unity3d")
# plain skin of the runtime skin render texture (bridge: skinreg mean over the
# uniform cells) -- the character's face skin colour in linear space
GAME_SKIN = (1.000, 0.882, 0.847)


def srgb_to_lin(c):
    c = np.asarray(c, dtype=np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def lin_to_srgb(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92,
                    1.055 * c ** (1 / 2.4) - 0.055) * 255.0


def luminance(lin):
    return (0.2126 * lin[..., 0] + 0.7152 * lin[..., 1]
            + 0.0722 * lin[..., 2])


def box_blur(m, r):
    """Separable box blur, edges clamped (mask feathering, no scipy)."""
    out = m.astype(np.float64)
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (r, r)
        p = np.pad(out, pad, mode="edge")
        acc = np.zeros_like(out)
        n = p.shape[axis]
        for k in range(2 * r + 1):
            sl = [slice(None), slice(None)]
            sl[axis] = slice(k, n - (2 * r - k))
            acc += p[tuple(sl)]
        out = acc / (2 * r + 1)
    return out


def uv_region(bundle, mesh_name, subs, w, h, dilate):
    """Texels a set of submeshes actually samples (their triangles, dilated)."""
    m = FaceMesh(bundle, mesh_name)
    uv = m.lay.read(m.buf, CH_UV0)
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    for k in subs:
        a, n = m.sub_ranges[k]
        for tri in m.index[a:a + n]:
            pts = [(uv[i][0] * w, (1.0 - uv[i][1]) * h) for i in tri]
            d.polygon(pts, fill=255)
    msk = np.asarray(img) > 0
    # PIL draws top-down, the texture's `image data` is bottom-up: flip so the
    # mask lines up with the texel array.
    msk = msk[::-1]
    if dilate:
        msk = box_blur(msk.astype(np.float64), dilate) > 0.02
    return msk


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", default=DEF_IN)
    ap.add_argument("--out", default=os.path.join(
        ROOT, "out/scratch/face/step2_skin.unity3d"))
    ap.add_argument("--tex", default="cf_t_head")
    ap.add_argument("--subs", default="1",
                    help="submeshes whose UV area is allowed to change")
    ap.add_argument("--target", default="1.0,0.7369,0.6567",
                    help="target skin albedo, linear R,G,B")
    ap.add_argument("--gain", type=float, default=1.0)
    ap.add_argument("--grade", default="1,1,1",
                    help="pure per-channel linear gain on the delivered atlas "
                         "(closed-loop correction against the body skin; "
                         "skips the ratio step and keeps the mask/protection "
                         "rules of the ratio step)")
    ap.add_argument("--radius", type=int, default=96,
                    help="low-pass radius in texels (must exceed the features)")
    ap.add_argument("--sat", default="0.02,0.05",
                    help="saturation gate: 0 below, 1 above (shell fill ~0.02, "
                         "face skin ~0.13)")
    ap.add_argument("--dev", default="0.06,0.18",
                    help="feature protection on the log deviation from the "
                         "local skin")
    ap.add_argument("--feather", type=int, default=2)
    ap.add_argument("--dilate", type=int, default=4)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    target = np.array([float(x) for x in a.target.split(",")]) * a.gain
    grade = np.array([float(x) for x in a.grade.split(",")])
    if np.any(grade != 1.0):
        print("GRADE> per-channel linear gain %s (ratio target skipped)"
              % (grade.tolist(),))
    sat0, sat1 = [float(x) for x in a.sat.split(",")]
    dev0, dev1 = [float(x) for x in a.dev.split(",")]

    b = Bundle(a.src)
    tobj = b.find("Texture2D", a.tex)
    t = tobj.read_typetree()
    w, h = t["m_Width"], t["m_Height"]
    fmt = t["m_TextureFormat"]
    raw = bytes(t["image data"])
    assert fmt == 4, "expected RGBA32 (format 4), got %d" % fmt
    assert len(raw) == w * h * 4, "unexpected image data size %d" % len(raw)
    arr = np.frombuffer(raw, np.uint8).reshape(h, w, 4).astype(np.float64)
    lin = srgb_to_lin(arr[..., :3] / 255.0)

    v = arr[..., :3].max(2) / 255.0
    mn = arr[..., :3].min(2) / 255.0
    s = (v - mn) / np.maximum(v, 1e-6)
    Lt = luminance(lin)
    subs = [int(x) for x in a.subs.split(",") if x != ""]
    region = uv_region(a.src, "cf_O_face", subs, w, h, a.dilate)

    # ---- low pass of plain skin only: a dark feature must not drag its own
    # base down (then the ratio goes to 1 and the feature turns skin bright)
    skin = region & (Lt > 0.20) & (s < 0.34)
    mm = box_blur(skin.astype(np.float64), a.radius)
    fallback = np.median(lin[skin], axis=0)
    base = np.empty_like(lin)
    for c in range(3):
        base[..., c] = box_blur(lin[..., c] * skin, a.radius) \
            / np.maximum(mm, 1e-6)
        base[..., c] = np.where(mm > 0.15, base[..., c], fallback[c])
    base = np.maximum(base, 1e-4)

    # ---- weights.  No smoothing of the weights themselves: the ink strokes are
    # one texel wide, a blur would pull them back under the feature threshold;
    # the ramps are smooth because they follow the paint's own gradients.
    dev = np.max(np.abs(np.log(np.maximum(lin, 1e-5) / base)), axis=2)
    w_sat = np.clip((s - sat0) / max(sat1 - sat0, 1e-6), 0.0, 1.0)
    w_fea = 1.0 - np.clip((dev - dev0) / max(dev1 - dev0, 1e-6), 0.0, 1.0)
    wfin = w_sat * w_fea * region
    # The back and sides of the skull are UV-pinched onto a single point of the
    # atlas, so the whole shell behind the face picture samples one texel of the
    # *empty* atlas background (249,245,245 -- near neutral, s 0.02, outside the
    # painted UV area, so both weights above reject it).  Left alone that shell
    # renders as a bright blank, and the head reads as two tones with a seam at
    # the hairline.  Those texels are skin, not paint: give them the full weight.
    m = FaceMesh(a.src, "cf_O_face")
    uv = m.lay.read(m.buf, CH_UV0)
    p = m.pos * 1000.0
    hits = np.zeros((h, w), dtype=bool)
    for k in subs:
        al, nl = m.sub_ranges[k]
        t3 = m.index[al:al + nl]
        cu = uv[t3].mean(1)
        xi = np.clip((cu[:, 0] * w).astype(int), 0, w - 1)
        yi = np.clip(((1.0 - cu[:, 1]) * h).astype(int), 0, h - 1)
        hits[yi, xi] = True
    blank = (~region) & (s < sat0) & (Lt > 0.50)
    pinch = (box_blur(hits.astype(np.float64), 3) > 0.02) & blank
    wfin = np.where(pinch, 1.0, wfin)
    print("PINCH> %d blank-shell texels under submesh centroids forced to full "
          "weight (back / sides of the skull, ears)" % int(pinch.sum()))
    nreg = max(1, int(region.sum()))
    wr = wfin[region]
    print("MASK> region %d texels (%.1f%%) | %.1f%% of it is plain skin "
          "(weight 1), %.1f%% partial, %.1f%% held back"
          % (int(region.sum()), 100.0 * region.sum() / (w * h),
             100.0 * (wr > 0.99).mean(),
             100.0 * ((wr > 0.01) & (wr < 0.99)).mean(),
             100.0 * (wr <= 0.01).mean()))

    if np.any(grade != 1.0):
        # pure gain: no ratio against the local skin, so the painted gradients
        # stay as they are and only the overall level/hue moves
        k = np.exp(wfin[..., None] * np.log(grade[None, None, :]))
    else:
        k = np.exp(wfin[..., None] * np.log(target[None, None, :] / base))
    out_lin = lin * k

    new = arr.copy()
    new[..., :3] = lin_to_srgb(out_lin)
    new_u8 = np.clip(np.round(new), 0, 255).astype(np.uint8)
    new_u8[..., 3] = arr[..., 3].astype(np.uint8)      # alpha untouched
    d = np.abs(new_u8[..., :3].astype(int) - arr[..., :3].astype(int))
    dm = d.max(2)
    hit = dm > 0
    print("EDIT> %d texels changed (%.1f%% of atlas), max delta %d, mean "
          "delta over changed %.2f"
          % (int(hit.sum()), 100.0 * hit.sum() / (w * h), int(dm.max()),
             float(d[hit].mean()) if hit.any() else 0.0))
    print("ALPHA> max alpha delta %d"
          % np.abs(new_u8[..., 3].astype(int) - arr[..., 3].astype(int)).max())

    # ---- invariance checks: what must NOT move
    ink = Lt < 0.20                        # drawn line art (ink strokes)
    feat = dev > dev1 + 0.15               # painted features, away from the ramp
    shell = (s < sat0) & ~pinch            # near-neutral fill / sclera
    for name, sel in (("ink (Lt<0.20)", ink & region),
                      ("features (dev>%.2f)" % (dev1 + 0.15), feat & region),
                      ("shell fill (s<%.2f)" % sat0, shell & region),
                      ("outside skin UV area", (~region) & ~pinch)):
        if sel.sum() == 0:
            continue
        print("KEEP> %-24s %6d texels | moved %6d | max delta %d"
              % (name, int(sel.sum()), int((hit & sel).sum()),
                 int(dm[sel].max())))
        assert not (hit & sel).any(), "%s must not change" % name
    moved = hit
    print("FACE> %d texels recoloured | sRGB median %s -> %s"
          % (int(moved.sum()),
             np.median(arr[..., :3][moved], axis=0).astype(int),
             np.median(new_u8[..., :3][moved], axis=0).astype(int)))

    if a.dry:
        print("DRY> nothing written")
        return
    t["image data"] = new_u8.tobytes()
    b.patch(tobj, t)
    b.save(a.out)
    print("SAVED> %s (%d B)" % (a.out, os.path.getsize(a.out)))
    diff(a.src, a.out)


if __name__ == "__main__":
    main()