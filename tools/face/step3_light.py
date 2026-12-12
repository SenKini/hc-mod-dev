# -*- coding: utf-8 -*-
"""Face step 3: put the skin submeshes on the game's native skin shader.

Problem it fixes: the delivered pack renders the face with `lif_main_acs`
(`_TypeSelect=0`, `_RimLight=0`, `_Shadow_power=0`, `_LightCancel=1`) -- a flat
material that ignores the scene light.  The stock head uses `cf_m_head_00` on
`lif_main_skin_head` (`_TypeSelect=3`, `_RimLight=1`, `_Shadow_power=0.66`,
`_ReceiveShadows=1`, `_Ligjht_influence=1`), i.e. a lit skin with the shadow
ramp, rim light and the nose/AO shading that makes a face read as 3D.  The pack
already carries a ready skin_head material, `cm_m_face_hanabi`, whose floats
match `cf_m_head_00` one for one; it simply was never assigned.

What this step does:

  * `cf_O_face` material slot 1 (the 3222-triangle skin shell -- face, scalp,
    ears, neck) -> `cm_m_face_hanabi`;
  * that material's stock-UV decal slots (`_expressionmap`, `_Lip_*`,
    `_Nose_texture`, `_Cheek_texture`, `_Detail_mask_*`, `_Texture2`,
    `_shadematcap`, `_Lamp`) are pointed at the pack's black texture, because
    every one of them is painted in the *stock* UV layout and the pack samples
    them with its own atlas UVs -- left on, they splash stock features (a whole
    painted mouth, a blush layer, a red scalp from the matcap, a lamp blob in
    the wrong place) over the source art.  They are set to black rather than to
    null: a null texture samples *white*, which switches those passes on
    everywhere instead of off.

Slots 2..9 stay untouched: the lash / brow / eye / mouth pieces are painted
strokes and flat-colour fills, and the skin head shader's rim light turns them
glossy.  Only the skin shell moves.

`--check` prints the current assignments without writing anything.

The renderer is switched to cast shadows (`m_CastShadows` 0 -> 1).  The stock
`cf_O_face` is `cast=1`; the pack shipped `cast=0`, so the head threw no shadow
at all: the jaw cast nothing onto the neck, the fringe cast nothing onto the
forehead.  The neck is *body* mesh with the game's own skin, so with no contact
shadow the head/neck junction was a hard tone step -- the head read as a
separate, flatter piece of skin.  With the flag on, the junction carries the
same warm shadow band the stock head has (measured at the jaw ring: the
neck-side green drops 197 -> 183 against stock's 163, and the chin lands on
stock's level).

The line / outline pass is switched off (`_Line_power=0`).  The stock face is a
single clean shell, so the outline reads as ink around the silhouette; the pack
splits its face into ~60 islands (brow strokes, lash strokes, lip shape, tear,
jaw), and the outline pass draws its inverted hull around *every* one of them --
red-brown arcs over the brows and lips that the source art does not have.  The
art already carries its own ink, so the shader's ink is not wanted here.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bundle import Bundle, diff                                  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEF_IN = os.path.join(ROOT, "dist/Sparkle_Head/abdata/chara/MOD/hanabi"
                            "/hanabi_head01.unity3d")
RENDERER = "cf_O_face"
STOCK_DECALS = ["_expressionmap", "_Lip_texture", "_Lip_line_texture",
                "_Nose_texture", "_Cheek_texture", "_Detail_mask_01",
                "_Detail_mask_02", "_Texture2", "_shadematcap", "_Lamp"]
# Only `_Rim_color` is taken from stock: its alpha is 0 there, which switches the
# rim term off (the pack's white rim drew a halo along the silhouette).
# `_Line_color` is deliberately *left at the pack's white*: the shader feeds that
# colour into its ink, and stock's brown (0.425,0.286,0.286) turns the art's black
# brow / lash / lip strokes a saturated dark red (measured: the brow's darkest
# pixel goes 3,1,1 -> 111,0,6 with the brown, 16,0,0 with white).
# The albedo tint colours (`_Color`, `_Main_color`, ...) are left alone too: the
# atlas is authored "colour as seen", so stock's warm multipliers would tint it
# twice.
STOCK_EFFECT_COLORS = {"_Rim_color": (1.0, 1.0, 1.0, 0.0)}
# the outline pass is off: the pack's decal islands would each get an ink hull.
# `_Line_color_power` tints the *art's own* dark strokes with `_Line_color`; the
# source art already carries its ink, so the tint is off too (measured: with the
# tint on, the art's neutral 31,22,23 brow strokes render red-dominant, 90,1,10;
# with it off they render 16,0,0, against the delivered pack's 27,11,12).
LINE_FLOATS = {"_Line_power": 0.0, "_Line_color_power": 0.0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", default=DEF_IN)
    ap.add_argument("--out", default=os.path.join(
        ROOT, "out/scratch/face/step3_light.unity3d"))
    ap.add_argument("--material", default="cm_m_face_hanabi")
    ap.add_argument("--slots", default="1")
    ap.add_argument("--keep-decals", action="store_true")
    ap.add_argument("--keep-colors", action="store_true")
    ap.add_argument("--keep-line", action="store_true",
                    help="leave the outline (line) pass as stock has it")
    ap.add_argument("--keep-cast", action="store_true",
                    help="leave m_CastShadows as the pack has it (0)")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()

    b = Bundle(a.src)
    robj, rtree = b.renderer(RENDERER)
    slots = [int(x) for x in a.slots.split(",")]
    old = [b.name.get(e["m_PathID"]) for e in rtree["m_Materials"]]
    print("SLOTS> %d -> %s" % (len(old), old))
    print("CAST>  %s m_CastShadows=%s (stock: 1)"
          % (RENDERER, rtree.get("m_CastShadows")))

    mobj = b.material(a.material)
    mtree = mobj.read_typetree()
    shader = b.shader_name(mtree)
    fl = {e[0]: e[1] for e in mtree["m_SavedProperties"]["m_Floats"]}
    print("MAT>   %s  shader=%s" % (a.material, shader))
    for k in ("_TypeSelect", "_RimLight", "_Shadow_power", "_LightCancel",
              "_ReceiveShadows", "_Ligjht_influence", "_Line_power",
              "_Line_width"):
        print("       %-20s %s" % (k, fl.get(k, "-")))
    # the shader object lives in a shared shader bundle, so identify the family
    # by its signature instead of its name: skin-head = type 3 + rim + shadow
    # ramp + the runtime skin render-texture slot
    assert fl.get("_TypeSelect") == 3.0 and fl.get("_RimLight") == 1.0 \
        and fl.get("_Shadow_power", 0) > 0 \
        and b.texenv(mtree, "_Create_jm_main_skin_head") is not None, \
        "%s does not look like the native skin-head material" % a.material

    print("DECALS> " + " ".join(
        "%s=%s" % (k, b.texture_name((b.texenv(mtree, k) or {})
                                     .get("m_Texture", {}).get("m_PathID", 0)))
        for k in STOCK_DECALS))

    if a.check:
        return
    # ---- 1. skin shell -> skin-head material
    for k in slots:
        rtree["m_Materials"][k] = {"m_FileID": 0, "m_PathID": mobj.path_id}
    b.patch(robj, rtree)
    # ---- 2. drop the stock-UV decals
    if not a.keep_decals:
        sp = mtree["m_SavedProperties"]
        # Point them at the pack's own 16x16 black texture rather than at null:
        # a null texture samples white in Unity, which would switch the passes
        # *on* everywhere instead of off (measured: the skin-head ink pass then
        # lifts the art's dark brown strokes to a saturated dark red).
        black = None
        for e in sp["m_TexEnvs"]:
            if e[0] == "_Lip_texture":
                black = dict(e[1]["m_Texture"])
        assert black, "pack has no _Lip_texture to borrow the black texture from"
        hit = 0
        for e in sp["m_TexEnvs"]:
            if e[0] in STOCK_DECALS:
                e[1]["m_Texture"] = dict(black)
                hit += 1
        print("BLACK> %d decal slots -> %s"
              % (hit, b.texture_name(black["m_PathID"])))
        assert hit == len(STOCK_DECALS)
    # ---- 3. adopt the stock effect colours
    if not a.keep_colors:
        sp = mtree["m_SavedProperties"]
        seen = set()
        newc = []
        for k, c in sp["m_Colors"]:
            if k in STOCK_EFFECT_COLORS:
                r, g2, b2, al = STOCK_EFFECT_COLORS[k]
                newc.append((k, {"r": r, "g": g2, "b": b2, "a": al}))
                seen.add(k)
                print("COLOR> %-16s %s" % (k, STOCK_EFFECT_COLORS[k]))
            else:
                newc.append((k, c))
        assert seen == set(STOCK_EFFECT_COLORS), "missing colour slots"
        sp["m_Colors"] = newc
    # ---- 4. outline pass off (see the module docstring)
    if not a.keep_line:
        sp = mtree["m_SavedProperties"]
        hit = set()
        newf = []
        for e in sp["m_Floats"]:
            if e[0] in LINE_FLOATS:
                newf.append((e[0], LINE_FLOATS[e[0]]))
                hit.add(e[0])
                print("FLOAT> %-16s %s -> %s" % (e[0], e[1], LINE_FLOATS[e[0]]))
            else:
                newf.append((e[0], e[1]))
        assert hit == set(LINE_FLOATS), "missing float slots: %s" % (
            set(LINE_FLOATS) - hit)
        sp["m_Floats"] = newf
    b.patch(mobj, mtree)
    # ---- 5. cast shadows (see the module docstring)
    if not a.keep_cast:
        was = rtree.get("m_CastShadows")
        rtree["m_CastShadows"] = 1
        b.patch(robj, rtree)
        print("CAST>  %s m_CastShadows %s -> 1" % (RENDERER, was))

    b.save(a.out)
    print("SAVED> %s (%d B)" % (a.out, os.path.getsize(a.out)))
    diff(a.src, a.out)


if __name__ == "__main__":
    main()