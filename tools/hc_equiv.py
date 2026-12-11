# -*- coding: utf-8 -*-
"""HC 包等价门禁（T04）：一条命令给出 HARD / REVIEW / PASS，每行都带依据。

  python tools/hc_equiv.py check  --bundle <包|目录> [--vanilla <原版包|目录>] [--item <列表行>] [--json <out>]
  python tools/hc_equiv.py batch  --root dist/Sparkle_Cloth [--root dist/Sparkle_Hair] [--out work/gate]
  python tools/hc_equiv.py neg    [--root work/gate/neg] [--out work/gate]

判决分两类，互不折算：
  数据等价（离线可证）  包身份 / 容器与 preload / 资源与 PPtr / 网格流布局 / 权重与骨索引 /
                      三角形索引 / 蒙皮绑定 / 材质槽唯一性与贴图绑定 / 贴图可读性 / 缩略图 /
                      列表行锚（AB 存在、prefab 存在、贴图键、挂点）
  运行时真值对表        只读 work/probe/ 与 work/kernel/ 算 max|Δ|。真值缺失、不匹配、
                      schema 不同 -> unverifiable，落 REVIEW，永不落 PASS。

退出码固定：0 PASS / 1 HARD / 2 REVIEW / 3 用法或输入错误。

依据行只有三种前缀：
  data-equal:<字段>        离线等式/读数
  runtime:<字段> max|Δ|=   与运行时真值的差
  unverifiable:<原因>      拿不到、不在能力域、或按口径只能交给人
"""
import argparse
import glob
import re
import struct as _struct
import time
import hashlib
import json
import os
import struct
import sys
import traceback

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import geom_dump  # noqa: E402  （顶点流解码唯一口径，与 T03 内核同源）

DEFAULT_GAME = os.environ.get("HC_ROOT", r"D:\game_copy\HC")
PROBE_DIR = os.path.join(ROOT, "work", "probe")
KERNEL_DIR = os.path.join(ROOT, "work", "kernel")

HARD, REVIEW, PASS = "HARD", "REVIEW", "PASS"
RANK = {PASS: 0, REVIEW: 1, HARD: 2}
EXIT = {PASS: 0, HARD: 1, REVIEW: 2}

# ---------------------------------------------------------------- 阈值（C3 §2 有出处）
TOL_RUNTIME = 1e-4
W_SUM = (0.999, 1.001)
TEX_EDGE_MIN = 4
TEX_EDGE_MAX = 4096
TEX_MAX_SIDE = 2048
TEX_MAX_MEM = 16 * 1024 * 1024
TEX_MAX_BYTES = 32 * 1024 * 1024
BTN_MAX_DIM = 16
BTN_MIPS = (1, 2)

FMT = {1: ("Alpha8", 1, 1), 2: ("ARGB4444", 2, 1), 3: ("RGB24", 3, 1), 4: ("RGBA32", 4, 1),
       5: ("ARGB32", 4, 1), 7: ("RGB565", 2, 1), 9: ("R16", 2, 1), 10: ("DXT1", 8, 4),
       12: ("DXT5", 16, 4), 13: ("RGBA4444", 2, 1), 14: ("BGRA32", 4, 1),
       24: ("RHalf", 2, 1), 25: ("BC7", 16, 4), 29: ("BC6H", 16, 4)}
FMT_REJECT = {26: "CRUNCHED（需要 .crn 流 / Crunch 解压器）", 28: "ETC2_RGB9（移动端格式）",
              30: "RG16", 31: "RHalf", 47: "ASTC", 48: "ETC_RGB4_Crunch"}

CA_CONTAINER = "assets/illgames/assetbundle/"
# 容器后缀 → 允许的对象类型。.png 在原版既可是 Texture2D 也可是直接登记的 Sprite（缩略图包），
# .prefab 既可是 GameObject 也可是 MonoBehaviour（原版 co_top_00 实测），所以取集合而不是单一类型。
CA_TEX_EXT = {".png": ("Texture2D", "Sprite"),
              ".prefab": ("GameObject", "MonoBehaviour"),
              ".mat": ("Material",), ".mesh": ("Mesh",), ".asset": ("MonoBehaviour",)}

COLOR_FLOATS = ("_Matcaponoff", "_Main_color_switchtest", "_ShadowColorON")
COLOR_01 = "_Main_color_01"
MATCAP_TEX = ("_Mat_cap_01", "_Mat_cap_02", "_Mat_cap_03")
MAIN_TEX_SLOTS = ("_Create_main_texture", "_Main_texture")
# 遮罩类槽：与主图共用同一张贴图 = 错绑（docs/parts/27-挂点-饰品与配饰.md 发黑/满屏花纹的成因）
MASK_SLOT_PAT = ("_mask", "_matcap", "_normal", "_detail", "_lamp", "_anisotropy",
                 "_luminescence", "_speclar", "_line", "_emission", "_outerline",
                 "_hairstyle", "_haircolor")


def is_mask_slot(name):
    n = name.lower()
    return any(tok in n for tok in MASK_SLOT_PAT)


# ====================================================================== 判决
class Row(object):
    __slots__ = ("name", "level", "evidence")

    def __init__(self, name, level, evidence):
        self.name, self.level, self.evidence = name, level, evidence

    def line(self):
        return "[%-6s] %-44s %s" % (self.level, self.name, "  ".join(self.evidence))


class Report(object):
    def __init__(self, bundle):
        self.bundle = bundle
        self.rows = []

    def add(self, name, level, *evidence):
        self.rows.append(Row(name, level, [e for e in evidence if e]))

    def hard(self, name, why, *more):
        self.add(name, HARD, "data-equal:" + why, *more)

    def review(self, name, why, *more):
        self.add(name, REVIEW, "unverifiable:" + why, *more)

    def ok(self, name, why, *more):
        self.add(name, PASS, "data-equal:" + why, *more)

    def runtime(self, name, level, field, delta, n):
        self.add(name, level, "runtime:%s max|Δ|=%.3e n=%d" % (field, delta, n))

    def level(self):
        lv = PASS
        for r in self.rows:
            if RANK[r.level] > RANK[lv]:
                lv = r.level
        return lv

    def counts(self):
        c = {HARD: 0, REVIEW: 0, PASS: 0}
        for r in self.rows:
            c[r.level] += 1
        return c

    def unsupported(self):
        return [r.name for r in self.rows
                if r.level == PASS and not any(e.startswith(("data-equal:", "runtime:"))
                                               for e in r.evidence)]


def clamp(level, cap):
    return level if RANK[level] <= RANK[cap] else cap


# ====================================================================== 小工具
def ppid(ref):
    return int((ref or {}).get("m_PathID", 0) or 0)


def sha1_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def norm_rel(path):
    p = os.path.normpath(path).replace("\\", "/")
    for marker in ("/abdata/", "/dist/"):
        if marker in p:
            return p.split(marker, 1)[1]
    return p


def key_of(path):
    """跨平台/大小写比较用的路径键。"""
    return os.path.normcase(os.path.abspath(path))


def rel_to_root(path):
    p = os.path.abspath(path)
    return os.path.relpath(p, ROOT) if p.startswith(ROOT) else p


def fmt_size(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return ("%.0f" % n) + unit if unit == "B" else ("%.1f" % n) + unit
        n /= 1024.0
    return "%.1fGB" % n


def text_bytes(text):
    """TextAsset.m_Script：UnityPy 可能给 str（UTF-8 有损）或已切好的 bytes。"""
    if isinstance(text, str):
        return text.encode("utf-8", "surrogateescape")
    return bytes(text)


def is_list_path(path):
    return "/list/" in os.path.normpath(path).replace("\\", "/")


def is_mod_path(path):
    return "/MOD/" in os.path.normpath(path).replace("\\", "/")


def declared_layout(ch, n):
    """按 m_Channels 的**声明**推 Unity 眼里的顶点流布局。"""
    nstream = 1 + max(c["stream"] for c in ch)
    strides = [0] * nstream
    for c in ch:
        if (c["dimension"] & 0xF) > 0:
            strides[c["stream"]] += (c["dimension"] & 0xF) * geom_dump.FMT_SIZE[c["format"]]
    base, acc = [], 0
    for s in range(nstream):
        base.append(acc)
        acc = (acc + strides[s] * n + 15) & ~15
    return strides, base, acc


def mip_expected(w, h):
    n = 1
    while w > 1 or h > 1:
        w, h = max(1, w // 2), max(1, h // 2)
        n += 1
    return n


def tex_memory(w, h, mips, bpb, block):
    total, mw, mh = 0, w, h
    for _ in range(max(1, mips)):
        if block:
            total += ((mw + 3) // 4) * ((mh + 3) // 4) * bpb
        else:
            total += mw * mh * bpb
        mw, mh = max(1, mw // 2), max(1, mh // 2)
    return total


def index_array(t):
    ib = t.get("m_IndexBuffer")
    if not ib:
        return None
    raw = text_bytes(ib) if isinstance(ib, str) else bytes(ib)
    w = 2 if int(t.get("m_IndexFormat") or 0) == 0 else 4
    return np.frombuffer(raw[:len(raw) // w * w], dtype="<u2" if w == 2 else "<u4")


def mat_dicts(t):
    props = t.get("m_SavedProperties") or {}
    return (dict(props.get("m_TexEnvs") or []), dict(props.get("m_Floats") or []),
            {k: v for k, v in (props.get("m_Colors") or [])})


def srm(t, key):
    """m_SavedProperties.m_<key> 的 (first, second) 对。"""
    for k, v in t.get("m_SavedProperties", {}).get(key) or []:
        yield k, v


# ====================================================================== 读包
def scan_bundle(path):
    import UnityPy
    env = UnityPy.load(path)
    bfiles = list(env.files.values())
    if not bfiles:
        raise RuntimeError("不是 AssetBundle")
    bf = bfiles[0]
    names = list(bf.files.keys())
    objs = {o.path_id: o for o in env.objects}
    ab = None
    for o in env.objects:
        if o.type.name == "AssetBundle":
            ab = o.read_typetree()
            break
    return {"path": os.path.abspath(path), "env": env, "objs": objs, "bf": bf,
            "cabs": [k for k in names if not k.endswith(".resS")],
            "ress": [k for k in names if k.endswith(".resS")],
            "inner": {k: bf.files[k] for k in names},
            "ab": ab, "signature": getattr(bf, "signature", None),
            "version": getattr(bf, "version", None),
            "size": os.path.getsize(path), "sha1": sha1_file(path)}


def iter_pptrs(tree):
    """只吐真正的 PPtr：带 m_FileID + m_PathID 且键集恰好是这两项的 dict。"""
    stack = [tree]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            if "m_PathID" in v and "m_FileID" in v and len(v) == 2:
                yield v
            else:
                stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)


def go_names(b):
    out = {}
    for pid, o in b["objs"].items():
        if o.type.name == "GameObject":
            out.setdefault(o.read_typetree().get("m_Name"), []).append(pid)
    return out


def tex_names(b):
    out = {}
    for pid, o in b["objs"].items():
        if o.type.name == "Texture2D":
            out.setdefault(o.read_typetree().get("m_Name"), []).append(pid)
    return out


def sprite_names(b):
    out = {}
    for pid, o in b["objs"].items():
        if o.type.name == "Sprite":
            out.setdefault(o.read_typetree().get("m_Name"), []).append(pid)
    return out


def container_paths(b):
    out = {}
    for entry in (b.get("ab") or {}).get("m_Container") or []:
        p, info = entry[0], entry[1] or {}
        out[p] = ppid(info.get("asset"))
    return out


# ====================================================================== 检查项
def check_container(rep, b):
    ab = b["ab"]
    pre = (ab or {}).get("m_PreloadTable") or []
    cont = (ab or {}).get("m_Container") or []
    objs = b["objs"]
    if b["signature"] != "UnityFS":
        rep.hard("container.signature", "signature=%r（游戏只装 UnityFS）" % b["signature"])
    else:
        rep.ok("container.signature", "UnityFS v%s" % b["version"])
    if not ab:
        rep.hard("container.assetBundle", "包内没有 AssetBundle 对象")
        return {}
    if not cont:
        rep.hard("container.entries", "m_Container 为空")
        return {}
    bad = []
    for entry in cont:
        p, info = entry[0], entry[1] or {}
        pid = ppid(info.get("asset"))
        idx, size = int(info.get("preloadIndex") or 0), int(info.get("preloadSize") or 0)
        if pid and pid not in objs:
            bad.append("%s -> pathID %d 不存在" % (p, pid))
        if idx + size > len(pre):
            bad.append("%s preload 切片 %d+%d 越过表长 %d" % (p, idx, size, len(pre)))
        for q in pre[idx:idx + size]:
            if int(q.get("m_FileID") or 0) == 0 and int(q.get("m_PathID") or 0) not in objs:
                bad.append("%s 的 preload 切片含悬空 pathID" % p)
                break
        want = CA_TEX_EXT.get(os.path.splitext(p)[1].lower())
        if pid in objs and want and objs[pid].type.name not in want:
            bad.append("%s 声明 %s 实为 %s" % (p, "/".join(want), objs[pid].type.name))
    if bad:
        for msg in bad[:4]:
            rep.hard("container.entries", msg)
        if len(bad) > 4:
            rep.hard("container.entries", "另有 %d 条同类" % (len(bad) - 4))
    else:
        rep.ok("container.entries", "%d 条容器路径 asset 存在、preload 切片全在表内" % len(cont))
    paths = container_paths(b)
    outs = [p for p in paths if not p.startswith(CA_CONTAINER)]
    if not outs:
        rep.ok("container.prefix", "%d/%d 条以 %s 开头" % (len(paths), len(paths), CA_CONTAINER))
    else:
        rep.review("container.prefix", "%d/%d 条不在 %s 下（游戏是否遍历该路径未实证）"
                   % (len(outs), len(paths), CA_CONTAINER), "data-equal:例 %s" % outs[0][:100])
    sprites = [p for p, pid in paths.items()
               if pid in objs and objs[pid].type.name == "Sprite"]
    loose = [pid for pid, o in objs.items()
             if o.type.name == "Sprite" and pid not in set(paths.values())]
    if loose:
        rep.hard("container.sprite", "%d 个 Sprite 不在 m_Container（游戏按容器路径取缩略图）"
                 % len(loose))
    elif sprites:
        rep.ok("container.sprite", "%d 个 Sprite 全部登记在容器里" % len(sprites))
    return paths


def check_identity(rep, b, others):
    ab = b["ab"] or {}
    name, bn = ab.get("m_Name") or "", ab.get("m_AssetBundleName") or ""
    cab = (b["cabs"] or [None])[0]
    stem = os.path.basename(b["path"])
    if not cab:
        rep.hard("identity.cab", "容器里没有 SerializedFile")
    else:
        rep.ok("identity.cab", "CAB=%s" % cab)
    if not bn:
        rep.hard("identity.bundleName", "m_AssetBundleName 为空")
    else:
        rep.ok("identity.bundleName", "名字非空 %s" % bn)
    if not name:
        rep.hard("identity.abName", "AssetBundle.m_Name 为空")
    else:
        rep.ok("identity.abName", "m_Name=%s" % name)
    if name and bn and name != bn:
        # 服装 mod 常态：m_Name 保留模板件名（chara/co_bot_00.unity3d），文件名/AB 名才是自己的
        native = name.startswith(("chara/", "list/", "assets/")) and name.endswith(".unity3d")
        # 原版 180 个 chara 包实测：m_Name 与 m_AssetBundleName 100% 相同。
        # 服装 mod 沿用模板件名（chara/co_bot_00.unity3d）是常态 → REVIEW；
        # 列表包/饰品包沿用别的**件名**（不是本件的模板）就是撞名 → HARD。
        # 模组沿用模板名的合法形态：chara/co_xxx（服装件）、chara/mt_xxx（材质件）。
        # 饰品包不在此列：原版 ao_* 都是"一件一个包"，指向别的 ao_* 就是撞名。
        tmpl_name = re.match(r"^chara/(co|mt)_[a-z0-9_]+\.unity3d$", name)
        stem = os.path.splitext(os.path.basename(bn))[0]
        tmpl = os.path.splitext(os.path.basename(name))[0]
        if native and is_list_path(b["path"]):
            rep.hard("identity.abName",
                     "列表包 m_Name(%s) ≠ m_AssetBundleName(%s)：列表按 AB 名定位" % (name, bn))
        elif native and tmpl not in stem and not tmpl_name:
            rep.hard("identity.abName",
                     "m_Name(%s) 指向别的件，与 m_AssetBundleName(%s) 不一致" % (name, bn))
        elif native and tmpl_name:
            rep.review("identity.abName",
                       "m_Name(%s) 是模板件名、≠ m_AssetBundleName(%s)：模组沿用模板名，"
                       "游戏按哪一层名装载未实证" % (name, bn))
        elif native:
            rep.review("identity.abName",
                       "m_Name(%s) ≠ m_AssetBundleName(%s)：非模板件名，"
                       "游戏按哪一层名装载未实证" % (name, bn))
        else:
            rep.hard("identity.abName", "m_Name(%s) ≠ m_AssetBundleName(%s)" % (name, bn))
    if bn and not bn.endswith(".unity3d"):
        rep.review("identity.bundleName", "m_AssetBundleName 不以 .unity3d 结尾：%s" % bn)

    if others is None:
        rep.review("identity.scope", "未给 --scan 范围，同套包之间的 CAB/AB 名唯一性无法判定")
        return {"cab": cab, "abName": name, "bundleName": bn, "stem": stem}
    cands = [o for o in others if o["path"] != b["path"]]
    cab_c = [o for o in cands if cab and cab in (o["cabs"] or [])]
    ab_c = [o for o in cands if name and (o.get("ab") or {}).get("m_Name") == name]
    bn_c = [o for o in cands if bn and (o.get("ab") or {}).get("m_AssetBundleName") == bn]
    both = [o for o in cab_c if o in ab_c]
    if both:
        rep.hard("identity.cab", "CAB+AB 名都与 %s 相同（%s）：游戏会判为同一个包拒载"
                 % (os.path.basename(both[0]["path"]), cab))
    elif cab_c:
        rep.hard("identity.cab", "CAB 名与 %s 相同（%s）" % (os.path.basename(cab_c[0]["path"]), cab))
    else:
        rep.ok("identity.cab", "与扫描到的 %d 个包无 CAB 重复" % len(cands))
    if bn_c:
        rep.hard("identity.bundleName", "m_AssetBundleName 与 %s 相同"
                 % os.path.basename(bn_c[0]["path"]))
    else:
        rep.ok("identity.bundleName", "与扫描到的 %d 个包无 AB 名重复" % len(cands))
    if ab_c and not both:
        rep.review("identity.abName", "m_Name 与 %s 相同（m_AssetBundleName 不同）"
                   % os.path.basename(ab_c[0]["path"]))
    return {"cab": cab, "abName": name, "bundleName": bn, "stem": stem}


def check_assets(rep, b):
    cnt = {}
    for o in b["objs"].values():
        cnt[o.type.name] = cnt.get(o.type.name, 0) + 1
    rep.ok("asset.counts", " ".join("%s=%d" % kv for kv in sorted(cnt.items())) or "空包")
    miss, ext = 0, 0
    unreadable = []
    for pid, o in b["objs"].items():
        try:
            t = o.read_typetree()
        except Exception as ex:                  # noqa: BLE001
            unreadable.append("%s %d: %s" % (o.type.name, pid, ex))
            continue
        if o.type.name == "AssetBundle":
            continue                              # m_PreloadTable/m_Container 不是 PPtr 字段
        for v in iter_pptrs(t):
            if int(v.get("m_FileID") or 0) != 0:
                ext += 1
            elif int(v.get("m_PathID") or 0) and int(v["m_PathID"]) not in b["objs"]:
                miss += 1
    if unreadable:
        for m in unreadable[:3]:
            rep.hard("asset.readable", m)
    else:
        rep.ok("asset.readable", "%d 个对象全部可解析" % len(b["objs"]))
    if miss:
        rep.hard("asset.pptr", "包内 PPtr 指向不存在的对象 %d 处" % miss)
    else:
        rep.ok("asset.pptr", "包内 PPtr 全部命中（跨包引用 %d 处）" % ext)
    tn = tex_names(b)
    dup = {n: v for n, v in tn.items() if len(v) > 1}
    if dup:
        rep.hard("asset.textureUnique", "同名贴图对象 %d 组：%s"
                 % (len(dup), ", ".join(sorted(dup)[:3])))
    elif tn:
        rep.ok("asset.textureUnique", "%d 张贴图名互不相同" % len(tn))
    return tn


def check_meshes(rep, b):
    objs = b["objs"]
    meshes, smr_of = {}, {}
    for pid, o in objs.items():
        if o.type.name == "Mesh":
            meshes[pid] = o.read_typetree()
        elif o.type.name == "SkinnedMeshRenderer":
            t = o.read_typetree()
            smr_of.setdefault(ppid(t.get("m_Mesh")), []).append(t)
    for mid in sorted(meshes):
        t = meshes[mid]
        name = t.get("m_Name")
        vd = t.get("m_VertexData") or {}
        ch = vd.get("m_Channels") or []
        n = int(vd.get("m_VertexCount") or 0)
        data = bytes(vd.get("m_DataSize") or b"")
        sd = t.get("m_StreamData") or {}
        if n <= 0:
            rep.hard("mesh.%s.vertexCount" % name, "顶点数 %d" % n)
            continue
        bad = sorted({c["format"] for c in ch if c.get("format") not in geom_dump.FMT_SIZE})
        if bad:
            rep.hard("mesh.%s.channels" % name, "未知顶点格式 %s" % bad)
            continue
        strides, base, total = declared_layout(ch, n)
        if sd.get("path"):
            rep.review("mesh.%s.layout" % name,
                       "顶点数据在外置流（size=%s）：声明总长 %d 无法与包内数据比对"
                       % (sd.get("size"), total))
        elif total != len(data):
            rep.hard("mesh.%s.layout" % name,
                     "Σ(dim×fmt) 推 %d B ≠ m_DataSize %d B（strides=%s）"
                     % (total, len(data), strides))
        else:
            rep.ok("mesh.%s.layout" % name, "%d 顶点：声明布局 %d B = 数据 %d B"
                   % (n, total, len(data)))
        over = [i for i, c in enumerate(ch)
                if (c["dimension"] & 0xF) > 0
                and c["offset"] + (c["dimension"] & 0xF) * geom_dump.FMT_SIZE[c["format"]]
                > strides[c["stream"]]]
        if over:
            rep.hard("mesh.%s.channels" % name, "通道 %s 越过本流 stride %s" % (over, strides))
        elif not sd.get("path"):
            rep.ok("mesh.%s.channels" % name, "活跃通道全部落在本流 stride 内")
        idx = index_array(t)
        if idx is not None and idx.size:
            if int(idx.max()) >= n:
                rep.hard("mesh.%s.index" % name, "索引 max %d ≥ 顶点数 %d" % (int(idx.max()), n))
            else:
                rep.ok("mesh.%s.index" % name, "%d 个索引 max %d < %d"
                       % (idx.size, int(idx.max()), n))
        smrs = smr_of.get(mid) or []
        if not smrs:
            continue
        n_bones = max(len((x.get("m_Bones") or [])) for x in smrs)
        live = [i for i, c in enumerate(ch) if (c["dimension"] & 0xF) > 0]
        if 12 not in live or 13 not in live:
            rep.review("mesh.%s.weights" % name, "网格没有权重通道（SMR 骨数 %d）" % n_bones)
            continue
        if sd.get("path"):
            rep.review("mesh.%s.weights" % name, "权重在外置流，未解码")
            continue
        fixed = geom_dump.norm_channels([dict(c) for c in ch], len(data), n)
        offs, st, _tot = geom_dump.layout(fixed, n)
        try:
            W = geom_dump.chan_val(fixed, 12, offs, st, data, n)
            I = geom_dump.chan_val(fixed, 13, offs, st, data, n)
        except _struct.error:
            W = I = None
        if W is None or I is None:
            rep.review("mesh.%s.weights" % name, "通道 12/13 无法解码（布局已判异，权重不可观测）")
            continue
        rs = W.sum(axis=1)
        badw = float(((rs < W_SUM[0]) | (rs > W_SUM[1])).mean())
        # 全零权重的退化网格（顶点退化成一个点、位置在模板里的占位坐标）是编辑器残留，
        # 不参与蒙皮也不出图；只有"有体积却无权"才算坏（docs/common/07-排障方法.md R8 形态学分诊）。
        span = 0.0
        fixed0 = geom_dump.norm_channels([dict(c) for c in ch], len(data), n)
        offs0, st0, _t0 = geom_dump.layout(fixed0, n)
        P = geom_dump.chan_val(fixed0, 0, offs0, st0, data, n)
        if P is not None and len(P):
            span = float((P.max(axis=0) - P.min(axis=0)).max())
        degenerate = span <= 1e-4
        if badw > 0 and degenerate:
            rep.review("mesh.%s.weights" % name,
                       "权重和不合的顶点 %.2f%%（%.3f~%.3f），但网格退化成一个点（span=%.4f），"
                       "是占位残留：不参与蒙皮，离线判不出要不要清掉"
                       % (badw * 100, rs.min(), rs.max(), span))
        elif badw > 0:
            rep.hard("mesh.%s.weights" % name,
                     "权重和出 [%.3f,%.3f] 的顶点 %.4f%%（%.3f~%.3f）"
                     % (W_SUM[0], W_SUM[1], badw * 100, rs.min(), rs.max()))
        else:
            rep.ok("mesh.%s.weights" % name, "权重和 ∈ [%.3f,%.3f] 占 100%%（%.3f~%.3f）"
                   % (W_SUM[0], W_SUM[1], rs.min(), rs.max()))
        dead = int((W.max(axis=1) <= 1e-6).sum())
        if dead and not degenerate:
            rep.hard("mesh.%s.weights" % name, "%d 个顶点权重全 0" % dead)
        imax = int(I.max())
        if n_bones and imax >= n_bones:
            rep.hard("mesh.%s.boneIndex" % name, "骨索引 max %d ≥ SMR 骨数 %d" % (imax, n_bones))
        else:
            rep.ok("mesh.%s.boneIndex" % name, "骨索引 max %d < %d" % (imax, n_bones))
    return meshes


def check_skinning(rep, b, meshes):
    objs = b["objs"]
    n = 0
    for o in objs.values():
        if o.type.name != "SkinnedMeshRenderer":
            continue
        t = o.read_typetree()
        if t.get("m_Enabled") is False:
            continue
        mid = ppid(t.get("m_Mesh"))
        mt = meshes.get(mid)
        if mt is None:
            rep.hard("skin.mesh", "SMR 指向的 mesh pathID %d 不在包里" % mid)
            continue
        name = mt.get("m_Name")
        bones = t.get("m_Bones") or []
        bp = mt.get("m_BindPose") or []
        if not bones:
            rep.review("skin.%s.bones" % name, "SMR 没有任何骨（静态蒙皮，离线无法判形变）")
            continue
        n += 1
        if len(bp) != len(bones):
            rep.hard("skin.%s.bindpose" % name, "bindpose %d ≠ 骨 %d" % (len(bp), len(bones)))
        else:
            rep.ok("skin.%s.bindpose" % name, "bindpose %d = 骨 %d" % (len(bp), len(bones)))
        missing = [ppid(x) for x in bones if ppid(x) not in objs]
        if missing:
            rep.hard("skin.%s.bones" % name, "%d 根骨 Transform 不在包里" % len(missing))
        else:
            rep.ok("skin.%s.bones" % name, "%d 根骨 Transform 全在包里" % len(bones))
        bnh = mt.get("m_BoneNameHashes") or []
        if bnh and len(bnh) != len(bones):
            rep.hard("skin.%s.hashes" % name, "m_BoneNameHashes %d ≠ 骨 %d"
                     % (len(bnh), len(bones)))
        elif bnh:
            rep.ok("skin.%s.hashes" % name, "m_BoneNameHashes %d = 骨 %d" % (len(bnh), len(bones)))
    if not n:
        rep.review("skin", "包内没有可用的蒙皮渲染器")


def check_materials(rep, b, listrow):
    objs = b["objs"]
    for o in objs.values():
        if o.type.name != "Material":
            continue
        t = o.read_typetree()
        mname = t.get("m_Name")
        te = dict(t.get("m_SavedProperties", {}).get("m_TexEnvs") or [])
        fl = dict(t.get("m_SavedProperties", {}).get("m_Floats") or [])
        col = {k: v for k, v in (t.get("m_SavedProperties", {}).get("m_Colors") or [])}
        multi = [k for k, v in te.items() if isinstance(v, list)]
        if multi:
            rep.hard("mat.%s.slots" % mname, "槽 %s 挂了多张贴图" % multi)
        broken, ext = [], []
        for k, v in te.items():
            tp = ppid((v or {}).get("m_Texture"))
            if not tp:
                continue
            tgt = objs.get(tp)
            if tgt is None:
                # 包外共享件（_Lamp 挂 jm_lamp_05 这类）：原版 chara 材质 702 个槽里 91 个如此
                ext.append(k)
            elif tgt.type.name != "Texture2D":
                broken.append("%s->%s" % (k, tgt.type.name))
        if broken:
            rep.hard("mat.%s.bind" % mname, "贴图 PPtr 断链：" + "; ".join(broken[:3]))
            continue
        if ext:
            rep.review("mat.%s.bind" % mname,
                       "%d 个槽指向包外共享贴图（%s）：原版 chara 材质同样如此，"
                       "外部件是否随游戏一起装未实证"
                       % (len(ext), "/".join(ext[:4])))
        used = {ppid((v or {}).get("m_Texture")) for v in te.values()
                if ppid((v or {}).get("m_Texture"))}
        if not ext:
            rep.ok("mat.%s.bind" % mname, "%d 个有贴图的槽全指到包内 Texture2D（%d 张不同贴图）"
                   % (len([1 for v in te.values() if ppid((v or {}).get('m_Texture'))]), len(used)))
        shared = {}
        for k, v in te.items():
            tp = ppid((v or {}).get("m_Texture"))
            if tp:
                shared.setdefault(tp, []).append(k)
        # 同图两槽：遮罩类槽（色相/卡通/法线细节/matcap/自发光/各向异性）**必须**和大图分开
        # （docs/parts/27-挂点-饰品与配饰.md：这类小图当主图用就是发黑/满屏花纹）。允许共用的大图槽对只有列表里列出的。
        main_slot = next((k for k in MAIN_TEX_SLOTS if ppid((te.get(k) or {}).get("m_Texture"))),
                         None)
        for tp, ks in shared.items():
            if len(ks) < 2:
                continue
            # 单槽主图（主图槽与遮罩槽同指一图）= 错绑：主图必须是自己的大图
            main_ks = [k for k in ks if k in MAIN_TEX_SLOTS]
            if main_ks:
                rep.hard("mat.%s.slotConflict" % mname,
                         "主图槽 %s 与 %s 共用同一张贴图（主图必须是自己的大图）"
                         % (main_ks[0], "/".join(k for k in ks if k not in MAIN_TEX_SLOTS)))
            elif all(is_mask_slot(k) for k in ks):
                # 遮罩之间共用（_Main_color_mask + _Matcap_mask 同图）是原版常态，不硬判
                rep.review("mat.%s.sharedMask" % mname,
                           "遮罩槽 %s 共用同一张贴图（原版常见，无正文无法判是否错绑）"
                           % "/".join(ks))
            elif main_slot in ks:
                rep.hard("mat.%s.main" % mname, "主图槽 %s 和其他大图槽 %s 指同一张图"
                         % (main_slot, "/".join(ks)))
            else:
                rep.review("mat.%s.shared" % mname,
                           "槽 %s 共用同一张贴图（都是非遮罩槽，错绑嫌疑，也可能共用贴图）"
                           % "/".join(ks))
        mains = [k for k in MAIN_TEX_SLOTS if ppid((te.get(k) or {}).get("m_Texture"))]
        if len(mains) > 1:
            rep.hard("mat.%s.main" % mname, "同一材质有多个主图槽 %s" % mains)
        # 颜色槽
        on = [k for k in COLOR_FLOATS if abs(float(fl.get(k) or 0.0)) > 1e-6]
        c01 = col.get(COLOR_01) or {}
        tinted = any(abs(float(c01.get(c) or 0.0) - 1.0) > 0.01 for c in ("r", "g", "b"))
        matcap = [k for k in MATCAP_TEX if ppid((te.get(k) or {}).get("m_Texture"))]
        use = None
        if listrow:
            use = listrow.get("useColor01")
        if use in ("0", 0) and on:
            rep.review("mat.%s.color" % mname,
                       "列表行 useColor01=0 但材质开了 %s（离线无法判是否有意）" % ", ".join(on))
        elif use in ("0", 0) and tinted:
            rep.review("mat.%s.color" % mname,
                       "列表行 useColor01=0 但 %s 非白（当前无可见效果）" % COLOR_01)
        elif use not in (None,) and use not in ("0", 0) and tinted:
            rep.ok("mat.%s.color" % mname, "列表行 useColor01=%s 且 %s 显式着色"
                   % (use, COLOR_01))
        elif use not in (None,) and use not in ("0", 0) and not tinted:
            rep.review("mat.%s.color" % mname, "列表行 useColor01=%s 但 %s 是白"
                       % (use, COLOR_01))
        elif on or (tinted and matcap):
            rep.review("mat.%s.color" % mname,
                       "颜色槽被打开（%s），列表行 useColor* 未给出：模板继承还是作者意图不可判"
                       % ", ".join(on or [COLOR_01]))
        else:
            rep.ok("mat.%s.color" % mname, "颜色槽全关且 %s=白" % COLOR_01)


def check_textures(rep, b):
    out = []
    for o in b["objs"].values():
        if o.type.name != "Texture2D":
            continue
        t = o.read_typetree()
        name = t.get("m_Name")
        w, h = int(t.get("m_Width") or 0), int(t.get("m_Height") or 0)
        f = int(t.get("m_TextureFormat") or 0)
        mips = int(t.get("m_MipCount") or 0)
        sd = t.get("m_StreamData") or {}
        stream = bool(sd.get("path"))
        st_size = int(sd.get("size") or 0)
        img_size = int(t.get("m_CompleteImageSize") or 0)
        out.append({"name": name, "w": w, "h": h, "fmt": f, "mips": mips,
                    "stream": stream, "size": st_size, "bytes": img_size})
        # 内联贴图的自证等式：载荷字节长度 = m_CompleteImageSize（原版 1590 张 + 交付 32 张全成立）。
        # 不用 "尺寸×格式×层数" 去推：原版有 1631 张走平台压缩/行对齐，那条等式在正样本上就破。
        if not stream:
            payload = bytes(t.get("image data") or b"")
            if img_size and len(payload) != img_size:
                rep.hard("tex.%s.dataSize" % name, "载荷 %d B ≠ m_CompleteImageSize %d B"
                         % (len(payload), img_size))
            elif img_size:
                rep.ok("tex.%s.dataSize" % name, "载荷 = m_CompleteImageSize = %d B" % img_size)
        # 原版 1165 张贴图实测：边长全是 2 的幂，最小 4、最大 2048
        for dim, val in (("w", w), ("h", h)):
            if val > 0 and val & (val - 1):
                rep.hard("tex.%s.size" % name, "%s=%d 不是 2 的幂（原版 1165 张全部是）"
                         % (dim, val))
        if w <= 0 or h <= 0:
            rep.hard("tex.%s.size" % name, "尺寸 %dx%d" % (w, h))
            continue
        if w < TEX_EDGE_MIN or h < TEX_EDGE_MIN:
            rep.hard("tex.%s.size" % name, "%dx%d 小于下限 %d" % (w, h, TEX_EDGE_MIN))
        elif max(w, h) > TEX_EDGE_MAX:
            rep.hard("tex.%s.size" % name, "%dx%d 超过上限 %d" % (w, h, TEX_EDGE_MAX))
        elif max(w, h) > TEX_MAX_SIDE:
            rep.review("tex.%s.size" % name, "%dx%d 最大边超采样约定 %d（原版实测最大 2048）"
                       % (w, h, TEX_MAX_SIDE))
        if f in FMT_REJECT:
            rep.hard("tex.%s.format" % name, "%s（format=%d）" % (FMT_REJECT[f], f))
            continue
        if f not in FMT:
            rep.review("tex.%s.format" % name, "format=%d 不在已知表内" % f)
            continue
        fname, bpb, block = FMT[f]
        mem = tex_memory(w, h, max(1, mips), bpb, block)
        if mem > TEX_MAX_MEM:
            rep.hard("tex.%s.memory" % name, "显存 %.1f MB > %d MB"
                     % (mem / 1048576.0, TEX_MAX_MEM // 1048576))
        elif mem > TEX_MAX_BYTES:
            rep.review("tex.%s.memory" % name, "%.1f MB 超 %d MB 预算"
                       % (mem / 1048576.0, TEX_MAX_BYTES // 1048576))
        else:
            rep.ok("tex.%s.memory" % name, "%s %dx%d mip=%d 共 %s"
                   % (fname, w, h, mips, fmt_size(mem)))
        if stream:
            if st_size <= 0:
                rep.hard("tex.%s.stream" % name, "声明外置流但 size=0")
            elif st_size != img_size:
                rep.review("tex.%s.stream" % name, "m_StreamData.size=%d ≠ m_CompleteImageSize=%d"
                           % (st_size, img_size))
            else:
                rep.ok("tex.%s.stream" % name, "外置流 %s = m_CompleteImageSize"
                       % fmt_size(st_size))
        elif img_size > (64 << 20):
            rep.review("tex.%s.stream" % name, "内联 %.1f MB（原版此尺寸走外置流）"
                       % (img_size / 1048576.0))
        else:
            rep.ok("tex.%s.stream" % name, "内联 %s" % fmt_size(img_size))
    if not out:
        return out
    by_dim = {}
    for x in out:
        by_dim.setdefault((x["w"], x["h"]), []).append(x)
    for (w, h), items in sorted(by_dim.items()):
        if max(w, h) <= BTN_MAX_DIM:
            good = [x for x in items if x["fmt"] == 4 and x["mips"] in BTN_MIPS]
            if good:
                rep.ok("tex.button", "%d 张 %dx%d RGBA32 mip=%s" % (len(good), w, h, BTN_MIPS))
        else:
            # 少 mip：先看同尺寸原版件实测多少层（缩略图这类原版本来就只 1 层），没有实测才退回理论；
            # 比原版实测还少一半以上 = 链被截断。
            ref = vanilla_mips(w, h)
            exp = ref if ref else mip_expected(w, h)
            short = [x for x in items if exp > 2 and x["mips"] < max(2, exp // 2)]
            if short:
                worst = min(x["mips"] for x in short)
                rep.review("tex.mips",
                           "%d 张 %dx%d 的 mip 链只有 %d 层（%s %d 层）："
                           "缩小采样会不会闪，离线判不出"
                           % (len(short), w, h, worst,
                              "原版同尺寸实测" if ref else "原版同尺寸理论", exp))
            elif items:
                rep.ok("tex.mips", "%dx%d 共 %d 张，mip 层数 ≥ %d"
                       % (w, h, len(items), max(2, exp // 2)))
    return out


_MIP_CACHE = {}


def vanilla_mips(w, h):
    """原版 abdata/chara 同尺寸贴图的实测最小层数（第一次调用时扫一遍，之后走缓存）。"""
    if not _MIP_CACHE:
        best = {}
        for p in sorted(glob.glob(os.path.join(DEFAULT_GAME, "abdata", "chara", "*.unity3d"))):
            try:
                b = scan_bundle(p)
            except Exception:                      # noqa: BLE001
                continue
            for o in b["objs"].values():
                if o.type.name != "Texture2D":
                    continue
                try:
                    t = o.read_typetree()
                except Exception:                  # noqa: BLE001
                    continue
                k = (int(t.get("m_Width") or 0), int(t.get("m_Height") or 0))
                m = int(t.get("m_MipCount") or 1)
                best[k] = min(best.get(k, m), m)
        _MIP_CACHE.update(best)
    return _MIP_CACHE.get((w, h))


def check_prefab(rep, b, prefab_name):
    """prefab 必须存在，且带 Transform；有渲染组件的要指到包内网格/材质。"""
    if not prefab_name:
        return None
    gos = go_names(b)
    if prefab_name not in gos:
        return False
    for pid in gos[prefab_name]:
        t = b["objs"][pid].read_typetree()
        comps = []
        for ref in t.get("m_Component") or []:
            c = ref.get("component") if isinstance(ref, dict) else ref
            cp = ppid(c)
            if cp in b["objs"]:
                comps.append((cp, b["objs"][cp].type.name))
        types = [x[1] for x in comps]
        if "Transform" not in types:
            continue
        rep.ok("prefab.root", "%s 有 %d 个组件（%s）"
               % (prefab_name, len(comps), ", ".join(types[:5])))
        renderers = [(cp, typ) for cp, typ in comps if typ in ("SkinnedMeshRenderer", "MeshRenderer")]
        if renderers:
            rep.ok("prefab.renderer", "%s 挂了 %s" % (prefab_name,
                                                      ", ".join(t for _c, t in renderers)))
            for cp, typ in renderers:
                rt = b["objs"][cp].read_typetree()
                mats = [ppid(r) for r in rt.get("m_Materials") or []]
                miss = [m for m in mats if b["objs"].get(m) is None
                        or b["objs"][m].type.name != "Material"]
                if miss:
                    rep.hard("prefab.material", "%s 的材质 PPtr 断链 %d 个" % (prefab_name, len(miss)))
                elif rt.get("m_Enabled") is not False:
                    rep.ok("prefab.material", "%s 的 %d 个材质都在包内" % (prefab_name, len(mats)))
        return True
    return False


def check_thumb(rep, b):
    """缩略图包：每个 Sprite 的贴图必须在本包，且必须登记在容器里。"""
    registered = set(container_paths(b).values())
    for name, pids in sorted(sprite_names(b).items()):
        broken = []
        for pid in pids:
            t = b["objs"][pid].read_typetree()
            tp = ppid((t.get("m_RD") or {}).get("texture"))
            tgt = b["objs"].get(tp)
            if tgt is None or tgt.type.name != "Texture2D":
                broken.append("%s 的贴图 PPtr 断链" % name)
            elif pid not in registered:
                broken.append("%s 不是容器里的资源（游戏按容器路径取缩略图）" % name)
        for msg in broken:
            rep.hard("thumb.sprite", msg)
        if not broken:
            rep.ok("thumb.sprite", "%s 的贴图在本包且登记在容器里" % name)


def check_runtime(rep, b, item):
    probes, kernels = load_probe_index(), load_kernel_index()
    want = item or os.path.splitext(os.path.basename(b["path"]))[0]
    if not probes:
        rep.review("runtime.probe", "work/probe/ 无合格真值（T02 尚未产出）")
        return
    if want not in probes:
        rep.review("runtime.probe", "样件 %s 没有运行时真值（现有 %d 件）" % (want, len(probes)))
        return
    if want not in kernels:
        rep.review("runtime.kernel", "样件 %s 有真值但无内核快照" % want)
        return
    truth = json.load(open(probes[want], encoding="utf-8"))
    kern = json.load(open(kernels[want], encoding="utf-8"))
    tn = {n.get("path"): n for n in truth.get("nodes") or []}
    kn = {n.get("path"): n for n in kern.get("nodes") or []}
    common = sorted(set(tn) & set(kn))
    if not common:
        rep.review("runtime.nodes", "真值与内核快照无同名节点路径")
        return
    worst, n = 0.0, 0
    for p in common:
        a, c = tn[p].get("localToWorld") or [], kn[p].get("localToWorld") or []
        if len(a) != 16 or len(c) != 16:
            continue
        worst = max(worst, max(abs(x - y) for x, y in zip(a, c)))
        n += 1
    if n == 0:
        rep.review("runtime.localToWorld", "同名节点都没有 localToWorld")
        return
    rep.runtime("runtime.localToWorld", PASS if worst <= TOL_RUNTIME else HARD,
                "nodes.localToWorld", worst, n)


def load_probe_index():
    out = {}
    for p in glob.glob(os.path.join(PROBE_DIR, "**", "*.json"), recursive=True):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:                           # noqa: BLE001
            continue
        samp = (d.get("source") or {}).get("sample")
        if samp and d.get("nodes"):
            out[samp] = p
    return out


def load_kernel_index():
    out = {}
    for p in glob.glob(os.path.join(KERNEL_DIR, "*.json")):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:                           # noqa: BLE001
            continue
        samp = (d.get("source") or {}).get("sample")
        if samp:
            out[samp] = p
    return out


# ====================================================================== 列表
def read_list_rows(path):
    from tools.hcr import lists
    import UnityPy
    env = UnityPy.load(path)
    tags = [o for o in env.objects if o.type.name == "TextAsset"]
    if not tags:
        return []
    raw = text_bytes(tags[0].read().m_Script)
    cat, cols, rows, _ver = lists.decode(raw)
    out = []
    for r in rows:
        d = {lists.KEYTYPE_NAME[cols[j]]: r["vals"][j] for j in range(len(cols))}
        d["__category__"] = lists.CATEGORY_NAME.get(cat, str(cat))
        d["__file__"] = path
        out.append(d)
    return out


def find_list_bundles(scans):
    out = {}
    for s in scans:
        if not is_list_path(s["path"]):
            continue
        stem = os.path.splitext(os.path.basename(s["path"]))[0]
        out.setdefault(stem, []).append(s)
    return out


def list_row_by_path(scans, bundle_path, item):
    """按「列表包文件名 + 行 ID」取行：交付件与负样本都用同一套命名。"""
    stem = os.path.splitext(os.path.basename(bundle_path))[0]
    for s in scans:
        if not is_list_path(s["path"]):
            continue
        if os.path.splitext(os.path.basename(s["path"]))[0] != stem:
            continue
        for r in read_list_rows(s["path"]):
            if str(r.get("ID")) == str(item):
                return r
    return None


def list_row_by_mainab(scans, mab, exclude_dir=None):
    """交付件列表里指向 mab 的那一行（跳过 exclude_dir 下的变异列表包）。"""
    for s in scans:
        if not is_list_path(s["path"]):
            continue
        if exclude_dir and key_of(os.path.dirname(s["path"])) == key_of(exclude_dir):
            continue
        for r in read_list_rows(s["path"]):
            if r.get("MainAB") == mab:
                return r
    return None


def check_list_bundle(rep, b, by_ab):
    rows = read_list_rows(b["path"])
    if not rows:
        rep.hard("list.rows", "列表包解析不出任何行")
        return rows
    want = "list/characustom/" + os.path.basename(b["path"])
    got = (b["ab"] or {}).get("m_AssetBundleName") or ""
    if got == want:
        rep.ok("list.name", "m_AssetBundleName 与文件名一致（原版 180 包实测 100%% 同式）")
    else:
        rep.review("list.name", "m_AssetBundleName=%s ≠ 文件名推导 %s" % (got, want))
    if len(rows) == 1:
        rep.ok("list.rows", "单行 %s[%s]" % (rows[0]["__category__"], rows[0].get("ID")))
    return rows


LIST_KEYS = ("MainAB", "MainData", "Parent", "MainTex", "MainTexAB", "ColorMaskTex",
             "ColorMaskAB", "ThumbTex", "ThumbAB", "Sex")


def check_list_row(rep, row, by_ab, here, base_row=None):
    tag = "%s[%s]" % (row["__category__"], row.get("ID"))
    if base_row is not None:
        diff = [k for k in LIST_KEYS if row.get(k) != base_row.get(k)]
        if not diff:
            rep.ok("list.diff", "%s 与原列表文本逐键相同" % tag)
        for k in diff:
            rep.hard("list.diff.%s" % k, "%s %s：%r → %r（与原件列表文本不一致）"
                     % (tag, k, base_row.get(k), row.get(k)))
    if not row.get("Name") or row.get("Name") == "0":
        rep.hard("list.Name", "%s 没有名称" % tag)
    else:
        rep.ok("list.Name", "%s %s" % (tag, row["Name"]))
    mab, mdata = row.get("MainAB"), row.get("MainData")
    if not mab or mab == "0":
        rep.hard("list.MainAB", "%s MainAB 为空" % tag)
        return
    target = by_ab.get(mab)
    if target is None:
        if mab.startswith("chara/") and is_mod_path(row["__file__"]):
            rep.review("list.MainAB", "%s MainAB=%s 不在本次可见范围内（缺该文件即缺证据）"
                       % (tag, mab))
        else:
            rep.hard("list.MainAB", "%s MainAB=%s 不存在" % (tag, mab))
        return
    rep.ok("list.MainAB", "%s MainAB=%s 存在" % (tag, mab))
    if not mdata or mdata == "0":
        rep.hard("list.MainData", "%s MainData 为空" % tag)
        return
    found = check_prefab(rep, target, mdata)
    if found is False:
        rep.hard("list.MainData", "%s MainData=%s 不是 %s 里的 GameObject"
                 % (tag, mdata, os.path.basename(mab)))
    elif found is None:
        rep.review("list.MainData", "%s MainData 未校验" % tag)
    parent = row.get("Parent")
    if parent and parent not in ("0",):
        gos = go_names(target)
        if parent in gos:
            rep.ok("list.Parent", "%s 挂点 %s 在包内" % (tag, parent))
        elif parent.startswith("a_n_"):
            rep.review("list.Parent", "%s 挂点 %s 是身体骨架节点，离线无法校验" % (tag, parent))
        else:
            rep.hard("list.Parent", "%s 挂点 %s 既不在包内也不是 a_n_*" % (tag, parent))
    for tex_key, ab_key in (("MainTex", "MainTexAB"), ("ColorMaskTex", "ColorMaskAB"),
                            ("MainTex02", "MainTex02AB"), ("ColorMask02Tex", "ColorMask02AB")):
        name = row.get(tex_key)
        if not name or name == "0":
            continue
        abn = row.get(ab_key)
        tb = by_ab.get(abn)
        if tb is None:
            rep.hard("list.%s" % tex_key, "%s %s=%s 的 AB %s 不存在"
                     % (tag, tex_key, name, abn))
        elif name not in tex_names(tb):
            rep.hard("list.%s" % tex_key, "%s %s=%s 不在 %s"
                     % (tag, tex_key, name, os.path.basename(abn)))
        else:
            rep.ok("list.%s" % tex_key, "%s %s=%s ∈ %s" % (tag, tex_key, name,
                                                           os.path.basename(abn)))
    thumb = row.get("ThumbTex")
    if thumb and thumb not in ("0",):
        hits = []
        for abn, tb in by_ab.items():
            if isinstance(abn, str) and "/thumb/" in abn and thumb in sprite_names(tb):
                hits.append(tb)
        if hits:
            rep.ok("list.ThumbTex", "%s 缩略图 %s ∈ %s"
                   % (tag, thumb, os.path.basename(hits[0]["path"])))
        elif any("/thumb/" in str(k) for k in by_ab):
            rep.hard("list.ThumbTex", "%s 缩略图 %s 不在任何缩略图包里" % (tag, thumb))
        else:
            rep.review("list.ThumbTex", "%s 缩略图包不在扫描范围" % tag)


# ====================================================================== 组织
def gather(targets):
    seen, out = set(), []
    for t in targets:
        p = os.path.normpath(t)
        files = sorted(glob.glob(os.path.join(p, "**", "*.unity3d"), recursive=True)) \
            if os.path.isdir(p) else [p]
        for f in files:
            k = os.path.abspath(f)
            if k in seen:
                continue
            seen.add(k)
            try:
                out.append(scan_bundle(f))
            except Exception as ex:                 # noqa: BLE001
                print("!! 读不出 %s：%s" % (f, ex))
    return out


def print_report(rep):
    print("=== %s" % rel_to_root(rep.bundle))
    for r in rep.rows:
        print("  " + r.line())
    c = rep.counts()
    print("  RESULT %-6s HARD=%d REVIEW=%d PASS=%d" % (rep.level(), c[HARD], c[REVIEW], c[PASS]))
    uns = rep.unsupported()
    if uns:
        print("  !! 无依据 PASS：%s" % uns)


def check_one(b, others, listrow, vanilla_b, thumbs, exclude=()):
    """others 是唯一性比对用的整批扫描；exclude 里的路径不参与比对（负样本自身的原件）。"""
    rep = Report(b["path"])
    excluded = {key_of(p) for p in exclude}
    peers = None if others is None else [o for o in others if key_of(o["path"]) not in excluded]
    check_identity(rep, b, peers)
    by_pid = check_container(rep, b)
    check_assets(rep, b)
    meshes = check_meshes(rep, b)
    check_skinning(rep, b, meshes)
    check_materials(rep, b, listrow)
    check_textures(rep, b)
    check_runtime(rep, b, None)
    check_thumb(rep, b)
    if vanilla_b is not None:
        check_vanilla_alignment(rep, b, vanilla_b)
    if listrow:
        by_ab = {}
        for o in ([b] if peers is None else [b] + peers):
            by_ab[(o["ab"] or {}).get("m_AssetBundleName") or ""] = o
        check_list_row(rep, listrow, by_ab, b)
    return rep


def check_vanilla_alignment(rep, b, v):
    vn = set(go_names(v))
    bn = set(go_names(b))
    rep.ok("vanilla.nodes", "与原版 %s 同名 GameObject %d 个（原版共 %d）"
           % (os.path.basename(v["path"]), len(vn & bn), len(vn)))
    vt = set(tex_names(v))
    bt = set(tex_names(b))
    if vt & bt:
        rep.review("vanilla.textures", "与原版共用贴图名 %s（同名不同内容靠名字判不出）"
                   % sorted(vt & bt)[:3])
    else:
        rep.ok("vanilla.textures", "贴图名与原版无一相同（%d 对 %d）" % (len(bt), len(vt)))


def cmd_check(a):
    targets = [a.bundle] + ([a.vanilla] if a.vanilla else [])
    scans = gather(targets)
    if not scans:
        print("没有可检查的包：%s" % a.bundle)
        return 3
    others = scans
    vanilla_b = None
    if a.vanilla:
        vs = [s for s in scans if os.path.abspath(s["path"]).startswith(
            os.path.abspath(a.vanilla if os.path.isdir(a.vanilla) else os.path.dirname(a.vanilla)))]
        mods = [s for s in scans if s not in vs]
        others = mods + vs
        vanilla_b = vs[0] if len(vs) == 1 else None
    mains = [s for s in others if not is_list_path(s["path"])]
    listrow = None
    for s in others:
        if not is_list_path(s["path"]):
            continue
        for r in read_list_rows(s["path"]):
            if a.item and str(r.get("ID")) != str(a.item):
                continue
            listrow = r
    if not mains:
        print("没有可检查的包：%s" % a.bundle)
        return 3
    reps = [check_one(b, others, listrow if len(mains) == 1 else None, vanilla_b, None)
            for b in mains]
    for rep in reps:
        print_report(rep)
    bad = [r for r in reps if r.unsupported()]
    lv = max((r.level() for r in reps), key=lambda x: RANK[x])
    print("\nRESULT %s（%d 个包%s）" % (lv, len(reps),
          "" if not bad else "；%d 个包有无依据 PASS" % len(bad)))
    if a.json:
        write_json(a.json, reps)
    return EXIT[lv]


def write_json(path, reps, extra=None):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    payload = {"bundles": [{"bundle": rel_to_root(r.bundle), "level": r.level(),
                            "rows": [{"name": x.name, "level": x.level, "evidence": x.evidence}
                                     for x in r.rows]} for r in reps]}
    if extra:
        payload.update(extra)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1, sort_keys=True)


def cmd_batch(a):
    scans = gather(a.root)
    by_ab = {(s["ab"] or {}).get("m_AssetBundleName") or "": s for s in scans}
    rows_by_ab, reps = {}, []
    for s in scans:
        if not is_list_path(s["path"]):
            continue
        rep = Report(s["path"])
        check_identity(rep, s, scans)
        check_container(rep, s)
        check_assets(rep, s)
        for r in check_list_bundle(rep, s, by_ab):
            rows_by_ab.setdefault(r.get("MainAB"), []).append(r)
            check_list_row(rep, r, by_ab, s)
        reps.append(rep)
    for s in scans:
        if is_list_path(s["path"]):
            continue
        rows = rows_by_ab.get((s["ab"] or {}).get("m_AssetBundleName") or "") or []
        lr = rows[0] if len(rows) == 1 else None
        rep = check_one(s, scans, lr, None, True)
        if not rows:
            rep.review("list.row", "整套里没有唯一指向本包的列表行")
        elif len(rows) > 1:
            rep.review("list.row", "有 %d 条列表行指向本包" % len(rows))
        reps.append(rep)
    for rep in reps:
        print_report(rep)
        uns = rep.unsupported()
        if uns:
            rep.hard("gate.selfCheck", "上述 %d 条 PASS 没有 data-equal/runtime 依据" % len(uns))
    lv = max((r.level() for r in reps), key=lambda x: RANK[x]) if reps else REVIEW
    counts = {}
    for rep in reps:
        counts[rep.level()] = counts.get(rep.level(), 0) + 1
    print("\n== 汇总 ==")
    for rep in reps:
        c = rep.counts()
        print("%-7s %-58s H=%d R=%d P=%d" % (rep.level(), rel_to_root(rep.bundle),
                                             c[HARD], c[REVIEW], c[PASS]))
    print("RESULT %s（%d 个包：HARD=%d REVIEW=%d PASS=%d）"
          % (lv, len(reps), counts.get(HARD, 0), counts.get(REVIEW, 0), counts.get(PASS, 0)))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = os.path.join(a.out, "batch-%s.json" % stamp)
    write_json(out, reps, {"level": lv, "roots": a.root, "counts": counts})
    print("归档 %s" % rel_to_root(out))
    return EXIT[lv]


def cmd_neg(a):
    spec = json.load(open(os.path.join(a.root, "spec.json"), encoding="utf-8"))
    # 扫描面 = 交付包 + 负样本：身份唯一性要拿交付件和变异件一起比才判得出来
    scans = gather([a.scan[0], a.scan[1], a.root] +
                   [os.path.join(DEFAULT_GAME, "abdata", "chara", "co_top_00.unity3d")])
    # 同一原件的全部变异副本（不同负样本）都不能当"撞名的别人"
    derived = {}
    for case in spec["cases"]:
        derived.setdefault(os.path.basename(os.path.join(ROOT, case["base"])), set()).add(
            case["dir"])
    rows = []
    for case in spec["cases"]:
        d = os.path.join(a.root, case["dir"])
        files = sorted(glob.glob(os.path.join(d, "*.unity3d")))
        if not files:
            rows.append([case["id"], case["expect"], "-", "NOFILE", "-"])
            continue
        base_path = os.path.abspath(os.path.join(ROOT, case["base"]))
        base_scan = [s for s in scans if key_of(s["path"]) == key_of(base_path)]
        if is_list_path(case["base"]):
            b = [s for s in scans if os.path.dirname(s["path"]) == os.path.abspath(d)][0]
            # 基准行取**交付件同目录**里那条记录（变异副本里的文本已被改过）
            base_row = None
            for s in base_scan or []:
                base_row = next((r for r in read_list_rows(s["path"])
                                 if str(r.get("ID")) == str(case.get("item"))), None)
            rep = Report(b["path"])
            peers = [s for s in scans if key_of(s["path"]) != key_of(base_path)]
            check_identity(rep, b, peers)
            check_container(rep, b)
            check_assets(rep, b)
            by_ab = {(s["ab"] or {}).get("m_AssetBundleName") or "": s for s in peers + [b]}
            for r in check_list_bundle(rep, b, by_ab):
                check_list_row(rep, r, by_ab, b, base_row)
        else:
            b = [s for s in scans if key_of(s["path"]) == key_of(files[0])][0]
            # 变异体代表哪一件：交付件里指向它的那条列表行
            lr = list_row_by_mainab(scans, (b["ab"] or {}).get("m_AssetBundleName") or "",
                                    exclude_dir=os.path.abspath(d))
            sib = {os.path.join(a.root, dd, os.path.basename(base_path))
                  for dd in derived.get(os.path.basename(base_path), set())}
            rep = check_one(b, scans, lr, None, None, exclude={base_path} | sib)
        got = rep.level()
        want = case["expect"]
        # 见证行：判决类型必须由指定检查项给出（说明坏在预期的地方，不是被别的毛病顺手判死）。
        # 见证名字按子串匹配：写 format 能命中 tex.X.format，写 identity.cab 就是精确那一条。
        toks = case.get("witness", [])
        witness = [x for x in rep.rows
                   if x.level == want
                   and any(t in x.name for t in toks)
                   and any(e.startswith(("data-equal:", "unverifiable:")) for e in x.evidence)]
        ok = got == want and bool(witness)
        rows.append([case["id"], want, got, "OK" if ok else "MISS",
                     (witness[0].name + " | " + " ".join(witness[0].evidence))[:150]
                     if witness else "无见证行"])
    payload = {"cases": [dict(zip(("id", "want", "got", "verdict", "witness"), r)) for r in rows],
               "fails": sum(1 for r in rows if r[3] != "OK")}
    with open(os.path.join(a.out, "neg.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print("%-22s %-7s %-7s %-6s %s" % ("负样本", "期望", "实测", "判定", "见证行"))
    for r in rows:
        print("%-22s %-7s %-7s %-6s %s" % tuple(r))
    n_ok = len(rows) - payload["fails"]
    print("\nRESULT %s（%d/%d 命中）" % ("PASS" if not payload["fails"] else "FAIL", n_ok, len(rows)))
    return 0 if not payload["fails"] else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="hc_equiv", description="HC 包等价门禁")
    ap.add_argument("--game", default=DEFAULT_GAME)
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="单包/单件出判决")
    c.add_argument("--bundle", required=True)
    c.add_argument("--vanilla", default=None)
    c.add_argument("--item", default=None)
    c.add_argument("--json", default=None)
    c.set_defaults(func=cmd_check)

    b = sub.add_parser("batch", help="整目录逐包出判决")
    b.add_argument("--root", action="append", required=True)
    b.add_argument("--out", default=os.path.join(ROOT, "work", "gate"))
    b.set_defaults(func=cmd_batch)

    n = sub.add_parser("neg", help="负样本回归")
    n.add_argument("--root", default=os.path.join(ROOT, "work", "gate", "neg"))
    n.add_argument("--scan", action="append", default=[], required=False,
                   help="额外参与身份唯一性比对的范围（默认 dist/Sparkle_Cloth 与 dist/Sparkle_Hair）")
    n.add_argument("--out", default=os.path.join(ROOT, "work", "gate"))
    n.set_defaults(func=cmd_neg)

    a = ap.parse_args(argv)
    if a.cmd == "neg" and not a.scan:
        a.scan = [os.path.join(ROOT, "dist", "Sparkle_Cloth"),
                  os.path.join(ROOT, "dist", "Sparkle_Hair"),
                  # 原版只扫与负样本同名的那些件：CAB 撞名要跟原件一起比才看得见
                  os.path.join(DEFAULT_GAME, "abdata", "chara", "co_top_00.unity3d")]
    try:
        return a.func(a)
    except FileNotFoundError as ex:
        print("输入不存在：%s" % ex)
        return 3
    except Exception:                                # noqa: BLE001
        traceback.print_exc()
        return 3


if __name__ == "__main__":
    sys.exit(main())