# -*- coding: utf-8 -*-
"""给 AssetBundle 换内部的 CAB 名（SerializedFile 名）。

为什么需要它：改 `AssetBundle.m_Name` 只改了"牌子"，Unity 判断两个包是否相同用的是
**包内 SerializedFile 的 CAB 名**（`CAB-<32 hex>`）。两个 mod 都从同一个原版包复制时，
CAB 名一字不差，于是第二个包 `LoadFromFile` 直接失败：

    The AssetBundle 'hanabi_backskirt01.unity3d' can't be loaded because
    another AssetBundle with the same files is already loaded.

表现就是列表里点得中、缩略图正常、模型不出现。docs/parts/27-挂点-饰品与配饰.md。

顺带处理第二层：Mesh / Texture2D 的 `m_StreamData.path` 里写着
`archive:/CAB-xxx/CAB-xxx.resS`，只改文件目录表不改对象内路径的话，顶点/贴图会去读
一个不存在的流。所以保存后对整份字节做**等长替换**（新旧 CAB 名长度相同，安全）。

用法:
  python tools/acc_cab.py --bundle in.unity3d --out out.unity3d --tag hanabi_backskirt01
  python tools/acc_cab.py --bundle in.unity3d --out out.unity3d --cab CAB-<32 hex>
"""
import argparse
import hashlib
import os
import re
import sys

import UnityPy

CAB_RE = re.compile(rb"CAB-[0-9a-f]{32}")


def cab_for(tag):
    return "CAB-" + hashlib.md5(("hc-mod:" + tag).encode("utf-8")).hexdigest()


def recab_file(src, out, tag="", cab="", quiet=False):
    """把 src 的 CAB 换成新名写到 out。返回 (old, new, replaced_bytes)。"""
    env = UnityPy.load(src)
    if len(env.files) != 1:
        raise SystemExit("expected one file in the bundle, got %d" % len(env.files))
    bf = list(env.files.values())[0]

    cabs = [k for k in bf.files if not k.endswith(".resS")]
    if len(cabs) != 1:
        raise SystemExit("expected exactly one serialized file, got %s" % cabs)
    old_cab = cabs[0]

    new_cab = cab or cab_for(tag or os.path.splitext(os.path.basename(out))[0])
    if not re.fullmatch(r"CAB-[0-9a-f]{32}", new_cab):
        raise SystemExit("bad cab name %r (want CAB- + 32 lowercase hex)" % new_cab)
    if len(new_cab) != len(old_cab):
        raise SystemExit("length mismatch: %d vs %d" % (len(new_cab), len(old_cab)))

    if not quiet:
        print("CAB> %s -> %s" % (old_cab, new_cab))

    # 1) 目录表：bf.files 的 key + SerializedFile 自身的 name
    newmap = {}
    for k, v in list(bf.files.items()):
        nk = k.replace(old_cab, new_cab)
        if hasattr(v, "name"):
            try:
                v.name = nk
            except Exception as e:
                if not quiet:
                    print("  warn: cannot set name on %s (%s)" % (type(v).__name__, e))
        newmap[nk] = v
    bf.files = newmap

    # 2) 对象内 m_StreamData.path 等仍然写着旧 CAB，等长替换
    data = bf.save(packer="lz4")
    if not isinstance(data, (bytes, bytearray)) or len(data) < 1024:
        raise SystemExit("bundle save failed (got %r)" % (type(data).__name__,))
    old_b, new_b = old_cab.encode(), new_cab.encode()
    replaced = bytes(data).count(old_b)
    data = bytes(data).replace(old_b, new_b)

    d = os.path.dirname(os.path.abspath(out))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out, "wb") as fp:
        fp.write(data)

    # 3) 回读校验
    chk = UnityPy.load(out)
    got = [k for k in list(chk.files.values())[0].files if not k.endswith(".resS")]
    left = open(out, "rb").read().count(old_b)
    if got != [new_cab] or left:
        raise SystemExit("verify FAILED: files=%s old-left=%d" % (got, left))
    if not quiet:
        print("CAB> 字节替换 %d 处；saved %s (%d B)" % (replaced, out, len(data)))
    return old_cab, new_cab, replaced


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cab", default="", help="新的 CAB 名（CAB- + 32 hex）；不给则由 --tag 派生")
    ap.add_argument("--tag", default="", help="派生 CAB 名的种子，通常用 mod 文件名；默认用 --out 的 basename")
    a = ap.parse_args()
    recab_file(a.bundle, a.out, tag=a.tag, cab=a.cab)


if __name__ == "__main__":
    main()
