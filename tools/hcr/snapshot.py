# -*- coding: utf-8 -*-
"""离线快照：把一个 AB 包里的 prefab 展开成与 C1 §5 同 schema 的 JSON。

四个数据块：
  scene     —— Transform 层级 + 节点世界矩阵（`M_world = M_father · M_local`）
  skinning  —— 每个 SMR 的骨骼顺序 / 世界矩阵 / bindpose / 蒙皮后顶点
  material  —— Renderer -> Material -> 贴图
  visibility—— activeSelf / activeInHierarchy / Renderer.enabled / 静态可见性判定

拿不到的一律 `null` + `UNKNOWN`，不写近似值。
"""
import datetime
import os

import numpy as np

from . import material, mesh, scene

SCHEMA_VERSION = 1
UNKNOWN = []


def _mat16(m):
    return [float(m[i, j]) for i in range(4) for j in range(4)]


def ppid(ref):
    if not ref:
        return 0
    return int(ref.get("m_PathID", 0) or 0)


def node_path(g, pid):
    node = g.nodes.get(pid)
    if node is None:
        return None
    names = []
    cur = node
    while cur is not None:
        names.append(cur.name or "?")
        cur = g.nodes.get(cur.father) if cur.father else None
    return "/".join(reversed(names))


def component_types(objs, go_pid, g):
    names = []
    for pid in g.go_components.get(go_pid, []):
        obj = objs.get(pid)
        if obj is not None:
            names.append(obj.type.name)
    return names


class Bundle(object):
    def __init__(self, path):
        import UnityPy
        self.path = path
        self.env = UnityPy.load(path)
        self.objs = {o.path_id: o for o in self.env.objects}
        self.containers = material.container_map(self.env)
        self.graph = scene.SceneGraph.build(self.objs)
        self._meshes = None

    def meshes(self):
        if self._meshes is None:
            _objs, self._meshes = mesh.mesh_index(self.env)
            self._meshes = {m.pid: m for m in self._meshes}
        return self._meshes

    def prefab_roots(self, name):
        hits = []
        for o in self.env.objects:
            if o.type.name != "GameObject":
                continue
            if o.read_typetree().get("m_Name") != name:
                continue
            node = self.graph.node_of_go(o.path_id)
            if node is not None:
                hits.append(node)
        return hits


def renderer_world(b, tree):
    """Renderer 所在 Transform 的世界矩阵。

    `m_BindPose` 是 mesh 局部空间的绑定矩阵，与骨骼世界矩阵正好差渲染器自身这一级。
    """
    node = b.graph.node_of_go(ppid(tree.get("m_GameObject")))
    return node.world if node is not None else np.eye(4)


def skin_matrices(bone_nodes, bindposes, world):
    """蒙皮矩阵 = `boneWorld · bindpose`。

    `m_BindPose` 已是世界空间 inverse-bind（`[Rᵀ | −Rᵀt]`），与骨骼世界矩阵只差骨骼自身：
    静止位形下乘积 = 单位阵（实测 co_top / bo_hair / ao_head 全部 SMR 残差 ≤ 1.8e-4，
    见 selftest `skinning.bindpose_x_rest`）。不需要补渲染器矩阵。
    """
    out = []
    for i, node in enumerate(bone_nodes):
        if node is None or i >= len(bindposes):
            out.append(None)
            continue
        out.append(world[node.pid] @ bindposes[i])
    return out


def skin_vertices(md, matrices, weights, boneidx):
    """LBS：Σ w·(bindpose⁻¹·boneWorld)·p，p 取 mesh 局部坐标。"""
    acc = np.zeros((md.vcount, 3))
    for k in range(weights.shape[1]):
        w = weights[:, k]
        sel = w > 1e-6
        if not np.any(sel):
            continue
        idx = boneidx[sel, k]
        for m_i in np.unique(idx):
            if m_i < 0 or m_i >= len(matrices) or matrices[m_i] is None:
                return None
            rows = np.zeros_like(sel)
            rows[np.where(sel)[0]] = (idx == m_i)
            M = matrices[m_i]
            acc[rows] += (md.positions[rows] @ M[:3, :3].T + M[:3, 3]) * w[rows][:, None]
    return acc


def _visibility(objs, g, scope):
    """包里的可见性：GO 的 `m_IsActive`、按层级合成、`m_Layer`（GO 读不到一律 `None`）。"""
    self_active, layers = {}, {}
    for node in scope:
        go = objs.get(node.go) if node.go else None
        tree = go.read_typetree() if go is not None else {}
        self_active[node.pid] = None if go is None else bool(tree.get("m_IsActive", True))
        layers[node.pid] = None if go is None else int(tree.get("m_Layer", 0) or 0)
    hierarchy = {}
    for node in sorted(scope, key=lambda n: (node_path(g, n.pid) or "").count("/")):
        parent = hierarchy.get(node.father, True) if node.father else True
        own = self_active.get(node.pid)
        hierarchy[node.pid] = (parent is not False) and (own is not False)
    return self_active, hierarchy, layers


def build(bundle_path, prefab, game_root=None, static=True, state=None):
    UNKNOWN.clear()
    b = Bundle(bundle_path)
    objs, g = b.objs, b.graph
    meshes = b.meshes()
    roots = b.prefab_roots(prefab)
    if not roots:
        raise SystemExit("bundle 里没有名为 %s 的 GameObject" % prefab)
    if state is not None:
        state(b, g, meshes, roots[0])
    root = roots[0]
    scope = []
    stack = [root]
    while stack:
        cur = stack.pop()
        scope.append(cur)
        stack.extend(cur.children)

    nodes_out, materials_out, textures_out = [], [], []
    self_active, hierarchy_active, layers = _visibility(objs, g, scope)
    for node in sorted(scope, key=lambda n: node_path(g, n.pid)):
        comps = component_types(objs, node.go, g)
        rend = _renderer_of(objs, g, node)
        entry = {
            "path": node_path(g, node.pid),
            "activeSelf": self_active[node.pid],
            "activeInHierarchy": hierarchy_active[node.pid],
            "parentPath": node_path(g, node.father) if node.father else None,
            "localToWorld": _mat16(node.world),
            "layer": layers[node.pid],
            "components": comps,
            "renderer": None,
            "meshRenderer": None,
            "meshFilter": None,
        }
        if rend is not None:
            t = rend.read_typetree()
            mats = material.renderer_info(t, objs, b.containers)
            _collect_materials(mats, materials_out, textures_out)
            if rend.type.name == "SkinnedMeshRenderer":
                entry["renderer"] = _renderer_block(b, g, t, rend, mats, meshes)
            else:
                entry["meshRenderer"] = _renderer_block(b, g, t, rend, mats, meshes)
                entry["meshFilter"] = _mesh_filter_block(b, g, t, objs, meshes)
        nodes_out.append(entry)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "capturedAt": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "game": {"name": None, "version": None, "unity": None, "il2cpp": None},
        "screenshotPath": None,
        "captureBackend": "offline-kernel",
        "source": {"bundle": os.path.abspath(bundle_path), "prefab": prefab, "pos": "rest"},
        "camera": None,
        "nodes": nodes_out,
        "materials": materials_out,
        "textures": textures_out,
        "render": None,
        "unknown": list(UNKNOWN),
    }


def _renderer_of(objs, g, node):
    for pid in g.go_components.get(node.go, []):
        obj = objs.get(pid)
        if obj is not None and obj.type.name in ("SkinnedMeshRenderer", "MeshRenderer"):
            return obj
    return None


def _collect_materials(mats, materials_out, textures_out):
    for mi in mats:
        materials_out.append({
            "name": mi.get("material"),
            "shaderName": mi.get("shader"),
            "shaderKeywords": [],
            "renderQueue": mi.get("renderQueue"),
            "enabledKeywords": [],
            "properties": {
                "texenv": {k: (v or {}).get("texture") for k, v in (mi.get("textures") or {}).items()},
                "floats": mi.get("floats") or {},
                "colors": mi.get("colors") or {},
            },
            "propertySourceIsOffline": True,
        })
        for prop, td in (mi.get("textures") or {}).items():
            if not td.get("texture") or str(td.get("texture")).startswith("<"):
                continue
            textures_out.append({
                "materialName": mi.get("material"),
                "property": prop,
                "name": td.get("texture"),
                "width": td.get("width"),
                "height": td.get("height"),
                "format": td.get("format"),
                "mipmapCount": td.get("mip_count"),
                "anisoLevel": None,
                "wrapMode": None,
                "filterMode": None,
                "isReadable": None,
                "graphicsFormat": None,
            })


def _find_component(objs, g, node, type_name):
    for pid in g.go_components.get(node.go, []):
        obj = objs.get(pid)
        if obj is not None and obj.type.name == type_name:
            return obj
    return None


def _mesh_filter_block(b, g, renderer_tree, objs, meshes):
    node = g.node_of_go(ppid(renderer_tree.get("m_GameObject")))
    mf = _find_component(objs, g, node, "MeshFilter") if node else None
    if mf is None:
        return None
    t = mf.read_typetree()
    mid = ppid(t.get("m_Mesh"))
    md = meshes.get(mid)
    return {
        "sharedMesh": md.name if md else None,
        "vertexCount": md.vcount if md else None,
        "bindposeCount": 0,
        "boneNameHashes": [],
    }


def _renderer_block(b, g, t, rend, mats, meshes):
    objs = b.objs
    mid = ppid(t.get("m_Mesh"))
    md = meshes.get(mid)
    rinfo = {
        "type": rend.type.name,
        "enabled": bool(t.get("m_Enabled")),
        "isVisible": None,
        "sharedMaterialNames": [m.get("material") for m in mats],
        "sortingOrder": int(t.get("m_SortingOrder") or 0),
        "bounds": None,
        "localBounds": None,
        "bakeMeshVertexCount": md.vcount if md else None,
        "bakeMeshBounds": None,
        "boneCount": len(t.get("m_Bones") or []),
        "bonePaths": [],
        "boneLocalToWorld": [],
        "sharedMesh": md.name if md else None,
        "verticesLocal": None,
        "skinnedVerticesWorld": None,
        "bindposeCount": None,
        "bindposeLayout": "bindpose_R_boneWorld",
        "boneNameHashes": [],
        "rootBonePath": None,
        "visibility": {
            "enabled": bool(t.get("m_Enabled")),
            "staticVisible": bool(t.get("m_Enabled")),
            "cullResult": None,
        },
    }
    if md is None or mid not in objs:
        UNKNOWN.append({"field": "renderer.sharedMesh", "path": t.get("m_Name"),
                        "reason": "SMR 的 m_Mesh 在包内找不到"})
        return rinfo
    tree = objs[mid].read_typetree()
    bp = mesh.bindposes(tree)
    rinfo["bindposeCount"] = int(len(bp))
    rinfo["shapes"] = md.shapes if md is not None else []
    bone_nodes = []
    for ref in t.get("m_Bones") or []:
        pid = ppid(ref)
        bo = objs.get(pid)
        gon = ppid(bo.read_typetree().get("m_GameObject")) if bo is not None else 0
        bone_nodes.append(g.node_of_go(gon))
    rinfo["bonePaths"] = [node_path(g, n.pid) if n else None for n in bone_nodes]
    rinfo["boneNames"] = [p.rsplit("/", 1)[-1] for p in rinfo["bonePaths"] if p]
    rinfo["boneLocalToWorld"] = [_mat16(n.world) if n else None for n in bone_nodes]
    rb = objs.get(ppid(t.get("m_RootBone")))
    if rb is not None:
        rn = g.node_of_go(ppid(rb.read_typetree().get("m_GameObject")))
        rinfo["rootBonePath"] = node_path(g, rn.pid) if rn else None
    if md.positions is not None:
        rinfo["verticesLocal"] = np.round(md.positions, 6).tolist()
    if not mesh.skin_ready(md):
        UNKNOWN.append({"field": "renderer.skinnedVerticesWorld", "path": t.get("m_Name"),
                        "reason": "网格没有 blendWeights/blendIndices（非蒙皮网格）"})
        return rinfo
    wratio = mesh.weight_ok(md.weights)
    if wratio < 0.99:
        UNKNOWN.append({"field": "renderer.skinnedVerticesWorld", "path": t.get("m_Name"),
                        "reason": "权重和∈[0.999,1.001] 的顶点占比 %.4f < 0.99" % wratio})
        return rinfo
    world = {n.pid: n.world for n in g.nodes.values()}
    mats_skin = skin_matrices(bone_nodes, bp, world)
    if any(m is None for m in mats_skin):
        UNKNOWN.append({"field": "renderer.skinnedVerticesWorld", "path": t.get("m_Name"),
                        "reason": "骨骼引用不全或 bindpose 不足"})
        return rinfo
    sv = skin_vertices_rendered(md, mats_skin)
    if sv is None:
        UNKNOWN.append({"field": "renderer.skinnedVerticesWorld", "path": t.get("m_Name"),
                        "reason": "蒙皮矩阵缺失"})
        return rinfo
    rinfo["skinnedVerticesWorld"] = np.round(sv, 6).tolist()
    mn, mx = sv.min(axis=0), sv.max(axis=0)
    rinfo["bakeMeshBounds"] = {"center": ((mn + mx) / 2).tolist(), "size": (mx - mn).tolist()}
    return rinfo


def skin_vertices_rendered(md, matrices):
    """LBS：网格顶点本来就是世界坐标（手工摆的常参式服装），直接 Σ w·M·p。"""
    acc = np.zeros((md.vcount, 3))
    W, I = md.weights, md.boneidx
    for k in range(W.shape[1]):
        sel = W[:, k] > 1e-6
        if not np.any(sel):
            continue
        idx = I[sel, k]
        rows_all = np.where(sel)[0]
        for m_i in np.unique(idx):
            if m_i < 0 or m_i >= len(matrices):
                return None
            M = matrices[m_i]
            rows = rows_all[idx == m_i]
            acc[rows] += (md.positions[rows] @ M[:3, :3].T + M[:3, 3]) * W[rows, k][:, None]
    return acc