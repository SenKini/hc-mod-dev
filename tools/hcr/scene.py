# -*- coding: utf-8 -*-
"""场景链：Transform 层级 -> 世界矩阵。

C1 §4 口径：Unity 的 `Matrix4x4` 按 **列主序** 存成 16 个 float，`m_00..m_03` 是第一列；
`TransformPoint(p) = R·p + t`，即 `p_world = M[0:3,0]·x + M[0:3,1]·y + M[0:3,2]·z + M[0:3,3]`。
局部 TRS：`M = T(pos) · R(rot) · S(scl)`（平移在最后一步施加，与 `Transform.localToWorldMatrix` 相同）。
世界矩阵自根向下逐级右乘：`M_world = M_father · M_local`。

轴/手性：本 game 是 UnityEngine 默认坐标系（x 右 / y 上 / z 前），四元数分量序为 `(x, y, z, w)`；
矩阵运算本身不引入任何手性或翻转。
"""
import numpy as np


def quat_matrix(q):
    """(x,y,z,w) 单位四元数 -> 3x3 旋转矩阵，**行主序**（`M[r][c]`）。

    Unity 的 `Quaternion → Matrix4x4` 把同一个四元数元素摆成"列向量约定"的矩阵，
    即 `Rotate(v) = M · v`；把它按行展开写成 `M[r][c]` 就是下面这张表（转置关系：
    `M[i][j] = 1 - 2(y²+z²)` 这一项在 i=j 时相同，交叉项 `xy+wz` 落在 `[0][1]`）。
    这样 `(M · p)[r] = Σ_c M[r][c] p[c]` 与 `M_TRS[:3,:3] @ p` 完全一致。
    """
    x, y, z, w = (float(v) for v in q)
    n = x * x + y * y + z * z + w * w
    if n <= 0.0:
        return np.eye(3)
    s = 2.0 / n
    xs, ys, zs = x * s, y * s, z * s
    wx, wy, wz = w * xs, w * ys, w * zs
    xx, xy, xz = x * xs, x * ys, x * zs
    yy, yz, zz = y * ys, y * zs, z * zs
    return np.array([
        [1.0 - (yy + zz), xy - wz, xz + wy],
        [xy + wz, 1.0 - (xx + zz), yz - wx],
        [xz - wy, yz + wx, 1.0 - (xx + yy)],
    ])


def trs_matrix(pos, rot, scl):
    m = np.eye(4)
    r = quat_matrix(rot)
    s = np.asarray([float(v) for v in scl])
    m[:3, :3] = r * s[None, :]
    m[:3, 3] = [float(v) for v in pos]
    return m


def _vec3(v):
    if isinstance(v, dict):
        return (float(v.get("x", 0.0)), float(v.get("y", 0.0)), float(v.get("z", 0.0)))
    return tuple(float(a) for a in (v or (0.0, 0.0, 0.0)))


def _quat(v):
    if isinstance(v, dict):
        return (float(v.get("x", 0.0)), float(v.get("y", 0.0)), float(v.get("z", 0.0)),
                float(v.get("w", 1.0)))
    if v is None:
        return (0.0, 0.0, 0.0, 1.0)
    return tuple(float(a) for a in v)


def ppid(ref):
    """PPtr -> path_id（同文件内）；0 表示空引用。"""
    if not ref:
        return 0
    return int(ref.get("m_PathID", 0) or 0)


def go_components(refs):
    """GameObject.m_Component -> 组件 path_id 列表。

    UnityPy 把 Pair<PPtr> 解成 `{"component": {...}}`，也见过直接给 PPtr 的形态，两种都收。
    """
    out = []
    for ref in refs or []:
        if isinstance(ref, dict) and isinstance(ref.get("component"), dict):
            out.append(ppid(ref["component"]))
        else:
            out.append(ppid(ref))
    return [p for p in out if p]


class Node(object):
    __slots__ = ("pid", "go", "name", "father", "children", "local", "world", "components")

    def __init__(self, pid, go, name, father, local):
        self.pid = pid
        self.go = go
        self.name = name
        self.father = father
        self.children = []
        self.local = local
        self.world = None
        self.components = []


class SceneGraph(object):
    """一个 bundle 内的 Transform 树。"""

    def __init__(self):
        self.nodes = {}
        self.roots = []
        self.go_name = {}
        self.go_components = {}

    @classmethod
    def build(cls, objs):
        g = cls()
        for pid, o in objs.items():
            if o.type.name != "GameObject":
                continue
            t = o.read_typetree()
            g.go_name[pid] = t.get("m_Name")
            g.go_components[pid] = go_components(t.get("m_Component"))
        for pid, o in objs.items():
            if o.type.name != "Transform":
                continue
            t = o.read_typetree()
            go = ppid(t.get("m_GameObject"))
            node = Node(pid, go, g.go_name.get(go), ppid(t.get("m_Father")),
                        trs_matrix(_vec3(t.get("m_LocalPosition")),
                                   _quat(t.get("m_LocalRotation")),
                                   _vec3(t.get("m_LocalScale"))))
            g.nodes[pid] = node
        for node in g.nodes.values():
            if node.father and node.father in g.nodes:
                g.nodes[node.father].children.append(node)
            else:
                node.father = 0
                g.roots.append(node)
        g.resolve_all()
        return g

    def resolve_all(self):
        """按层展开，自根向下算世界矩阵（`M_world = M_father · M_local`）。"""
        frontier = [(n, np.eye(4)) for n in self.roots]
        while frontier:
            nxt = []
            for node, pw in frontier:
                node.world = pw @ node.local
                for c in node.children:
                    nxt.append((c, node.world))
            frontier = nxt
        return self

    def node_of_go(self, go_pid):
        for node in self.nodes.values():
            if node.go == go_pid:
                return node
        return None

    def ancestors(self, pid):
        out = []
        cur = self.nodes.get(pid)
        while cur is not None and cur.father:
            cur = self.nodes.get(cur.father)
            if cur is not None:
                out.append(cur.pid)
        return out


def matrix_rows(m):
    """4x4 -> 16 个 float，按 C1 §5 的 m00..m33 顺序（m00=第 0 行第 0 列）。"""
    return [float(m[i, j]) for i in range(4) for j in range(4)]


def transform_point(m, p):
    """C1 §4：TransformPoint 语义 = R·p + t。"""
    v = np.asarray(p, dtype=np.float64)
    return m[:3, :3] @ v + m[:3, 3]