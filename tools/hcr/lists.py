# -*- coding: utf-8 -*-
"""列表链（C1 §1）：`abdata/list/characustom/*.unity3d` 的 TextAsset -> 行 -> AB / asset 名。

解码口径（与仓库既有 `tools/ab/hc_list.py` 的 `ListData.decode` 一致，逐块 consumed == len 自检）：

    u8   version(4)
    i32  category            (= ChaListData.CategoryNo)
    i32  unused              (= 0，游戏侧未读)
    i32  ncol
    i32  colIds[ncol]        (= ChaListData.LstKey，KeyType 序号)
    i32  nrow
    行 × nrow:
        i32  id              (col 26 的副本)
        i32  kind            (col 27 的副本)
        ncol × val:
            val = i32 n >= 0  -> 整数 n
                | i32 n < 0   -> 字符串：utf8 字节数 = -n-1，随后 i32 UTF-16 字符数，再是字节

`ListInfoBase::.ctor` 只把"有内容"的列写进 `table`（`ContainsKey` / `GetInfo` 都作用在它上面），
所以 `get()` 对没有值的列返回 `"0"`（G2），和游戏侧一致。
"""
import os
import struct

import UnityPy

LIST_DIR = os.path.join("abdata", "list", "characustom")

# ChaListDefine.KeyType 序号（work/il2cpp/src/ChaListDefine.cs）
KEYTYPE = {
    "Category": 0, "DistributionNo": 1, "CheekTex": 2, "ColorMask02AB": 3, "ColorMask02Tex": 4,
    "ColorMaskAB": 5, "ColorMaskTex": 6, "Coordinate": 7, "EpsTex": 8, "EpsTexAB": 9,
    "EyeBase": 10, "EyebrowTex": 11, "EyeHiDownTex": 12, "EyeHitomi": 13, "EyeHiUpTex": 14,
    "EyelineDownTex": 15, "EyelineShadowTex": 16, "EyelineUpTex": 17, "EyepipilTex": 18,
    "EyelidTex": 19, "EyeObjNo": 20, "EyeshadowTex": 21, "EyesPtn": 22, "EyeTex": 23,
    "EyeWhiteTex": 24, "HideHair": 25, "ID": 26, "Kind": 27, "LineMask": 28, "LiplineTex": 29,
    "LipTex": 30, "MainAB": 31, "MainData": 32, "MainManifest": 33, "MainTex": 34,
    "MainTex02": 35, "MainTex02AB": 36, "MainTexAB": 37, "MatAB": 38, "MatData": 39,
    "MatManifest": 40, "MoleTex": 41, "Name": 42, "NipTex": 43, "NormalData": 44,
    "NormallMapDetail": 45, "NoseTex": 46, "NotBra": 47, "OverTopMask": 48, "OverTopMaskAB": 49,
    "OverBotMask": 50, "OverBotMaskAB": 51, "OverBraMask": 52, "OverBraMaskAB": 53,
    "OverInnerMask": 54, "OverInnerMaskAB": 55, "PaintTex": 56, "Parent": 57, "Possess": 58,
    "SetHair": 59, "Sex": 60, "ShapeAnime": 61, "StateType": 62, "SunburnTex": 63,
    "UnderhairTex": 64, "NipHide": 65, "KokanHide": 66, "ThumbAB": 67, "ThumbTex": 68,
    "PosX": 69, "PosY": 70, "Rot": 71, "Scale": 72, "CenterX": 73, "MoveX": 74, "CenterY": 75,
    "MoveY": 76, "CenterScale": 77, "AddScale": 78,
    "DefCoorde01": 79, "DefCoorde02": 80, "DefCoorde03": 81, "DefCoorde04": 82,
    "DefCoorde05": 83, "DefCoorde06": 84, "DefCoorde07": 85, "Data01": 86, "Data02": 87,
    "Data03": 88, "Eyebrow01": 89, "Eyebrow02": 90, "Eyebrow03": 91, "Eye01": 92, "Eye02": 93,
    "Eye03": 94, "Mouth01": 95, "Mouth02": 96, "Mouth03": 97, "ColorMask03AB": 98,
    "ColorMask03Tex": 99, "MainTex03AB": 100, "MainTex03": 101, "LampTexAB": 102,
    "LampTex": 103, "MabUV": 104, "HideShorts": 105, "PaintMaskAB": 106, "PaintMask": 107,
    "HalfUndress": 108, "Image": 109, "Attribute": 110, "Detail": 111, "MoleLayoutID": 112,
    "DentTexAB": 113, "DentTex": 114, "Yurayura": 115, "Texture2AB": 116, "Texture2": 117,
    "TileAnimation": 118, "TileAnimationR": 119, "SizeSpeed": 120, "SizeSpeedR": 121,
    "SizeWidth": 122, "SizeWidthR": 123, "AngleSpeed": 124, "AngleSpeedR": 125, "Preset": 126,
    "NailHide": 127, "NoShake": 128, "ShoesType": 129, "FAVOR": 130, "ENJOYMENT": 131,
    "AVERSION": 132, "SLAVERY": 133, "WeightType": 134, "SocksDent": 135, "SkirtType": 136,
    "Sort": 137,
}
KEYTYPE_NAME = {v: k for k, v in KEYTYPE.items()}

CATEGORY = {
    "cha_sample_f": 0, "cha_sample_m": 1, "cha_eyeset": 2, "bodypaint_layout": 3,
    "cha_default_cos_f": 4, "cha_default_cos_m": 5, "facepaint_layout": 7,
    "mole_layout": 8, "cha_sample_m_ex": 9, "init_mind_param": 10,
    "bo_head": 100, "bo_hair_b": 101, "bo_hair_f": 102, "bo_hair_s": 103, "bo_hair_o": 104,
    "co_top": 105, "co_bot": 106, "co_bra": 107, "co_shorts": 108, "co_gloves": 109,
    "co_panst": 110, "co_socks": 111, "co_shoes": 112,
    "ao_none": 120, "ao_hair": 121, "ao_head": 122, "ao_face": 123, "ao_neck": 124,
    "ao_body": 125, "ao_waist": 126, "ao_leg": 127, "ao_arm": 128, "ao_hand": 129,
    "ao_kokan": 130,
    "cpo_sailor_a": 200, "cpo_sailor_b": 201, "cpo_sailor_c": 202,
    "cpo_jacket_a": 210, "cpo_jacket_b": 211, "cpo_jacket_c": 212,
    "mt_face_detail": 400, "mt_eyeshadow": 401, "mt_cheek": 402, "mt_lip": 403,
    "mt_lipline": 404, "mt_face_paint": 405, "mt_eyebrow": 406, "mt_eye_white": 407,
    "mt_eye": 408, "mt_eye_gradation": 409, "mt_eye_hi_up": 410, "mt_eye_hi_down": 411,
    "mt_eyeline_up": 412, "mt_eyeline_down": 413, "mt_nose": 414, "mt_mole": 415,
    "face_preset": 416, "mt_eyepipil": 417, "mt_eyelid": 418,
    "mt_body_detail": 420, "mt_body_paint": 421, "mt_sunburn": 422, "mt_nip": 423,
    "mt_underhair": 424, "bo_nail": 425, "bo_nail_leg": 426,
    "mt_pattern": 430, "mt_emblem": 431, "mt_ramp": 432, "mt_hairgloss": 433,
    "ex_bo_body": 500, "ex_bo_head": 501, "ex_bo_hair": 502, "ex_co_clothes": 503,
    "ex_co_shoes": 504, "preset_eyepipil": 600, "mt_dummy": 999,
}
CATEGORY_NAME = {v: k for k, v in CATEGORY.items()}

FAILED_STR = "0"

# 三链（服装 / 饰品 / 头发）实际用到的列，快照按这个顺序输出
COLUMNS = ("MainManifest", "MainAB", "MainData", "MainTex", "MainTexAB", "MainTex02",
           "MainTex02AB", "MainTex03", "MainTex03AB", "MatManifest", "MatAB", "MatData",
           "Parent", "Kind", "NoShake", "ShoesType", "HideHair", "Yurayura", "Sort")


class ListError(Exception):
    pass


def _script_bytes(obj):
    raw = obj.read().m_Script
    if isinstance(raw, str):
        raw = raw.encode("utf-8", "surrogateescape")
    return bytes(raw)


def decode(data):
    """整块解码；必须正好吃完整块，否则抛 ListError。返回 (category, cols, rows, version)。"""
    if not data:
        raise ListError("空块")
    off = [1]

    def i32():
        if off[0] + 4 > len(data):
            raise ListError("读越界 @%d" % off[0])
        v = struct.unpack_from("<i", data, off[0])[0]
        off[0] += 4
        return v

    version = data[0]
    if version != 4:
        raise ListError("version 不是 4: %d" % version)
    cat = i32()
    i32()                                   # 游戏侧不读的填充位
    ncol = i32()
    if not 0 < ncol <= 200:
        raise ListError("列数越界 %d" % ncol)
    cols = [i32() for _ in range(ncol)]
    for c in cols:
        if c not in KEYTYPE_NAME:
            raise ListError("未知 KeyType %d（列定义越界）" % c)
    nrow = i32()
    if not 0 <= nrow <= 100000:
        raise ListError("行数越界 %d" % nrow)
    rows = []
    for r in range(nrow):
        rid = i32()
        kind = i32()
        vals = []
        for j in range(ncol):
            v = i32()
            if v >= 0:
                vals.append(str(v))
            else:
                nb = -v - 1
                _chars = i32()
                if off[0] + nb > len(data):
                    raise ListError("串越界 行%d 列%d" % (r, j))
                vals.append(data[off[0]:off[0] + nb].decode("utf-8", "surrogateescape"))
                off[0] += nb
        rows.append({"id": rid, "kind": kind, "vals": vals})
    if off[0] != len(data):
        raise ListError("未吃完整块：consumed %d / %d" % (off[0], len(data)))
    return cat, cols, rows, version


def _to_int(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


class Row(object):
    """ListInfoBase 的离线镜像：table 只含"有内容"的列。"""

    __slots__ = ("values", "category", "rid", "kind")

    def __init__(self, rid, kind, values, category):
        self.rid = rid
        self.kind = kind
        self.values = values                # {KeyType: str}
        self.category = category

    def contains(self, key):
        return KEYTYPE[key] in self.values

    def get(self, key):
        return self.values.get(KEYTYPE[key], FAILED_STR)

    def get_int(self, key):
        return _to_int(self.values.get(KEYTYPE[key]))

    def columns(self, names=COLUMNS):
        return {n: self.get(n) for n in names}


class ListDB(object):
    """`ChaListControl._table`：category -> {id: Row}，文件名按字典序加载，同 id 后者覆盖。"""

    def __init__(self, game_root):
        self.root = game_root
        self.tables = {}
        self.sources = {}
        self.errors = []
        self.rows_seen = 0

    def category(self, name_or_int):
        c = name_or_int if isinstance(name_or_int, int) else CATEGORY[name_or_int]
        return self.tables.get(c, {})

    def get(self, name_or_int, item_id):
        return self.category(name_or_int).get(int(item_id))

    def load_file(self, path):
        base = os.path.basename(path)
        env = UnityPy.load(path)
        for obj in env.objects:
            if obj.type.name != "TextAsset":
                continue
            try:
                cat, cols, rows, _ver = decode(_script_bytes(obj))
            except (ListError, struct.error) as e:
                self.errors.append({"file": base, "path_id": obj.path_id, "error": str(e)})
                continue
            tab = self.tables.setdefault(cat, {})
            for r in rows:
                vals = {cols[j]: r["vals"][j] for j in range(len(cols)) if cols[j] != 26}
                row = Row(r["id"], r["kind"], vals, cat)
                tab[r["id"]] = row
                self.sources[r["id"]] = {"file": base, "category": cat}
            self.rows_seen += len(rows)
        return self

    def load_all(self):
        d = os.path.join(self.root, LIST_DIR)
        names = sorted(n for n in os.listdir(d) if n.endswith(".unity3d"))
        for n in names:
            self.load_file(os.path.join(d, n))
        return self

    def summary(self):
        return {CATEGORY_NAME.get(c, str(c)): len(t) for c, t in sorted(self.tables.items())}

    def columns_of(self, name_or_int):
        """该 category 第一次出现的列定义（同一 category 在所有文件里列定义一致）。"""
        c = name_or_int if isinstance(name_or_int, int) else CATEGORY[name_or_int]
        for rid, row in self.category(c).items():
            return [KEYTYPE_NAME[k] for k in sorted(row.values)]
        return []

    def ab_of(self, name_or_int, item_id, key="MainAB"):
        row = self.get(name_or_int, item_id)
        return None if row is None else row.get(key)


def ab_file(game_root, rel):
    """列表里的 `chara/xxx.unity3d` 或 `abdata/chara/xxx.unity3d` -> 真实文件路径。"""
    rel = (rel or "").replace("\\", "/")
    if rel.startswith("abdata/"):
        return os.path.join(game_root, rel)
    return os.path.join(game_root, "abdata", rel)