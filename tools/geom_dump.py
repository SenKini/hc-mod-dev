# -*- coding: utf-8 -*-
"""Dump skinned meshes (positions) from HC bundles into .npz for analysis.

Usage:
  geom_dump.py list  <bundle>                       # list mesh names / vert counts / bbox
  geom_dump.py dump  <bundle> <meshName> <out.npz>  # positions/normals/uv0/tris + bones
"""
import sys, struct
import numpy as np
import UnityPy

FMT_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4, 12: 4, 13: 4, 14: 4}
FMT_CODE = {0: "f", 1: "e", 2: "B", 3: "b", 4: "H", 5: "h", 6: "B", 7: "b", 8: "H", 9: "h", 10: "I", 11: "i"}


def align16(x):
    return (x + 15) & ~15


def norm_channels(ch, data_len, n):
    """把 m_Channels 里读错的 dimension 修正过来（UnityPy 会把打包法线读成 52）。

    权威信息是 offset：相邻 offset 之差 ÷ 格式字节数 = 该通道的分量数。
    但**必须按 stream 分组**——一条网格可以有多段顶点流（如发型：stream0 pos/normal/color、
    stream1 uv0/uv1、stream2 weights/indices 各自紧凑排列），跨 stream 比 offset 会把维度算错
    （曾把发型的位置通道从 3 算成 1，dump 出 ±1 的一坨垃圾）。
    只有单流时才用"总长度 / 顶点数"当最后一段的 stride；多流时本流最后一个通道保留原始 dimension。
    """
    fixed = [dict(c) for c in ch]
    live = [i for i, c in enumerate(ch) if c["dimension"] > 0]
    if not live:
        return fixed
    streams = sorted({ch[i]["stream"] for i in live})
    stride = (data_len // n) if (len(streams) == 1 and data_len and n) else None
    for s in streams:
        idx = sorted([i for i in live if ch[i]["stream"] == s], key=lambda i: ch[i]["offset"])
        for k, i in enumerate(idx):
            fmt = ch[i]["format"]
            if fmt not in FMT_SIZE:
                continue
            if k + 1 < len(idx):
                size = ch[idx[k + 1]]["offset"] - ch[i]["offset"]
            elif stride:
                size = stride - ch[i]["offset"]
            else:
                continue
            if size <= 0 or size % FMT_SIZE[fmt]:
                continue
            d = size // FMT_SIZE[fmt]
            if 0 < d <= 4 and d != fixed[i]["dimension"]:
                fixed[i]["dimension"] = d
    return fixed


def layout(channels, n):
    nstream = 1 + max(c["stream"] for c in channels)
    strides = {}
    for s in range(nstream):
        stride = 0
        for c in channels:
            if c["stream"] == s and c["dimension"] > 0:
                stride += c["dimension"] * FMT_SIZE[c["format"]]
        strides[s] = stride
    offs, acc = {}, 0
    for s in range(nstream):
        offs[s] = acc
        acc = align16(acc + strides[s] * n)
    return offs, strides, acc


def chan_val(channels, idx, offs, strides, data, n):
    c = channels[idx]
    if c["dimension"] == 0:
        return None
    base = offs[c["stream"]] + c["offset"]
    stride = strides[c["stream"]]
    code = FMT_CODE[c["format"]]
    return np.array([struct.unpack_from("<%d%s" % (c["dimension"], code), data, base + i * stride)
                     for i in range(n)], dtype=float)


def load(path):
    env = UnityPy.load(path)
    return env


def mesh_index(env):
    objs = {}
    for o in env.objects:
        objs[o.path_id] = o
    out = []
    for o in env.objects:
        if o.type.name != "Mesh":
            continue
        t = o.read_typetree()
        vd = t["m_VertexData"]
        n = vd["m_VertexCount"]
        ch = vd["m_Channels"]
        data = bytes(vd["m_DataSize"])
        if not data:
            # 外置顶点流（m_StreamData 指向 .resS）：本工具不解包流，用 acc_write_mesh 处理
            print("SKIP %-40s 顶点数据在 m_StreamData（外置流），无法直接 dump" % t.get("m_Name"))
            continue
        ch = norm_channels(ch, len(data), n)
        offs, strides, total = layout(ch, n)
        pos = chan_val(ch, 0, offs, strides, data, n)
        bb = (pos.min(0), pos.max(0)) if len(pos) else (None, None)
        out.append((t.get("m_Name"), o.path_id, n, bb, t, ch, offs, strides, data))
    return objs, out


def main():
    cmd = sys.argv[1]
    env = load(sys.argv[2])
    objs, meshes = mesh_index(env)
    if cmd == "list":
        for name, pid, n, bb, t, *_ in meshes:
            sub = t.get("m_SubMeshes") or []
            bb_s = "n/a" if bb[0] is None else "min(%.4f,%.4f,%.4f) max(%.4f,%.4f,%.4f)" % (*bb[0], *bb[1])
            print("%-42s pid=%-12d v=%-6d sub=%-2d %s" % (name, pid, n, len(sub), bb_s))
        print("--- SMR ---")
        for o in env.objects:
            if o.type.name != "SkinnedMeshRenderer":
                continue
            t = o.read_typetree()
            mid = (t.get("m_Mesh") or {}).get("m_PathID")
            mn = next((m[0] for m in meshes if m[1] == mid), "?")
            go = (t.get("m_GameObject") or {}).get("m_PathID")
            gname = None
            for o2 in env.objects:
                if o2.path_id == go and o2.type.name == "GameObject":
                    gname = o2.read_typetree().get("m_Name")
            nb = len(t.get("m_Bones") or [])
            en = t.get("m_Enabled")
            print("SMR %-30s go=%-24s mesh=%-30s bones=%d enabled=%s" % (str(o.path_id), gname, mn, nb, en))
        print("--- prefab roots (Transform with m_Father null) ---")
        for o in env.objects:
            if o.type.name not in ("Transform",):
                continue
            t = o.read_typetree()
            if (t.get("m_Father") or {}).get("m_PathID", 0) == 0:
                go = (t.get("m_GameObject") or {}).get("m_PathID")
                gname = next((o2.read_typetree().get("m_Name") for o2 in env.objects
                              if o2.path_id == go and o2.type.name == "GameObject"), "?")
                print("ROOT", gname, "pos", t.get("m_LocalPosition"), "rot", t.get("m_LocalRotation"),
                      "scale", t.get("m_LocalScale"))
        return
    if cmd == "dump":
        want, out = sys.argv[3], sys.argv[4]
        rec = next((m for m in meshes if m[0] == want), None)
        if rec is None:
            raise SystemExit("mesh not found: " + want)
        name, pid, n, bb, t, ch, offs, strides, data = rec
        pos = chan_val(ch, 0, offs, strides, data, n)
        nrm = chan_val(ch, 1, offs, strides, data, n)
        uv0 = chan_val(ch, 4, offs, strides, data, n)
        wts = chan_val(ch, 12, offs, strides, data, n)
        bid = chan_val(ch, 13, offs, strides, data, n)
        ib = t["m_IndexBuffer"]
        if not isinstance(ib, (bytes, bytearray)):
            ib = bytes(int(v) for v in ib)
        tri = np.array(struct.unpack_from("<%dH" % (len(ib) // 2), ib, 0), dtype=np.int32)
        np.savez_compressed(out, name=name, positions=pos, normals=nrm if nrm is not None else np.zeros((n, 3)),
                            uv0=uv0 if uv0 is not None else np.zeros((n, 2)),
                            weights=wts if wts is not None else np.zeros((n, 4)),
                            bone_indices=bid if bid is not None else np.zeros((n, 4)),
                            triangles=tri)
        print("DUMP>", out, name, "verts", n, "tris", len(tri) // 3, "bbox",
              np.round(pos.min(0), 4), np.round(pos.max(0), 4))


if __name__ == "__main__":
    main()
