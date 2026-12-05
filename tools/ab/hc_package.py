# -*- coding: utf-8 -*-
"""Build the pieces of a standalone HC hair mod package (no overwriting of vanilla files).

Subcommands
-----------
  list   build abdata/list/characustom/000_xxx_yyy.unity3d from a template list bundle
  thumb  build a thumbnail bundle (Texture2D + Sprite) from a template bundle
  bundle finalize a hair bundle: prune to the prefab dependency closure, rename
         the prefab root GameObject, rename the CAB name

Examples
--------
  python tools\\hc_package.py list  --template "D:\\game_copy\\HC\\abdata\\list\\characustom\\000_097001_mano_default_hair.unity3d" ^
      --base-list "D:\\game_copy\\HC\\abdata\\list\\characustom\\000_00.unity3d" --copy-row 11 ^
      --id 84500201 --name "[Hanabi] 前发" --main-ab chara/MOD/hanabi/hanabi_hair_f.unity3d ^
      --main-data p_cf_hair_f_84500201 --thumb-ab chara/MOD/hanabi/hanabi_hair_f_thumb.unity3d ^
      --thumb-tex p_cf_hair_f_84500201 --list-name 000_845002 --out work\\pkg\\list\\000_845002_hanabi_hair.unity3d
"""
import argparse, copy, os, random, re, shutil, struct, sys

import UnityPy
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hc_list import ListData

SCRATCH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "work", "_tmp")


def _ser(t):
    """UnityPy maps TextAsset m_Script to str; keep binary lossless."""
    return t


def textasset_bytes(o):
    r = o.reader
    r.Position = o.byte_start
    r.read_aligned_string()
    n = r.read_int()
    return r.read_bytes(n)


def serialized_file(env):
    bf = list(env.files.values())[0]
    return list(bf.files.values())[0]


def walk_pptrs(value, out):
    if isinstance(value, dict):
        if set(value.keys()) == {"m_FileID", "m_PathID"}:
            if value["m_FileID"] == 0 and value["m_PathID"] != 0:
                out.add(value["m_PathID"])
            return
        for v in value.values():
            walk_pptrs(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            walk_pptrs(v, out)


def dependency_closure(env, roots):
    sf = serialized_file(env)
    seen = set()
    todo = [r for r in roots if r in sf.objects]
    while todo:
        pid = todo.pop()
        if pid in seen:
            continue
        seen.add(pid)
        obj = sf.objects[pid]
        try:
            tree = obj.read_typetree()
        except Exception:
            continue
        refs = set()
        walk_pptrs(tree, refs)
        for r in refs:
            if r not in seen and r in sf.objects:
                todo.append(r)
    return seen


def rebuild_preload(env, ab, kept=None):
    """Rebuild AssetBundle.m_PreloadTable and every container entry's slice of it.

    m_Container[i] carries (preloadIndex, preloadSize): the slice of m_PreloadTable that the
    loader walks when that asset is requested. Deleting template objects leaves both the table
    and the slices naming pathIDs that no longer exist, and the loader dereferences every entry
    of a used slice — one dangling entry inside it kills the player on the asset load
    (AccessViolation inside the native hair-change path). Slices pointing outside the table are
    simply never preloaded, which is why the earlier clothing bundles survived.

    The new table is the concatenation of the dependency closures of the surviving container
    assets, one block per distinct closure: exactly what Unity itself writes.
    """
    sf = serialized_file(env)
    live = set(sf.objects) if kept is None else set(kept)
    cache = {}
    table, starts, container = [], {}, []
    for path, info in ab.get("m_Container", []):
        pid = (info.get("asset") or {}).get("m_PathID")
        if pid not in live:
            continue
        if pid not in cache:
            cache[pid] = frozenset(dependency_closure(env, [pid]) & live)
        clo = cache[pid]
        if clo not in starts:
            starts[clo] = len(table)
            table.extend({"m_FileID": 0, "m_PathID": p} for p in sorted(clo))
        info = dict(info)
        info["preloadIndex"] = starts[clo]
        info["preloadSize"] = len(clo)
        container.append([path, info])
    ab["m_Container"] = container
    ab["m_PreloadTable"] = table
    print("BUNDLE> preload rebuilt: %d entries, %d container slices" % (len(table), len(container)))


def rename_cabs(path):
    """Give every internal CAB file (serialized file + .resS) a fresh random name.

    Names come from the bundle's own file table instead of a regex: a greedy regex swallows
    the byte that follows the name (a length field), and replacing it corrupts the bundle.
    """
    env = UnityPy.load(path)
    bundle = list(env.files.values())[0]
    olds = [n for n in bundle.files.keys() if n.startswith("CAB-")]
    del env
    with open(path, "rb") as f:
        data = f.read()
    mapping = {}
    for old in olds:
        suffix = ".resS" if old.endswith(".resS") else ""
        base = old[:-len(suffix)] if suffix else old
        n = len(base) - 4
        new = "CAB-" + "".join(random.choice("0123456789abcdef") for _ in range(n)) + suffix
        mapping[old.encode()] = new.encode()
    for old, new in mapping.items():
        data = data.replace(old, new)
    with open(path, "wb") as f:
        f.write(data)
    if mapping:
        print("CAB> re-CAB %s" % ", ".join("%s->%s" % (o.decode(), n.decode()) for o, n in mapping.items()))


def save(env, out):
    os.makedirs(SCRATCH, exist_ok=True)
    for f in os.listdir(SCRATCH):
        if f.endswith(".unity3d"):
            os.remove(os.path.join(SCRATCH, f))
    env.save(pack="lz4", out_path=SCRATCH)
    produced = [os.path.join(SCRATCH, f) for f in os.listdir(SCRATCH) if f.endswith(".unity3d")]
    if not produced:
        sys.exit("bundle save produced no file in %s" % SCRATCH)
    produced = max(produced, key=os.path.getsize)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    shutil.copyfile(produced, out)
    return out


# ---------------------------------------------------------------- list
def cmd_list(a):
    lines = ListData  # noqa
    src_env = UnityPy.load(a.base_list)
    raw = None
    for o in src_env.objects:
        if o.type.name == "TextAsset" and o.read_typetree().get("m_Name") == a.base_ta:
            raw = textasset_bytes(o)
            break
    if raw is None:
        sys.exit("%s not found in base list" % a.base_ta)
    ld, _ = ListData.decode(raw)
    tpl = [r for r in ld.rows if r["id"] == a.copy_row]
    if not tpl:
        sys.exit("row id %s not found" % a.copy_row)
    row = {"id": a.id, "kind": tpl[0]["kind"], "values": list(tpl[0]["values"])}
    # assign by column id, not by position: categories differ (bo_hair_b carries an extra col 59 before ThumbAB)
    want = {26: str(a.id), 58: "1", 42: a.name, 33: "abdata",
            31: a.main_ab, 32: a.main_data, 67: a.thumb_ab, 68: a.thumb_tex}
    for i, cid in enumerate(ld.cols):
        if cid in want:
            row["values"][i] = want[cid]
    missing = [c for c in want if c not in ld.cols]
    if missing:
        sys.exit("base list %s lacks columns %s" % (a.base_ta, missing))

    new_list = ListData(version=ld.version, category=ld.category, unknown=ld.unknown,
                        cols=list(ld.cols), rows=[row])
    data = new_list.encode()
    print("LIST> category", ld.category, "cols", len(ld.cols), "row", row)

    env = UnityPy.load(a.template)
    sf = serialized_file(env)
    tas = [o for o in env.objects if o.type.name == "TextAsset"]
    keep = tas[0]
    for o in tas[1:]:
        del sf.objects[o.path_id]
    t = keep.read_typetree()
    ta_prefix = a.base_ta.split("[", 1)[0]
    digits = a.list_name.split("_", 1)[1]
    if digits.isdigit() and len(digits) == 6:
        digits = "%d_%s" % (int(digits[:3]), digits[3:])   # 845002 -> 845_002, like co_top[84_001]
    t["m_Name"] = "%s[%s]" % (ta_prefix, digits)
    t["m_Script"] = data.decode("utf8", "surrogateescape")
    keep.save_typetree(t)

    # rebuild the AssetBundle entry: one asset, named after the mod list file
    # every third-party HC list bundle on disk uses this name; vanilla uses list/characustom/<file>
    ab_name = "chara/etc.unity3d"
    ta_name = t["m_Name"]
    anchor_pid = None
    if a.repoint_to:
        for o in env.objects:
            if o.type.name == "Texture2D":
                nm = o.read_typetree().get("m_Name")
                if nm == a.repoint_to:
                    anchor_pid = o.path_id
                    break
        if anchor_pid is None:
            raise SystemExit("repoint-to texture %s not found in bundle" % a.repoint_to)
        print("BUNDLE> repoint anchor %s -> pathID %d" % (a.repoint_to, anchor_pid))

    for o in env.objects:
        if o.type.name == "AssetBundle":
            ab = o.read_typetree()
            proto = ab.get("m_Container", [[None, {}]])[0][1]
            info = copy.deepcopy(proto)
            info["asset"] = {"m_FileID": 0, "m_PathID": keep.path_id}
            ab["m_AssetBundleName"] = ab_name
            ab["m_Container"] = [[ta_name, info]]
            rebuild_preload(env, ab)
            o.save_typetree(ab)
            print("LIST> asset bundle %s -> %s" % (ab_name, ta_name))

    out = save(env, a.out)
    print("LIST> wrote", out, os.path.getsize(out), "bytes")


# --------------------------------------------------------------- thumb
def cmd_thumb(a):
    env = UnityPy.load(a.template)
    tex = spr = None
    for o in env.objects:
        if o.type.name == "Texture2D":
            tex = o
        elif o.type.name == "Sprite":
            spr = o
    if tex is None or spr is None:
        sys.exit("template needs one Texture2D and one Sprite")

    img = Image.open(a.png).convert("RGBA")
    size = a.size
    if img.size != (size, size):
        img = img.resize((size, size), Image.LANCZOS)
    img = img.transpose(Image.FLIP_TOP_BOTTOM)
    raw = img.tobytes()

    t = tex.read_typetree()
    t["m_Name"] = a.name
    t["m_Width"] = size
    t["m_Height"] = size
    t["m_TextureFormat"] = 4          # RGBA32
    t["m_CompleteImageSize"] = len(raw)
    t["m_MipCount"] = 1
    t["m_IsReadable"] = False
    t["image data"] = raw
    t["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
    tex.save_typetree(t)

    s = spr.read_typetree()
    s["m_Name"] = a.name
    s["m_Rect"] = {"x": 0.0, "y": 0.0, "width": float(size), "height": float(size)}
    spr.save_typetree(s)

    ab_name = a.ab_name or "chara/MOD/hanabi/%s.unity3d" % os.path.splitext(os.path.basename(a.out))[0]
    for o in env.objects:
        if o.type.name == "AssetBundle":
            ab = o.read_typetree()
            proto = ab.get("m_Container", [[None, {}]])[0][1]
            info = copy.deepcopy(proto)
            info["asset"] = {"m_FileID": 0, "m_PathID": tex.path_id}
            ab["m_AssetBundleName"] = ab_name
            ab["m_Container"] = [[a.name, info]]
            o.save_typetree(ab)
            print("THUMB> asset bundle %s -> %s" % (ab_name, a.name))

    # Drop the template's .resS: our texture is inline, and a leftover stream file keeps the
    # bundle's file set identical to the template's, which Unity rejects as a duplicate.
    bundle = list(env.files.values())[0]
    for n in [k for k in bundle.files if k.endswith(".resS")]:
        del bundle.files[n]
        print("THUMB> dropped stream file", n)

    out = save(env, a.out)
    # Unity refuses to load a bundle whose internal files are already loaded
    # ("can't be loaded because another AssetBundle with the same files is already loaded"),
    # and every bundle built from the same template inherits the template's CAB names.
    rename_cabs(out)
    print("THUMB> wrote", out, os.path.getsize(out), "bytes", size, "px")


# -------------------------------------------------------------- bundle
def mip_sizes(w, h):
    """Unity's mip chain for a w x h texture: halve each side down to 1 x 1."""
    sizes = [(w, h)]
    while w > 1 or h > 1:
        w, h = max(1, w // 2), max(1, h // 2)
        sizes.append((w, h))
    return sizes


def mip_chain(img, full=True):
    """(inline payload bytes, mip count) for an RGBA image.

    Levels run big to small, each the previous one halved (box filter), concatenated exactly
    the way Unity lays out `image data` for m_MipCount > 1.  `full=False` keeps the old
    single-level behaviour.
    """
    if not full:
        return img.tobytes(), 1
    sizes = mip_sizes(img.size[0], img.size[1])
    out = bytearray()
    cur = img
    for i, (w, h) in enumerate(sizes):
        if i:
            cur = cur.resize((w, h), Image.BOX)
        out += cur.tobytes()
    return bytes(out), len(sizes)


def process_textures(env, cab, specs, pngs=None, zeros=None, png_mips=True):
    """One pass over every Texture2D: solid-fill matching names, repack the rest into a slim .resS.

    IMPORTANT: UnityPy's read_typetree() always re-reads the original bytes, so a texture
    must be read once, modified, and written once. Two passes silently undo the first one.
    """
    from UnityPy.streams import EndianBinaryWriter
    sf = serialized_file(env)
    bf = list(env.files.values())[0]
    png_map = {}
    for spec in (pngs or []):
        name, _, path = spec.partition("=")
        png_map[name] = path
    zero_set = set(zeros or [])
    solids = {}
    for spec in (specs or []):
        name, _, rgb = spec.partition("=")
        rgb = rgb.lstrip("#")
        vals = tuple(int(rgb[i:i + 2], 16) for i in range(0, len(rgb), 2))
        while len(vals) < 4:
            vals += (255,)
        solids[name] = vals[:4]

    keys = [k for k in bf.files if k.endswith(".resS")]
    raw = bytes(bf.files[keys[0]].bytes) if keys else b""
    res_name = cab + ".resS"
    path = "archive:/%s/%s" % (cab, res_name)
    out = bytearray()
    n_solid = n_stream = n_png = 0
    for pid, obj in list(sf.objects.items()):
        if obj.type.name != "Texture2D":
            continue
        t = obj.read_typetree()
        name = t.get("m_Name")
        if name in png_map:
            from PIL import Image
            img = Image.open(png_map[name]).convert("RGBA")
            img = img.transpose(Image.FLIP_TOP_BOTTOM)   # Unity 纹理自下而上
            data, n_mip = mip_chain(img, full=png_mips)
            t["m_Width"], t["m_Height"] = img.size
            t["m_TextureFormat"] = 4
            t["m_CompleteImageSize"] = len(data)
            t["m_MipCount"] = n_mip
            t["m_IsReadable"] = False
            t["image data"] = data
            t["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
            obj.save_typetree(t)
            n_png += 1
            print("BUNDLE> png %s %dx%d mip=%d <- %s"
                  % (name, img.size[0], img.size[1], n_mip, png_map[name]))
            continue
        if name in solids:
            r, g, b, a = solids[name]
            w = h = 16  # a solid colour needs no resolution; keeps the bundle tiny
            data = bytes((r, g, b, a)) * (w * h)
            t["m_Width"] = w
            t["m_Height"] = h
            t["m_TextureFormat"] = 4
            t["m_CompleteImageSize"] = len(data)
            t["m_MipCount"] = 1
            t["m_IsReadable"] = False
            t["image data"] = data
            t["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
            obj.save_typetree(t)
            n_solid += 1
            print("BUNDLE> solid %s %dx%d rgb=(%d,%d,%d,%d)" % (name, w, h, r, g, b, a))
            continue
        sd = t.get("m_StreamData") or {}
        off, size = int(sd.get("offset", 0)), int(sd.get("size", 0))
        if not size:
            continue
        chunk = raw[off:off + size]
        if name in zero_set:
            chunk = bytes(len(chunk))   # keep it streaming (resS stays valid) but sample black
        if len(chunk) != size:
            sys.exit("resS slice out of range for %s" % name)
        while len(out) % 16:
            out.append(0)
        t["m_StreamData"] = {"offset": len(out), "size": size, "path": path}
        obj.save_typetree(t)
        out += chunk
        n_stream += 1

    if n_solid != len(solids) or n_png != len(png_map):
        print("BUNDLE> warning: replaced %d/%d solids, %d/%d pngs" % (n_solid, len(solids), n_png, len(png_map)))
    if keys:
        if out:
            w = EndianBinaryWriter(bytes(out))
            w.flags = bf.files[keys[0]].flags
            del bf.files[keys[0]]
            bf.files[res_name] = w
            print("BUNDLE> resS rebuilt: %d streamed textures, %d bytes" % (n_stream, len(out)))
        else:
            # every texture got inlined, so nothing samples the stream any more. The file
            # record still has to stay (dropping it makes the bundle's file table point at a
            # missing file -> "The file 'none' is corrupted!"), but its payload can go: keep
            # the record, empty the bytes, or the template's whole .resS (~150 MB) ships.
            w = EndianBinaryWriter(b"")
            w.flags = bf.files[keys[0]].flags
            del bf.files[keys[0]]
            bf.files[res_name] = w
            print("BUNDLE> resS emptied (0 streamed textures, was %d bytes)" % len(raw))
    return n_solid, n_stream


def cmd_bundle(a):
    env = UnityPy.load(a.in_bundle)
    sf = serialized_file(env)
    print("BUNDLE> objects in", len(sf.objects))

    if a.keep_prefab:
        root = None
        for o in env.objects:
            if o.type.name == "GameObject" and o.read_typetree().get("m_Name") == a.keep_prefab:
                root = o
                break
        if root is None:
            sys.exit("prefab root GameObject not found: %s" % a.keep_prefab)
        keep = dependency_closure(env, [root.path_id])
        ab_ids = [o.path_id for o in env.objects if o.type.name == "AssetBundle"]
        keep |= set(ab_ids)
        removed = [pid for pid in sf.objects if pid not in keep]
        for pid in removed:
            del sf.objects[pid]
        print("BUNDLE> kept", len(sf.objects), "removed", len(removed))

    renamed = None
    if a.rename_go:
        old, new = a.rename_go.split("=", 1)
        hit = 0
        for o in env.objects:
            if o.type.name == "GameObject":
                t = o.read_typetree()
                if t.get("m_Name") == old:
                    t["m_Name"] = new
                    o.save_typetree(t)
                    hit += 1
        print("BUNDLE> renamed GameObjects", hit)
        if not hit:
            sys.exit("no GameObject named %s" % old)
        renamed = (old, new)

    # 一轮 typetree 处理 AssetBundle（container/preload）与 Material（清掉指向本包外的 PPtr）。
    # 注意：read_typetree() 每次都从原始字节重读，所以同一个对象只能在这一个循环里读一次、写一次。
    kept = set(sf.objects.keys())

    def null_external(node):
        """把 m_FileID != 0（即指向本序列化文件之外）或指向已删对象的 PPtr 清零。"""
        hit = 0
        if isinstance(node, dict):
            if "m_PathID" in node and "m_FileID" in node:
                fid = node.get("m_FileID", 0)
                if fid != 0 or node.get("m_PathID", 0) not in kept:
                    if fid != 0 or node.get("m_PathID", 0):
                        node["m_FileID"] = 0
                        node["m_PathID"] = 0
                        hit += 1
                return hit
            for v in node.values():
                hit += null_external(v)
        elif isinstance(node, list):
            for v in node:
                hit += null_external(v)
        return hit

    anchor_pid = None
    if a.repoint_to:
        for o in env.objects:
            if o.type.name == "Texture2D" and o.read_typetree().get("m_Name") == a.repoint_to:
                anchor_pid = o.path_id
                break
        if anchor_pid is None:
            raise SystemExit("repoint-to texture %s not found in bundle" % a.repoint_to)
        print("BUNDLE> repoint anchor %s -> pathID %d" % (a.repoint_to, anchor_pid))

    for o in env.objects:
        if o.type.name == "AssetBundle":
            ab = o.read_typetree()
            if a.keep_prefab:
                ab["m_Container"] = [[p, i] for p, i in ab.get("m_Container", [])
                                     if i.get("asset", {}).get("m_PathID") in kept]
            if a.ab_name:
                ab["m_AssetBundleName"] = a.ab_name
            if renamed:
                old, new = renamed
                ab["m_Container"] = [[path.replace(old, new), info]
                                     for path, info in ab.get("m_Container", [])]
            if a.keep_prefab:
                rebuild_preload(env, ab, kept)
            o.save_typetree(ab)
            print("BUNDLE> AssetBundle", ab.get("m_AssetBundleName"), len(ab.get("m_Container", [])), "entries")
        elif o.type.name == "Material":
            mt = o.read_typetree()
            n = 0
            if anchor_pid is not None:
                for k, v in mt.get("m_SavedProperties", {}).get("m_TexEnvs", []):
                    pp = (v.get("m_Texture") or {})
                    bad = pp.get("m_FileID", 0) != 0 or (pp.get("m_PathID", 0) and pp.get("m_PathID") not in kept)
                    if bad:
                        pp["m_FileID"] = 0
                        pp["m_PathID"] = anchor_pid
                        v["m_Scale"] = {"x": 1.0, "y": 1.0}
                        v["m_Offset"] = {"x": 0.0, "y": 0.0}
                        n += 1
            if n:
                o.save_typetree(mt)
                print("BUNDLE> material %s: repointed %d external texenv PPtrs -> %s" % (mt.get("m_Name"), n, a.repoint_to))

    old_cab = None
    new_cab = None
    if a.new_cab:
        if a.old_cab_hex:
            old_cab = "CAB-" + a.old_cab_hex
        else:
            name = os.path.basename(getattr(serialized_file(env), "name", ""))
            old_cab = name if name.startswith("CAB-") else None
        if old_cab:
            hexlen = len(old_cab) - 4
            new_cab = "CAB-" + "".join(random.choice("0123456789abcdef") for _ in range(hexlen))

    if a.solid_tex or a.png_tex or a.rebuild_ress or a.zero_stream:
        if not new_cab:
            sys.exit("--solid-tex / --png-tex / --rebuild-ress / --zero-stream need --new-cab so the stream path stays unique")
        process_textures(env, new_cab, a.solid_tex, a.png_tex, a.zero_stream,
                         png_mips=a.png_mips)

    out = save(env, a.out)

    if old_cab and new_cab:
        data = open(out, "rb").read()
        n = data.count(old_cab.encode())
        data = data.replace(old_cab.encode(), new_cab.encode())
        open(out, "wb").write(data)
        print("BUNDLE> CAB %s -> %s (%d occurrences)" % (old_cab, new_cab, n))
    print("BUNDLE> wrote", out, os.path.getsize(out), "bytes")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list"); p.set_defaults(fn=cmd_list)
    p.add_argument("--template", required=True)
    p.add_argument("--base-list", required=True)
    p.add_argument("--base-ta", default="bo_hair_f[000_00]", help="TextAsset name inside --base-list, e.g. bo_hair_b[000_00]")
    p.add_argument("--copy-row", type=int, default=11)
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--main-ab", required=True)
    p.add_argument("--main-data", required=True)
    p.add_argument("--thumb-ab", required=True)
    p.add_argument("--thumb-tex", required=True)
    p.add_argument("--list-name", required=True, help="e.g. 000_845002 -> TextAsset bo_hair_f[000_845002]")
    p.add_argument("--out", required=True)

    p = sub.add_parser("thumb"); p.set_defaults(fn=cmd_thumb)
    p.add_argument("--template", required=True)
    p.add_argument("--png", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--size", type=int, default=128)
    p.add_argument("--ab-name", default=None)
    p.add_argument("--out", required=True)

    p = sub.add_parser("bundle"); p.set_defaults(fn=cmd_bundle)
    p.add_argument("--in-bundle", required=True)
    p.add_argument("--keep-prefab", default=None)
    p.add_argument("--rename-go", default=None, help="old=new")
    p.add_argument("--new-cab", action="store_true")
    p.add_argument("--rebuild-ress", action="store_true")
    p.add_argument("--ab-name", default=None, help="override AssetBundle.m_AssetBundleName")
    p.add_argument("--solid-tex", action="append", default=None,
                   help="NAME=RRGGBB[:AA], replace a texture with a solid colour; repeatable")
    p.add_argument("--png-tex", action="append", default=None,
                   help="NAME=path.png, replace a texture with an inline RGBA32 image; repeatable")
    p.add_argument("--png-mips", dest="png_mips", action=argparse.BooleanOptionalAction,
                   default=True,
                   help="--png-tex 的贴图是否写完整 mip 链（默认写，按尺寸 2048x1024→12 层；"
                        "--no-png-mips 退回单层旧行为）")
    p.add_argument("--zero-stream", action="append", default=None,
                   help="纹理名：保留流式（resS 不动布局）但把像素换成全 0，用来关掉按 UV 采样的图案贴图")
    p.add_argument("--repoint-to", default=None,
                   help="纹理名：把材质里指向包外（m_FileID != 0）的 texenv PPtr 全部重指到这张包内纹理")
    p.add_argument("--old-cab-hex", default=None)
    p.add_argument("--out", required=True)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
