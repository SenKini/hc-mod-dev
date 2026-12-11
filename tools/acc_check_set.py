# -*- coding: utf-8 -*-
"""扫一遍整套 mod 的包，检查"身份"是否唯一——这是 docs/parts/27-挂点-饰品与配饰.md 那条坑的自动判据。

三个判据：
  1. CAB 名（SerializedFile 名）全局唯一。Unity 用它判"是否同一个包"，重复就会
     `The AssetBundle 'x' can't be loaded because another AssetBundle with the same files
     is already loaded`，表现为选得中、模型不出现。
  2. AssetBundle.m_Name 全局唯一（同类包之间）。
  3. 内部名仍然是模板名（`chara/ao_*`）时给提示：这类包一旦和原版同时驻留就会撞。

用法:
  python tools/acc_check_set.py --dir D:/game_copy/HC/abdata --glob "chara/MOD/hanabi/acc/*.unity3d" ...
"""
import argparse
import collections
import glob
import os
import sys

import UnityPy


def probe(path):
    env = UnityPy.load(path)
    bf = list(env.files.values())[0]
    cabs = [k for k in bf.files if not k.endswith(".resS")]
    ab = {}
    for o in env.objects:
        if o.type.name == "AssetBundle":
            ab = o.read_typetree()
            break
    return env, cabs, ab.get("m_Name"), ab.get("m_AssetBundleName")


def layout_of(mt):
    """按 m_Channels 的声明推导 Unity 眼里的顶点流布局（这是 Unity 唯一的依据）。

    stride = Σ(dimension × 该 format 的字节数)，每段之后 16 字节对齐。
    声明与 m_DataSize 实际长度一旦不等，Unity 读到的就是错位的数据 —— 蒙皮件的表现
    是权重/索引全错、顶点乱飞（docs/parts/27-挂点-饰品与配饰.md）。
    """
    CH = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4}
    vd = mt["m_VertexData"]
    n = vd["m_VertexCount"]
    strides = {}
    for c in vd["m_Channels"]:
        if c["dimension"] == 0:
            continue
        if c["format"] not in CH:
            return None, None, None, "unknown vertex format %d" % c["format"]
        # dimension 是 4 bit 位域，UnityPy 会把打包法线读成 52(0x34)；Unity 自己只取低 4 位
        dim = c["dimension"] & 0xF
        strides[c["stream"]] = (strides.get(c["stream"], 0)
                                + dim * CH[c["format"]])
    off, base = 0, {}
    for s in sorted(strides):
        base[s] = off
        off = (off + strides[s] * n + 15) & ~15
    return strides, base, off, None


def verts_check(env):
    """返回 (是否通过, 说明列表)。检查布局一致 + 权重和 + 索引范围。"""
    msgs, ok = [], True
    meshes = {o.path_id: o for o in env.objects if o.type.name == "Mesh"}
    smrs = [o.read_typetree() for o in env.objects if o.type.name == "SkinnedMeshRenderer"]
    for pid, o in meshes.items():
        mt = o.read_typetree()
        vd = mt.get("m_VertexData") or {}
        n = vd.get("m_VertexCount") or 0
        raw = bytes(vd.get("m_DataSize") or b"")
        if n == 0 or not raw:
            continue
        strides, base, total, err = layout_of(mt)
        if err:
            ok = False
            msgs.append("mesh %r: %s" % (mt.get("m_Name"), err))
            continue
        if total != len(raw):
            ok = False
            msgs.append("mesh %r: 布局推导 %d B ≠ 实际 %d B（stride=%s）"
                        % (mt.get("m_Name"), total, len(raw), strides))
            continue
        # 蒙皮件：权重和必须为 1，索引必须落在 SMR.m_Bones 范围内
        live = [i for i, c in enumerate(vd["m_Channels"]) if c["dimension"] > 0]
        if 12 in live and 13 in live:
            s_ch = vd["m_Channels"][12]["stream"]
            i_off = vd["m_Channels"][13]["offset"]
            i_fmt = vd["m_Channels"][13]["format"]
            nb = max([len(s["m_Bones"]) for s in smrs
                      if (s.get("m_Mesh") or {}).get("m_PathID") == pid] or [0])
            import struct as _s
            wsum, imax = [], 0
            for i in range(n):
                w = _s.unpack_from("<4f", raw, base[s_ch] + i * strides[s_ch])
                wsum.append(sum(w))
                if i_fmt == 10:
                    imax = max(imax, *_s.unpack_from("<4I", raw,
                                                     base[s_ch] + i * strides[s_ch] + i_off))
                elif i_fmt == 8:
                    imax = max(imax, *_s.unpack_from("<4H", raw,
                                                     base[s_ch] + i * strides[s_ch] + i_off))
            wmin, wmax = min(wsum), max(wsum)
            if not (0.999 < wmin and wmax < 1.001):
                ok = False
                msgs.append("mesh %r: 权重和 %.3f~%.3f ≠ 1" % (mt.get("m_Name"), wmin, wmax))
            if nb and imax >= nb:
                ok = False
                msgs.append("mesh %r: 骨索引 max %d ≥ SMR 骨数 %d" % (mt.get("m_Name"), imax, nb))
            msgs.append("mesh %r: 布局 OK (%s)，权重和 %.3f~%.3f，骨索引 max %d/%d"
                        % (mt.get("m_Name"), strides, wmin, wmax, imax, nb))
        else:
            msgs.append("mesh %r: 布局 OK (%s，刚性件)" % (mt.get("m_Name"), strides))
    return ok, msgs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="D:/game_copy/HC/abdata")
    ap.add_argument("--glob", action="append", default=[], help="相对 --dir 的通配符，可重复")
    a = ap.parse_args()
    pats = a.glob or ["chara/MOD/hanabi/acc/*.unity3d", "chara/thumb/hanabi_*.unity3d",
                      "list/characustom/000_8450*.unity3d"]

    files = []
    for p in pats:
        files += sorted(glob.glob(os.path.join(a.dir, p)))
    if not files:
        sys.exit("no bundle matched")

    cab_map = collections.defaultdict(list)
    ab_map = collections.defaultdict(list)
    rows = []
    vrows = []
    bad = 0
    for f in files:
        try:
            env, cabs, abn, bun = probe(f)
        except Exception as e:
            rows.append((os.path.relpath(f, a.dir), "ERR " + str(e), ""))
            continue
        rows.append((os.path.relpath(f, a.dir), ",".join(cabs), abn or "", bun or ""))
        vok, vmsg = verts_check(env)
        vrows.extend([(os.path.basename(f), m, vok) for m in vmsg])
        if not vok:
            bad += 1
        for c in cabs:
            cab_map[c].append(f)
        if abn:
            ab_map[abn].append(f)

    print("%-42s %-40s %-46s %s" % ("file", "CAB", "AB m_Name", "bundleName"))
    for r in rows:
        print("%-42s %-40s %-46s %s" % (r + ("",) * (4 - len(r))))

    print("\n-- CAB 唯一性 --")
    for c, v in cab_map.items():
        if len(v) > 1:
            bad += 1
            print("  DUPLICATE %s -> %s" % (c, [os.path.basename(x) for x in v]))
    if not any(len(v) > 1 for v in cab_map.values()):
        print("  OK 全部唯一")

    print("\n-- AB m_Name 唯一性 --")
    for n, v in ab_map.items():
        if len(v) > 1:
            bad += 1
            print("  DUPLICATE %r -> %s" % (n, [os.path.basename(x) for x in v]))
    templ = [n for n in ab_map if "/MOD/" not in n and n.startswith("chara/ao_")]
    if templ:
        print("  NOTE 仍是模板名（与原版同时驻留会撞）: %s" % templ)
    if not any(len(v) > 1 for v in ab_map.values()) and not templ:
        print("  OK 全部唯一且无模板名残留")

    print("\n-- 顶点流布局 / 蒙皮权重 --")
    if vrows:
        for fn, m, ok in vrows:
            print("  %s %-24s %s" % ("OK  " if ok else "FAIL", fn, m))
    else:
        print("  (无 mesh，跳过)")

    print("\nRESULT %s" % ("FAIL" if bad else "PASS"))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
