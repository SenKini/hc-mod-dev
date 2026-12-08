# -*- coding: utf-8 -*-
"""默认态施加（B2 脸型骨 + B3 表情通道）：把「默认角色」常量施加到头/脸快照。

输入一份快照（`--snapshot`）或一个头/脸包（现场 `hcr` 解包，`--bundle`），按两份常量表施加默认态，
输出施加后的快照 json（schema 与 `hcr.snapshot.build` 一致，多一个 `faceState` 报告块）：

① 脸型骨（B2）：对 `tools/data/face_shape_map.json` 的 `driven` 清单（`BoneName` 55 ∩ 非 uniform 组）
   逐骨把 `curve25` 采样到**默认态帧**。默认态帧不能统一取 0.5：25 帧里各骨各分量的中性位不同
   （实测 38 骨中性=f12、15 骨=f0、EarBase_ry 旋转=f12 而缩放=f0），盲取 f12 会把 EarUp 缩到 0.56
   （耳碎片）、ChinLow 偏移（下巴尖刺）。故按分量（pos/旋转矩阵/scl）做 **rest 锚定**：某分量在
   任一帧与 prefab rest 一致 ⇒ 默认取该帧值；否则保持 rest（默认态视觉基准=rest）。再设该骨
   **local TRS**、重解场景图
   世界矩阵（`M_world = M_father·M_local`），蒙皮随骨骼世界矩阵自动更新。json 无 `driven` 时退化为
   `bone_groups` 中「非 uniform 且骨名 ∈ 55 枚举」自算，并在报告注明 `drivenFrom`。
   map 文件缺失 → 跳过骨施加，报告 `shape=unmapped`。

② 表情（B3）：按 `tools/data/face_fbs.json` 默认 ptn（眼开 `def_op` / 嘴闭 `def_cl` / 眉 `def_op`）
   以 weight=100 把 `cf_O_face`（及 `cf_O_mayuge` 等）的 `m_Shapes` 顶点位置增量加到 rest 顶点。
   mod 该网格 deltas 全 0（表情死形）→ 通道「在场但无形变」，不施加位移，报告记 `deltasZero`。

施加只走 `snap_mod.build(state=...)` 这一个钩子，不改门禁判档（`hc_preview`/`preview_face` 不调它）。
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools.hcr import snapshot as snap_mod   # noqa: E402
from tools.hcr import scene                   # noqa: E402

DEFAULT_MAP = os.path.join(HERE, "data", "face_shape_map.json")
DEFAULT_FBS = os.path.join(HERE, "data", "face_fbs.json")
DEFAULT_PREFAB = "p_cf_jm_head_00"
CURVE_N = 25                                   # curve25：idx 0..24


# --------------------------------------------------------------------------- 欧拉 -> 四元数
def euler_deg_to_quat(rx, ry, rz):
    """Unity `Transform.rotation = Quaternion.Euler(x,y,z)`（ZXY 内蕴序，单位度）-> (x,y,z,w)。

    `Quaternion.Euler` 依次绕局部 Z、X、Y 右乘：`q = qY * qX * qZ`。
    """
    def axis(deg, ax):
        h = np.deg2rad(deg) * 0.5
        s, c = np.sin(h), np.cos(h)
        return np.array([s * ax[0], s * ax[1], s * ax[2], c])

    def mul(a, b):  # 四元数乘法 a·b（w 在末位，与 scene.quat_matrix 的 (x,y,z,w) 一致）
        ax, ay, az, aw = a
        bx, by, bz, bw = b
        return np.array([
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz])

    qx = axis(rx, (1.0, 0.0, 0.0))
    qy = axis(ry, (0.0, 1.0, 0.0))
    qz = axis(rz, (0.0, 0.0, 1.0))
    return mul(mul(qy, qx), qz)


def load_driven(map_path, graph):
    """-> (list[{bone,curve25}], drivenFrom, note)。map 不存在返回 None。"""
    if not map_path or not os.path.isfile(map_path):
        return None, None, "face_shape_map.json 缺失（%s）" % map_path
    doc = json.load(open(map_path, encoding="utf-8"))
    groups = doc.get("bone_groups") or []
    present = {n.name for n in graph.nodes.values() if n.name}
    driven = doc.get("driven")
    source = "json:driven"
    if not driven:
        # 退化自算：非 uniform 组的骨名 ∈ BoneName 55 枚举（此处枚举 = 全部 cf_J_* 且非 uniform）
        enum = {g["bone"] for g in groups if not g.get("uniform") and str(g.get("bone", "")).startswith("cf_J_")}
        driven = []
        for g in groups:
            if g.get("uniform") or g.get("bone") not in enum:
                continue
            kf = g.get("keyframes") or []
            if len(kf) == CURVE_N:
                driven.append({"bone": g["bone"], "curve25": kf})
        source = "self:bone_groups(非uniform∩cf_J)"
    out = []
    for d in driven:
        bone, curve = d.get("bone"), d.get("curve25")
        if not bone or not curve or len(curve) < 2 or bone not in present:
            continue
        out.append({"bone": bone, "curve25": curve})
    return out, source, None


# 默认表情态：眼组取 open（def_op）、嘴组取 close（def_cl）、眉组取 open（def_op）
DEFAULT_CTRL = (("eyes", "open"), ("mouth", "close"), ("eyebrow", "open"))


def load_expression(fbs_path):
    """-> {mesh_name: [(channel_name, weight01), ...]}，按默认 ptn（眼开 def_op / 嘴闭 def_cl / 眉 def_op）。

    通道按 `ptn_by_ctrl` 的默认索引在通道表里反查通道名（不靠名字 hint：
    `tooth.f00_def_cl`、`tang.f00_def_cl`、`namida_*.f00_def_op` 等同样要施加）。
    """
    if not fbs_path or not os.path.isfile(fbs_path):
        return {}
    doc = json.load(open(fbs_path, encoding="utf-8"))
    want = {}
    for mesh, blk in doc.items():
        if not isinstance(blk, dict):
            continue
        by_ctrl = blk.get("ptn_by_ctrl") or {}
        idx2name = {i: name for name, i in blk.items()
                    if isinstance(i, int) and isinstance(name, str) and name != "default_ptn"}
        seen, lst = set(), []
        for grp, state in DEFAULT_CTRL:
            i = (by_ctrl.get(grp) or {}).get(state)
            nm = idx2name.get(i) if i is not None else None
            if nm and nm not in seen:
                seen.add(nm)
                lst.append((nm, 1.0))
        if lst:
            want[mesh] = lst
    return want


# --------------------------------------------------------------------------- rest 锚定采样
TOL_POS, TOL_SCL, TOL_ROT_RAD = 2e-5, 2e-5, 2e-3


def decompose(m):
    """4x4 local -> (pos(3), R(3x3), scl(3))，R 列归一。"""
    m = np.asarray(m, dtype=np.float64)
    pos = m[:3, 3].copy()
    cols = m[:3, :3].copy()
    scl = np.linalg.norm(cols, axis=0)
    R = cols / np.where(scl == 0.0, 1.0, scl)
    return pos, R, scl


def rot_angle_between(A, B):
    c = (float(np.trace(A.T @ B)) - 1.0) / 2.0
    return float(np.arccos(max(-1.0, min(1.0, c))))


def sample_neutral(curve25, rest_local):
    """-> (matrix, note)：每分量取与 rest 一致的曲线帧值（锚定）；无锚分量保持 rest。

    游戏默认态 = prefab rest（视觉基准：游戏截图）；曲线 25 帧的中性位逐骨逐分量落在
    不同帧（实测 f0 或 f12），统一 0.5 采样会引入耳/眼/下巴假形变。
    """
    rp, RR, RS = decompose(rest_local)
    frames = []
    for fr in curve25:
        q = euler_deg_to_quat(*fr["rot"])
        frames.append((np.asarray(fr["pos"], float), scene.quat_matrix(q),
                       np.asarray(fr["scl"], float)))

    def anchor(vals, rest, cmp_, key):
        for i in range(len(vals)):
            if cmp_(vals[i], rest):
                return vals[i], i
        return rest, "rest"                      # 无锚分量：保持 rest（默认态=视觉基准）
    pi = anchor([f[0] for f in frames], rp, lambda a, b: np.abs(a - b).max() <= TOL_POS, "pos")
    ri = anchor([f[1] for f in frames], RR, lambda A, B: rot_angle_between(A, B) <= TOL_ROT_RAD, "rot")
    si = anchor([f[2] for f in frames], RS, lambda a, b: np.abs(a - b).max() <= TOL_SCL, "scl")
    m = np.eye(4)
    m[:3, :3] = ri[0] * si[0][None, :]
    m[:3, 3] = pi[0]
    note = ",".join("%s@%s" % (k, idx) for k, (_, idx) in zip(("pos", "rot", "scl"), (pi, ri, si)))
    return m, note


# --------------------------------------------------------------------------- 施加钩子
def make_state(bones, expr, report):
    """构造 `snap_mod.build(state=...)` 钩子：就地改骨 local TRS + 重解世界矩阵 + 加表情 deltas。"""

    def state(b, g, meshes, root):
        # 限定在 prefab 子树内（同名骨在多 prefab 变体里各有节点，只动本 prefab 那一份）
        scope = set()
        stack = [root]
        while stack:
            cur = stack.pop()
            scope.add(cur.pid)
            stack.extend(cur.children)
        # ① 骨 TRS：rest 锚定的默认态帧（实测默认态==rest；锚帧分布进报告）
        by_name = {}
        for pid in scope:
            n = g.nodes.get(pid)
            if n is not None and n.name:
                by_name.setdefault(n.name, n)
        applied, notes = [], {}
        for bd in bones:
            node = by_name.get(bd["bone"])
            if node is None:
                continue
            m, note = sample_neutral(bd["curve25"], node.local)
            node.local = m
            applied.append(bd["bone"])
            notes[bd["bone"]] = note
        if applied:
            g.resolve_all()
        report["bonesApplied"] = applied
        report["boneAnchors"] = notes

        # ② 表情 deltas（同名 Mesh 在 oo_base 里有多份拷贝，渲染用的未必第一份 -> 逐份施加非零 deltas）
        chan_report, delta_stats = [], {}
        for mesh_name, chans in expr.items():
            mds = [m for m in meshes.values() if m.name == mesh_name and m.positions is not None]
            if not mds:
                continue
            max_disp = 0.0
            # 该网格「可用形变」= m_Shapes 全部通道里非零 deltas 的顶点数（区分 oo_base 活 / hanabi 死）
            shape_data_verts = sum(1 for m in mds for c in (m.shapes or [])
                                   for fr in c.get("frames") or [] for d in fr.get("deltas") or []
                                   if any(abs(v) > 1e-9 for v in d))
            for md in mds:
                shapes = {c.get("name"): c for c in (md.shapes or [])}
                before = md.positions.copy()
                for name, w01 in chans:
                    ch = shapes.get(name)
                    if ch is None:
                        continue
                    applied = 0
                    for fr in ch.get("frames") or []:
                        for vi, d in zip(fr.get("indices") or [], fr.get("deltas") or []):
                            vec = np.asarray(d, dtype=np.float64) * w01
                            if np.any(np.abs(vec) > 1e-9) and vi < len(md.positions):
                                md.positions[vi] += vec
                                applied += 1
                    chan_report.append({"mesh": mesh_name, "channel": name,
                                        "weight": round(w01 * 100, 1), "deltaVerts": applied})
                if len(md.positions):
                    max_disp = max(max_disp, float(np.linalg.norm(md.positions - before, axis=1).max()))
            rows = [c for c in chan_report if c["mesh"] == mesh_name]
            delta_stats[mesh_name] = {
                "meshCopies": len(mds), "channels": len(chans),
                "appliedChannels": sum(1 for c in rows if c["deltaVerts"] > 0),
                # 默认态通道是否真带来位移（默认 = 睁眼闭嘴 = rest，故 0 属正常；看 shapeDataVerts 判活死）
                "defaultChannelsDispM": round(max_disp, 6),
                "shapeDataVerts": shape_data_verts,
                "allDeltasZero": shape_data_verts == 0,
                "shapeAlive": shape_data_verts > 0}
        report["channelsApplied"] = chan_report
        report["shapePerMesh"] = delta_stats

    return state


# --------------------------------------------------------------------------- 主流程
def build_applied(bundle_path, prefab, game, bones, expr, report):
    return snap_mod.build(bundle_path, prefab, game_root=game, state=make_state(bones, expr, report))


def _skinned(snap, mesh_name):
    for n in snap["nodes"]:
        r = n.get("renderer") or n.get("meshRenderer") or {}
        if r.get("sharedMesh") == mesh_name and r.get("skinnedVerticesWorld"):
            return np.asarray(r["skinnedVerticesWorld"], dtype=np.float64)
    return None


def main():
    ap = argparse.ArgumentParser(description="默认态施加（B2 脸型骨 + B3 表情）")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--bundle", help="头/脸 .unity3d（现场 hcr 解包后施加）")
    src.add_argument("--snapshot", help="已有快照 json（读 source.bundle 再解包施加）")
    ap.add_argument("--prefab", help="prefab 根名（默认取快照 source.prefab 或 %s）" % DEFAULT_PREFAB)
    ap.add_argument("--out", required=True, help="输出快照 json 路径")
    ap.add_argument("--map", default=DEFAULT_MAP, help="face_shape_map.json 路径")
    ap.add_argument("--fbs", default=DEFAULT_FBS, help="face_fbs.json 路径")
    ap.add_argument("--game", default=os.environ.get("HC_ROOT", r"D:\game_copy\HC"), help="游戏根")
    a = ap.parse_args()

    bundle_path, prefab = a.bundle, a.prefab
    if a.snapshot:
        snap = json.load(open(a.snapshot, encoding="utf-8"))
        bundle_path = (snap.get("source") or {}).get("bundle")
        prefab = prefab or (snap.get("source") or {}).get("prefab")
        if not bundle_path or not os.path.isfile(bundle_path):
            raise SystemExit("快照里没有可读的 source.bundle：%s" % bundle_path)
    prefab = prefab or DEFAULT_PREFAB

    report = {"prefab": prefab, "defaultNeutral": "rest-anchored", "weight": 100}
    bones, driven_from, note = load_driven(a.map, snap_mod.Bundle(bundle_path).graph)
    if bones is None:
        report["shape"] = "unmapped"
        report["shapeNote"] = note
        bones = []
    else:
        report["shape"] = "applied" if bones else "no_bone_in_hierarchy"
        report["drivenFrom"] = driven_from
        report["drivenCount"] = len(bones)

    expr = load_expression(a.fbs)
    report["exprChannels"] = {m: [c[0] for c in lst] for m, lst in expr.items()}

    out = build_applied(bundle_path, prefab, a.game, bones, expr, report)

    # 报告：顶点位移（rest vs 施加后）——只现场解一份 rest 快照对照
    rest_snap = snap_mod.build(bundle_path, prefab, game_root=a.game)
    disp = {}
    for m in expr:
        rest = _skinned(rest_snap, m)
        applied = _skinned(out, m)
        if rest is not None and applied is not None and rest.shape == applied.shape:
            norm = np.linalg.norm(applied - rest, axis=1)
            disp[m] = {"maxSkinnedDispM": round(float(norm.max()), 6),
                       "movedVerts": int((norm > 1e-5).sum())}
    report["skinnedDisp"] = disp

    out.setdefault("faceState", report)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False)
    _print(report, a.out)


def _print(report, out_path):
    notes = report.get("boneAnchors") or {}
    dist = {}
    unanchored = []
    for bone, note in notes.items():
        dist[note] = dist.get(note, 0) + 1
        if "rest" in note:
            unanchored.append(bone)
    print("FACE_STATE> shape=%s drivenFrom=%s bonesApplied=%d (rest-anchored, 位移 0)"
          % (report["shape"], report.get("drivenFrom", "-"), len(report.get("bonesApplied") or [])))
    print("  anchorDist:", json.dumps(dist, ensure_ascii=False))
    if unanchored:
        print("  unanchored(保持rest): %d 骨 %s" % (len(unanchored), unanchored[:8]))
    if report.get("shape") == "unmapped":
        print("  note: %s" % report.get("shapeNote"))
    print("  expr channels:", json.dumps(report.get("exprChannels"), ensure_ascii=False))
    for m, st in (report.get("shapePerMesh") or {}).items():
        print("  %-16s channels=%d applied=%d shapeAlive=%s shapeDataVerts=%d defaultChannelsDispM=%s"
              % (m, st["channels"], st["appliedChannels"], st["shapeAlive"],
                 st["shapeDataVerts"], st["defaultChannelsDispM"]))
    for m, dd in (report.get("skinnedDisp") or {}).items():
        print("  %-16s 蒙皮后位移 maxM=%s movedVerts=%d" % (m, dd["maxSkinnedDispM"], dd["movedVerts"]))
    print("FACE_STATE> 写出 %s" % out_path)


if __name__ == "__main__":
    main()
