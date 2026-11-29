# -*- coding: utf-8 -*-
"""Build a HC clothing list bundle (co_top / co_bot / ...) from a copied vanilla row.

Differences from hc_package.py list:
  * every AssetBundle cell that pointed at the *source* clothing bundle is retargeted,
    not just MainAB.  Clothing rows carry 4-5 AB columns (MainAB, MainTexAB,
    ColorMaskAB, OverBodyMaskAB, OverBraMaskAB, ThumbAB); leaving the texture ones on
    the vanilla path silently shows vanilla textures.
  * column ids are resolved from the decoded list, so a missing column is an error
    instead of a silent mis-slot.

usage:
  python tools/hc_cloth_list.py \
    --base-list "D:\\game_copy\\HC\\abdata\\list\\characustom\\000_00.unity3d" \
    --base-ta "co_top[000_00]" --copy-row 3 --id 845010 --name "[Hanabi] top" \
    --main-ab chara/MOD/hanabi/cloth/hanabi_top.unity3d --main-data p_cf_top_tshirt00 \
    --thumb-ab chara/thumb/co_top_00.unity3d --thumb-tex p_cf_top_tshirt00 \
    --template "D:\\game_copy\\HC\\abdata\\list\\characustom\\000_112203_jojismock.unity3d" \
    --list-name 000_845010 --out work/out/list/000_845010_hanabi_top.unity3d
"""
import argparse, copy, os, sys

import UnityPy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "ab"))
import hc_list
import hc_package as HP

# characustom column ids (measured on co_top[000_00], 39 cols)
COL_ID = 26
COL_NAME = 42
COL_MANIFEST = 33
COL_MAIN_AB = 31
COL_MAIN_DATA = 32
COL_THUMB_AB = 67
COL_THUMB_TEX = 68
# MainTexAB / ColorMaskAB live inside the mod bundle -> must be retargeted.
# OverBodyMaskAB / OverBraMaskAB point at a *body mask* texture that is referenced by the
# list row, not by the prefab, so it is NOT part of the extracted bundle; retargeting them
# makes the game look for a texture that is not there.  Keep them on the source bundle
# unless the mod bundle really contains that texture (--retarget-mask).
COL_TEXTURE_ABS = (37, 5)
COL_MASK_ABS = (49, 51)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-list", required=True, help="vanilla list bundle holding the row to copy, e.g. 000_00.unity3d")
    ap.add_argument("--base-ta", required=True, help="TextAsset name, e.g. co_top[000_00]")
    ap.add_argument("--copy-row", type=int, required=True, help="row id to copy")
    ap.add_argument("--id", type=int, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--main-ab", required=True)
    ap.add_argument("--main-data", required=True)
    ap.add_argument("--thumb-ab", default=None, help="default: keep the row's thumb AB")
    ap.add_argument("--thumb-tex", default=None)
    ap.add_argument("--template", required=True, help="small list bundle used as container (its TextAsset is replaced)")
    ap.add_argument("--list-name", required=True, help="e.g. 000_845010; TextAsset becomes <prefix>[845_010]")
    ap.add_argument("--retarget-mask", action="store_true",
                    help="also retarget OverBodyMaskAB / OverBraMaskAB (only if the mod bundle contains those textures)")
    ap.add_argument("--no-mask", action="store_true",
                    help="zero the body/bra mask columns so no part of the body is hidden")
    ap.add_argument("--set", action="append", default=[], metavar="COL=VALUE",
                    help="overwrite one list column by id, e.g. --set 7=2 (co_top Coordinate: "
                         "2 = one-piece outfit, the game then disables the bottom slot)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    env = UnityPy.load(a.base_list)
    raw = None
    for o in env.objects:
        if o.type.name == "TextAsset" and o.read_typetree().get("m_Name") == a.base_ta:
            raw = HP.textasset_bytes(o)
            break
    if raw is None:
        sys.exit("%s not found in %s" % (a.base_ta, a.base_list))
    ld, _ = hc_list.ListData.decode(raw)
    src = [r for r in ld.rows if r["id"] == a.copy_row]
    if not src:
        sys.exit("row id %s not found in %s" % (a.copy_row, a.base_ta))
    src = src[0]
    old_ab = str(src["values"][ld.cols.index(COL_MAIN_AB)])
    row = {"id": a.id, "kind": src["kind"], "values": list(src["values"])}

    def put(cid, value):
        if cid not in ld.cols:
            sys.exit("column %d missing from %s" % (cid, a.base_ta))
        row["values"][ld.cols.index(cid)] = value

    put(COL_ID, str(a.id))
    put(COL_NAME, a.name)
    put(COL_MANIFEST, "abdata")
    put(COL_MAIN_AB, a.main_ab)
    put(COL_MAIN_DATA, a.main_data)
    if a.thumb_ab:
        put(COL_THUMB_AB, a.thumb_ab)
    if a.thumb_tex:
        put(COL_THUMB_TEX, a.thumb_tex)

    # retarget every texture AB that used to point at the source bundle
    retargeted = []
    mask_kept = []
    cols_to_fix = list(COL_TEXTURE_ABS) + (list(COL_MASK_ABS) if a.retarget_mask else [])
    for cid in cols_to_fix:
        if cid not in ld.cols:
            continue
        i = ld.cols.index(cid)
        if str(row["values"][i]) == old_ab:
            row["values"][i] = a.main_ab
            retargeted.append(cid)
    for cid in COL_MASK_ABS:
        if cid not in ld.cols or a.retarget_mask:
            continue
        i = ld.cols.index(cid)
        if str(row["values"][i]) == old_ab:
            mask_kept.append(cid)
    # body/bra masks: vanilla rows point them at a mask authored for the *source* garment.
    # A t-shirt's mask hides the shoulders (its sleeves) -- worn by a halter top the body
    # is then cut away where this garment has nothing, i.e. the character is hollowed out.
    # --no-mask zeroes both pairs so the body always stays whole.
    if a.no_mask:
        for cid in (48, 49, 50, 51):
            if cid in ld.cols:
                row["values"][ld.cols.index(cid)] = "0"
        print("LIST> body/bra mask columns zeroed (no body is hidden by this garment)")
    print("LIST> row id=%d name=%r" % (a.id, a.name))
    for spec in a.set:
        cid_s, _, val = spec.partition("=")
        cid = int(cid_s)
        if cid not in ld.cols:
            sys.exit("column %d missing from %s" % (cid, a.base_ta))
        old = row["values"][ld.cols.index(cid)]
        row["values"][ld.cols.index(cid)] = val
        print("LIST> col %d: %r -> %r" % (cid, old, val))
    # every value must stay a string: the game's ChaListData deserializer reads each one as a
    # memorypack string, so an integer cell desyncs the whole row and the boot-time list load
    # throws (Length header size is larger than buffer size) -> black screen at startup.
    bad = [(c, v) for c, v in zip(ld.cols, row["values"]) if not isinstance(v, str)]
    if bad:
        sys.exit("non-string list values: %r" % (bad,))
    print("LIST> main %s -> %s" % (old_ab, a.main_ab))
    print("LIST> texture AB columns retargeted: %s" % (retargeted or "none (already different)"))
    if mask_kept:
        print("LIST> mask AB columns kept on the source bundle: %s (bundle has no body-mask texture)" % mask_kept)

    out = hc_list.ListData(version=ld.version, category=ld.category, unknown=ld.unknown,
                           cols=list(ld.cols), rows=[row]).encode()
    # copy the template list bundle, replace its single TextAsset payload
    tenv = UnityPy.load(a.template)
    sf = HP.serialized_file(tenv)
    tas = [o for o in tenv.objects if o.type.name == "TextAsset"]
    if not tas:
        sys.exit("template %s has no TextAsset" % a.template)
    keep = tas[0]
    for o in tas[1:]:
        del sf.objects[o.path_id]
    t = keep.read_typetree()
    prefix = a.base_ta.split("[", 1)[0]
    digits = a.list_name.split("_", 1)[1]
    if digits.isdigit() and len(digits) == 6:
        digits = "%d_%s" % (int(digits[:3]), digits[3:])
    t["m_Name"] = "%s[%s]" % (prefix, digits)
    t["m_Script"] = out.decode("utf-8", "surrogateescape")
    keep.save_typetree(t)

    anchor = None
    for o in tenv.objects:
        if o.type.name == "Texture2D":
            anchor = o.path_id
            break
    for o in tenv.objects:
        if o.type.name == "AssetBundle":
            ab = o.read_typetree()
            proto = ab.get("m_Container", [[None, {}]])[0][1]
            info = copy.deepcopy(proto)
            info["asset"] = {"m_FileID": 0, "m_PathID": keep.path_id}
            # 包身份：原版列表包的 m_Name / m_AssetBundleName 都等于它自己的路径。照抄模板会得到
            # 十几个包同一个 'list/characustomtrial/000_00.unity3d'，Unity 按名字判重时会把后加载的
            # 那份当成"同一份已经加载过"而整包拒绝。
            package = "list/characustom/" + os.path.basename(a.out)
            ab["m_Name"] = package
            ab["m_AssetBundleName"] = package
            ab["m_Container"] = [[t["m_Name"], info]]
            HP.rebuild_preload(tenv, ab)
            o.save_typetree(ab)
    path = HP.save(tenv, a.out)
    # 每个列表行都是同一份模板包的副本；不改内部 CAB 名的话，第二个列表包 LoadFromFile 会被
    # Unity 判成 "another AssetBundle with the same files is already loaded" 而整个不加载。
    HP.rename_cabs(path)
    print("LIST> wrote", path, os.path.getsize(path), "bytes")

    # round-trip check
    chk = UnityPy.load(path)
    for o in chk.objects:
        if o.type.name == "TextAsset":
            ld2, _ = hc_list.ListData.decode(HP.textasset_bytes(o))
            r2 = ld2.rows[0]
            print("LIST> verify id=%s cols=%d name=%r mainAB=%r mainData=%r" % (
                r2["id"], len(ld2.cols), r2["values"][ld2.cols.index(COL_NAME)],
                r2["values"][ld2.cols.index(COL_MAIN_AB)], r2["values"][ld2.cols.index(COL_MAIN_DATA)]))


if __name__ == "__main__":
    main()
