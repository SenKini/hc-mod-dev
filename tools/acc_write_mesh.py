# -*- coding: utf-8 -*-
"""把一条刚性配件网格写进饰品 bundle（MeshFilter + MeshRenderer 那一类）。

为什么不用 hc_write_mesh：那个工具按**服装模板**的通道序号取数据（2=tangent、3=color、
4=uv0），而饰品模板（如 ao_head_010_00）没有 tangent，color 落在序号 2。直接套会把
tangent 当顶点色写进去，颜色就废了。docs/common/04-贴皮与残件补全通则.md 说"通道布局是契约"，这里就按契约来：
通道语义显式声明，尺寸从模板自己的 offset 反推，格式不变，只换数据。

用法:
  python tools/acc_write_mesh.py <in.unity3d> <meshName> <fit.json> <out.unity3d>
      [--ch-pos 0] [--ch-normal 1] [--ch-color 2] [--ch-uv0 4]

fit.json: {"positions": [[x,y,z]...], "uv0": [[u,v]...], "triangles": [[a,b,c]...]}
"""
import argparse
import json
import struct
import sys

import numpy as np

import UnityPy

FMT_SIZE = {0: 4, 1: 2, 2: 1, 3: 1, 4: 2, 5: 2, 6: 1, 7: 1, 8: 2, 9: 2, 10: 4, 11: 4, 12: 4, 13: 4, 14: 4}


def channel_dims(chans, stride):
    """从 offset 反推每个通道的分量数——UnityPy 有时把打包法线的 dimension 读成 52。"""
    offs = [c["offset"] for c in chans]
    live = [i for i, c in enumerate(chans) if c["dimension"] > 0]
    order = sorted(live, key=lambda i: offs[i])
    dims = [0] * len(chans)
    for k, i in enumerate(order):
        end = offs[order[k + 1]] if k + 1 < len(order) else stride
        dims[i] = (end - offs[i]) // FMT_SIZE[chans[i]["format"]] if chans[i]["dimension"] > 0 else 0
    return dims


def normals(P, T):
    n = [[0.0, 0.0, 0.0] for _ in P]
    for a, b, c in T:
        ux, uy, uz = P[b][0] - P[a][0], P[b][1] - P[a][1], P[b][2] - P[a][2]
        vx, vy, vz = P[c][0] - P[a][0], P[c][1] - P[a][1], P[c][2] - P[a][2]
        fx, fy, fz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        for i in (a, b, c):
            n[i][0] += fx
            n[i][1] += fy
            n[i][2] += fz
    out = []
    for x, y, z in n:
        l = (x * x + y * y + z * z) ** 0.5
        out.append((0.0, 0.0, 0.0) if l < 1e-12 else (x / l, y / l, z / l))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bundle")
    ap.add_argument("mesh")
    ap.add_argument("fit")
    ap.add_argument("out")
    ap.add_argument("--ch-pos", type=int, default=0)
    ap.add_argument("--ch-normal", type=int, default=1)
    ap.add_argument("--ch-color", type=int, default=2)
    ap.add_argument("--ch-uv0", type=int, default=4)
    ap.add_argument("--uv-from", default=None, help="只取 UV 的 JSON（acc_bake_tex.py 的产物）")
    ap.add_argument("--node-scale", type=float, default=1.0,
                    help="prefab 里网格节点相对挂点的缩放（模板实测，例如 1.1）")
    ap.add_argument("--node-offset", default="0,0,0",
                    help="prefab 里网格节点相对挂点的平移（模板实测，例如 0,-0.005,-0.025）")
    ap.add_argument("--node-rot", default="",
                    help="prefab 里网格节点相对挂点的旋转：x90 / y180 / z90 这类轴+角度（模板实测）")
    a = ap.parse_args()

    fit = json.load(open(a.fit, encoding="utf-8"))
    off = np.array([float(x) for x in a.node_offset.split(",")])
    # 节点链 p = R·(s·v) + off  ->  v = Rᵀ·((p−off)/s)。只有旋转节点是 det=+1 时就纯旋转，
    # 不会改缠绕方向；但如果模板里有镜像（det=−1），这里得额外翻三角形。
    Rm = np.eye(3)
    if a.node_rot:
        ax, deg = a.node_rot[0].lower(), float(a.node_rot[1:])
        th = np.deg2rad(deg)
        c, s = np.cos(th), np.sin(th)
        Rm = {"x": np.array([[1, 0, 0], [0, c, -s], [0, s, c]]),
              "y": np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]),
              "z": np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])}[ax]
        print("ACC> node rot %s -> %s" % (a.node_rot, np.round(Rm, 3).tolist()))
    P = [tuple(Rm.T @ ((np.asarray(p, float) - off) / a.node_scale)) for p in fit["positions"]]
    if a.uv_from:
        UV = [tuple(map(float, uv)) for uv in json.load(open(a.uv_from, encoding="utf-8"))["uv0"]]
    else:
        UV = [tuple(map(float, uv)) for uv in fit["uv0"]]
    T = [tuple(t) for t in fit["triangles"]]
    N = normals(P, T)
    n = len(P)

    env = UnityPy.load(a.bundle)
    target = None
    for o in env.objects:
        if o.type.name == "Mesh" and o.read_typetree().get("m_Name") == a.mesh:
            target = o
            break
    assert target is not None, "mesh not found: " + a.mesh
    tree = target.read_typetree()
    vd = tree["m_VertexData"]
    chans = vd["m_Channels"]
    old_n = vd["m_VertexCount"]
    stream = tree.get("m_StreamData") or {}
    if len(vd["m_DataSize"]):
        stride = len(vd["m_DataSize"]) // old_n
    elif stream.get("size"):
        # 外置顶点流：总字节数在 m_StreamData.size，除以顶点数就是 stride
        stride = stream["size"] // old_n
    else:
        sys.exit("cannot infer vertex stride: no inline data and no stream")
    dims = channel_dims(chans, stride)
    print("ACC> %s: %d verts, stride %d, channels %s" % (
        a.mesh, old_n, stride, [(i, chans[i]["format"], dims[i]) for i in range(len(chans)) if dims[i] > 0]))

    need = max(a.ch_normal, a.ch_color, a.ch_uv0) + 1
    assert len(chans) > need, "template has only %d channels, need index %d" % (len(chans), need)

    buf = bytearray(stride * n)
    for i in range(n):
        vals = {
            a.ch_pos: P[i],
            a.ch_normal: N[i] + (0.0,) * max(0, dims[a.ch_normal] - 3),
            a.ch_color: (1.0,) * dims[a.ch_color],
            a.ch_uv0: UV[i],
        }
        for ci, c in enumerate(chans):
            d = dims[ci]
            if d == 0:
                continue
            v = vals.get(ci, (0.0,) * d)
            v = tuple(v[:d]) + (0.0,) * max(0, d - len(v))
            fmt = c["format"]
            p = i * stride + c["offset"]
            if fmt == 0:
                struct.pack_into("<%df" % d, buf, p, *v)
            elif fmt == 1:
                struct.pack_into("<%de" % d, buf, p, *v)
            elif fmt == 2:
                struct.pack_into("<%dB" % d, buf, p, *[max(0, min(255, int(round(x * 255)))) for x in v])
            elif fmt == 10:
                struct.pack_into("<%dI" % d, buf, p, *[int(x) for x in v])
            elif fmt == 11:
                struct.pack_into("<%di" % d, buf, p, *[int(x) for x in v])
            else:
                sys.exit("unsupported vertex format %s on channel %d" % (fmt, ci))

    xs = [p[0] for p in P]
    ys = [p[1] for p in P]
    zs = [p[2] for p in P]
    aabb = {"m_Center": {"x": (min(xs) + max(xs)) / 2, "y": (min(ys) + max(ys)) / 2, "z": (min(zs) + max(zs)) / 2},
            "m_Extent": {"x": (max(xs) - min(xs)) / 2, "y": (max(ys) - min(ys)) / 2, "z": (max(zs) - min(zs)) / 2}}
    vd["m_DataSize"] = bytes(buf)
    vd["m_VertexCount"] = n
    # 模板的顶点流是外置的（m_StreamData 指向 .resS）。只改 m_DataSize 不生效：Unity 会
    # 继续按 StreamData 去读旧几何。这里把流指针清空，改用内联顶点数据。
    stream = tree.get("m_StreamData") or {}
    if stream.get("path"):
        print("ACC> stream %s (%d B @ %d) -> inline" % (stream.get("path"), stream.get("size", 0), stream.get("offset", 0)))
    tree["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
    tree["m_IndexBuffer"] = [b for t in T for b in struct.pack("<3H", *t)]
    tree["m_SubMeshes"] = [{
        "firstByte": 0, "indexCount": len(T) * 3, "topology": 0, "baseVertex": 0,
        "firstVertex": 0, "vertexCount": n, "localAABB": aabb,
    }]
    tree["m_LocalAABB"] = aabb
    target.save_typetree(tree)
    print("ACC> wrote %d verts / %d tris, datasize %d, aabb %s" % (
        n, len(T), len(buf), [round(aabb["m_Center"][k], 4) for k in "xyz"]))

    import os
    import shutil
    scratch = os.path.join("work", "acc", "_save")
    os.makedirs(scratch, exist_ok=True)
    for f in os.listdir(scratch):
        if f.endswith(".unity3d"):
            os.remove(os.path.join(scratch, f))
    env.save(pack="lz4", out_path=scratch)
    produced = [os.path.join(scratch, f) for f in os.listdir(scratch) if f.endswith(".unity3d")]
    if not produced:
        sys.exit("save produced no bundle in " + scratch)
    produced = max(produced, key=os.path.getsize)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    shutil.copyfile(produced, a.out)
    print("ACC> saved", a.out)


if __name__ == "__main__":
    main()
