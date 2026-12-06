# -*- coding: utf-8 -*-
"""Skeleton / linear-blend-skinning helper: pose the HC rig offline.

The path ids in body_skel.json cover every Transform in the bundle, so any bone name
(cf_s_*, cf_j_*, cf_s_sk_*) can be posed here and the same transform is then applied to
the body mesh and to the garment weights.

usage as a library:
    sk = Skeleton("work/geom/body_skel.json")
    sk.set_pose({"cf_s_shoulder01_L": (axis, deg), ...})
    Vp = sk.skin(weights, positions)
    sk.set_heel(height=0.05, angle=25, toe=15)     # HC 高跟鞋插件的摆脚语义
    Vp = sk.skin(weights, positions)

CLI: python tools/cloth_pose.py <skel.json> [--pose name] --list
     python tools/cloth_pose.py <skel.json> --heel 0.05,25,15
"""
import json
import math
import sys

import numpy as np

AXES = {"x": np.array([1.0, 0, 0]), "y": np.array([0, 1.0, 0]), "z": np.array([0, 0, 1.0])}


def quat_to_mat(q):
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def quat_mul(a, b):
    """Hamilton product, Unity (x, y, z, w) layout: a * b 先转 a 再转 b 的局部序。"""
    x1, y1, z1, w1 = a
    x2, y2, z2, w2 = b
    return np.array([
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
    ])


def axis_angle_mat(axis, deg):
    a = np.asarray(axis, dtype=np.float64)
    a = a / (np.linalg.norm(a) or 1.0)
    t = math.radians(deg)
    c, s = math.cos(t), math.sin(t)
    x, y, z = a
    return np.array([
        [c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
        [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
        [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)],
    ])


class Skeleton:
    def __init__(self, path, prefer_pids=None):
        d = json.load(open(path, encoding="utf-8"))
        self.path = path
        self.by_pid = {int(k): v for k, v in d["transforms"].items()}
        prefer = set(int(p) for p in (prefer_pids or []))
        self.name_pid = {}
        for pid, t in self.by_pid.items():
            nm = t["name"]
            if not nm or nm == "?":
                continue
            if nm not in self.name_pid or (pid in prefer and self.name_pid[nm] not in prefer):
                self.name_pid[nm] = pid
        self.rest_world = {}
        self.rest_rot = {}
        self.pose_rot = {}
        self.local_rot = {}      # pid -> 局部旋转覆盖（quat），高跟鞋语义用
        self.local_pos = {}      # pid -> 局部位置覆盖（vec3），高跟鞋语义用
        self.anchor_score = {}
        self.heel = None
        self._compute_rest()

    def merge(self, path, only_names=None):
        """Add another bundle's transforms (e.g. the clothes prefab skeleton) so that
        skirt bones (cf_s_sk_*) can be posed.  Only names not already known are taken."""
        d = json.load(open(path, encoding="utf-8"))
        other = {int(k): v for k, v in d["transforms"].items()}
        only = set(only_names) if only_names else None
        # keep entries whose name is wanted, plus all their ancestors
        keep = set()
        for pid, t in other.items():
            if only is None or t["name"] in only:
                cur = pid
                while cur is not None and cur in other and cur not in keep:
                    keep.add(cur)
                    cur = other[cur]["father"]
        remap = {}
        for pid in keep:
            new = pid
            while new in self.by_pid:
                new -= 2 ** 62
            remap[pid] = new
        added = 0
        for pid in keep:
            t = dict(other[pid])
            new = remap[pid]
            father = t["father"]
            t["father"] = remap.get(father, father)
            self.by_pid[new] = t
            nm = t["name"]
            if nm and nm != "?" and nm not in self.name_pid:
                self.name_pid[nm] = new
            added += 1
        self.rest_world = {}
        self.rest_rot = {}
        self.local_rot = {}
        self.local_pos = {}
        self.heel = None
        self._compute_rest()
        return added

    def pose_from_rest(self, posed_rot):
        pass

    def _world(self, pid, cache, stack=None):
        if pid in cache:
            return cache[pid]
        t = self.by_pid.get(pid)
        if t is None:
            cache[pid] = np.eye(4)
            return cache[pid]
        loc = np.eye(4)
        loc[:3, :3] = quat_to_mat(t["rot"]) @ np.diag(t["scl"])
        loc[:3, 3] = t["pos"]
        father = t["father"]
        if father is None or father not in self.by_pid:
            cache[pid] = loc
        else:
            cache[pid] = self._world(father, cache) @ loc
        return cache[pid]

    def _compute_rest(self):
        for pid in self.by_pid:
            self._world(pid, self.rest_world)
        for pid, m in self.rest_world.items():
            self.rest_rot[pid] = m[:3, :3].copy()

    # -- posing -------------------------------------------------------------
    def clear_pose(self):
        self.pose_rot = {}

    def set_anchors(self, pids):
        """pids of the bones a mesh is actually bound to.  Used to pick, among the many
        same-named Transform copies in a bundle, the one that drives those bones."""
        self.anchor_score = {}
        for pid in pids or []:
            cur, guard = pid, 0
            while cur is not None and guard < 64:
                self.anchor_score[cur] = self.anchor_score.get(cur, 0) + 1
                t = self.by_pid.get(cur)
                cur = t["father"] if t else None
                guard += 1

    def pid_for(self, bone):
        cands = [pid for pid, t in self.by_pid.items() if t["name"] == bone]
        if not cands:
            raise KeyError("bone not found: " + bone)
        if self.anchor_score:
            cands.sort(key=lambda p: -self.anchor_score.get(p, 0))
        return cands[0]

    def rotate(self, bone, axis, deg):
        pid = self.pid_for(bone)
        if isinstance(axis, str):
            axis = AXES[axis]
        R = axis_angle_mat(axis, deg)
        prev = self.pose_rot.get(pid, np.eye(3))
        self.pose_rot[pid] = R @ prev

    def set_pose(self, spec):
        """spec: {bone: (axis, deg)} or {bone: [(axis,deg), ...]}"""
        self.clear_pose()
        for bone, val in (spec or {}).items():
            if isinstance(val, tuple) and len(val) == 2 and not isinstance(val[0], (list, tuple)):
                self.rotate(bone, val[0], val[1])
            else:
                for ax, dg in val:
                    self.rotate(bone, ax, dg)

    def clear_heel(self):
        self.local_rot = {}
        self.local_pos = {}
        self.heel = None

    def set_heel(self, height=0.0, angle=0.0, toe=0.0):
        """HC 高跟鞋插件（src/HC_Heelz/HeelsController.cs）的摆脚语义，逐字照抄：

            cf_n_height.localPosition.y       = height            # 绝对值覆盖，x/z 保留
            cf_j_foot_L/R.localRotation       = base * Euler(angle, 0, 0)
            cf_j_toes_L/R.localRotation       = base * Euler(toe, 0, 0)

        `base` 是静置态（rest）的局部旋转。注意这是**局部后乘**，与 `set_pose`
        的"绕骨点在世界空间追加旋转"不是同一件事：脚骨带缩放、父骨有旋转时两者
        结果不同，所以这里写局部量、由 `posed_world` 正向算出世界矩阵。
        """
        self.clear_heel()
        self.heel = {"height": float(height), "angle": float(angle), "toe": float(toe)}

        def euler_x(deg):
            t = math.radians(float(deg))
            return np.array([math.sin(t / 2.0), 0.0, 0.0, math.cos(t / 2.0)])

        hb = self.pid_for("cf_n_height")
        t = self.by_pid[hb]
        base = np.array(t["pos"], dtype=np.float64)
        self.local_pos[hb] = np.array([base[0], float(height), base[2]])
        for bone, deg in (("cf_j_foot_L", angle), ("cf_j_foot_R", angle),
                          ("cf_j_toes_L", toe), ("cf_j_toes_R", toe)):
            pid = self.pid_for(bone)
            if abs(float(deg)) > 0.01:
                self.local_rot[pid] = quat_mul(np.array(self.by_pid[pid]["rot"], np.float64),
                                               euler_x(deg))
        return self.heel

    def posed_world(self):
        """World matrices with the pose applied.  A bone's extra rotation is applied
        about its own head in world space, and inherited by its children."""
        cache = {}

        def w(pid, depth=0):
            if pid in cache:
                return cache[pid]
            t = self.by_pid.get(pid)
            if t is None:
                cache[pid] = np.eye(4)
                return cache[pid]
            loc = np.eye(4)
            loc[:3, :3] = quat_to_mat(self.local_rot.get(pid, t["rot"])) @ np.diag(t["scl"])
            loc[:3, 3] = self.local_pos.get(pid, t["pos"])
            father = t["father"]
            base = (w(father, depth + 1) @ loc) if (father is not None and father in self.by_pid) else loc
            R = self.pose_rot.get(pid)
            if R is not None:
                head = self.rest_world[pid][:3, 3]
                T = np.eye(4)
                T[:3, 3] = head
                Ti = np.eye(4)
                Ti[:3, 3] = -head
                Rm = np.eye(4)
                Rm[:3, :3] = R
                base = T @ Rm @ Ti @ base
            cache[pid] = base
            return base

        for pid in self.by_pid:
            w(pid)
        return cache

    # -- skinning -----------------------------------------------------------
    def skin_matrices(self, bone_names, posed=None):
        posed = posed or self.posed_world()
        out = []
        for nm in bone_names:
            pid = self.name_pid.get(nm)
            if pid is None:
                out.append(None)
                continue
            out.append(posed[pid] @ np.linalg.inv(self.rest_world[pid]))
        return out

    def skin_indexed(self, V, W, I, bones, posed=None):
        """Game-style skinning: W,(n,4) weights; I,(n,4) indices into `bones`."""
        M = self.skin_matrices(bones, posed)
        nb = len(bones)
        Mm = np.tile(np.eye(4), (nb + 1, 1, 1))
        for k in range(nb):
            if M[k] is not None:
                Mm[k] = M[k]
        Ii = np.asarray(I, dtype=np.int64).copy()
        Ii[(Ii < 0) | (Ii >= nb)] = nb
        Vh = np.concatenate([np.asarray(V, float), np.ones((len(V), 1))], axis=1)
        acc = np.zeros((len(V), 4))
        tot = np.zeros(len(V))
        for k in range(W.shape[1]):
            w = np.asarray(W[:, k], float)
            sel = w > 1e-6
            if not np.any(sel):
                continue
            mat = Mm[Ii[sel, k]]
            pts = np.einsum("ni,nij->nj", Vh[sel], mat.transpose(0, 2, 1))
            acc[sel] += pts * w[sel, None]
            tot[sel] += w[sel]
        bad = tot < 1e-6
        if np.any(bad):
            acc[bad] = Vh[bad]
        return acc[:, :3] / np.where(tot < 1e-6, 1.0, tot)[:, None]

    def skin_named(self, V, weights4, posed=None):
        """weights4: list of [ [w, boneName], ... ] per vertex (as in fit json)."""
        names = sorted({nm for ws in weights4 for _, nm in ws if nm})
        idx = {nm: i for i, nm in enumerate(names)}
        W = np.zeros((len(weights4), 4))
        I = np.zeros((len(weights4), 4), dtype=np.int64)
        for v, ws in enumerate(weights4):
            for k, (w, nm) in enumerate(ws[:4]):
                W[v, k] = float(w)
                I[v, k] = idx.get(nm, -1)
        return self.skin_indexed(V, W, I, names, posed)


POSE_PRESETS = {
    "tpose": {},
    "apose": {
        "cf_j_shoulder_L": ("z", 12), "cf_j_shoulder_R": ("z", -12),
        "cf_j_arm00_L": ("z", 28), "cf_j_arm00_R": ("z", -28),
    },
    "arms_fwd": {
        "cf_j_arm00_L": ("y", 45), "cf_j_arm00_R": ("y", -45),
        "cf_j_forearm01_L": ("y", 25), "cf_j_forearm01_R": ("y", -25),
    },
    "arms_up": {
        "cf_j_arm00_L": ("z", -70), "cf_j_arm00_R": ("z", 70),
        "cf_j_forearm01_L": ("z", -20), "cf_j_forearm01_R": ("z", 20),
    },
    "bend_fwd": {
        "cf_j_spine01": ("x", 20), "cf_j_spine02": ("x", 14), "cf_j_neck": ("x", -12),
        "cf_j_arm00_L": ("z", 30), "cf_j_arm00_R": ("z", -30),
    },
    "bend_side": {
        "cf_j_spine01": ("z", 16), "cf_j_spine02": ("z", 12),
    },
    "twist": {
        "cf_j_waist01": ("y", 28), "cf_j_spine02": ("y", 16),
    },
    "legs_split": {
        "cf_j_thigh00_L": ("z", -24), "cf_j_thigh00_R": ("z", 24),
        "cf_j_leg01_L": ("x", 20), "cf_j_leg01_R": ("x", -20),
    },
    "sit": {
        "cf_j_thigh00_L": ("x", 85), "cf_j_thigh00_R": ("x", 85),
        "cf_j_leg01_L": ("x", -85), "cf_j_leg01_R": ("x", -85),
        "cf_j_spine01": ("x", 6),
    },
    "walk": {
        "cf_j_thigh00_L": ("x", 30), "cf_j_thigh00_R": ("x", -26),
        "cf_j_leg01_L": ("x", -24), "cf_j_leg01_R": ("x", 8),
        "cf_j_arm00_L": ("y", 22), "cf_j_arm00_R": ("y", -16),
        "cf_j_spine02": ("y", 6),
    },
    "crouch": {
        "cf_j_thigh00_L": ("x", 60), "cf_j_thigh00_R": ("x", 60),
        "cf_j_leg01_L": ("x", -95), "cf_j_leg01_R": ("x", -95),
        "cf_j_spine01": ("x", 22),
    },
}


if __name__ == "__main__":
    sk = Skeleton(sys.argv[1])
    skel_doc = json.load(open(sys.argv[1], encoding="utf-8"))
    if skel_doc.get("bone_pid"):
        sk.set_anchors(skel_doc["bone_pid"])
    if "--list" in sys.argv:
        print("bones (%d transforms, %d named):" % (len(sk.by_pid), len(sk.name_pid)))
        for nm in sorted(sk.name_pid)[:200]:
            print("  ", nm)
    if "--pose" in sys.argv:
        name = sys.argv[sys.argv.index("--pose") + 1]
        sk.set_pose(POSE_PRESETS[name])
        W = sk.posed_world()
        for probe in ("cf_s_thigh02_L", "cf_s_leg02_L", "cf_s_spine03", "cf_s_hand_L"):
            pid = sk.pid_for(probe) if probe in sk.name_pid else None
            if pid is None:
                continue
            print("POSE %-9s %-14s head rest %s -> posed %s" % (
                name, probe,
                np.round(sk.rest_world[pid][:3, 3], 4), np.round(W[pid][:3, 3], 4)))
    if "--heel" in sys.argv:
        spec = sys.argv[sys.argv.index("--heel") + 1]
        h, a, t = [float(v) for v in spec.split(",")]
        sk.set_heel(h, a, t)
        W = sk.posed_world()
        print("HEEL> height %.4f m angle %.2f deg toe %.2f deg" % (h, a, t))
        for probe in ("cf_n_height", "cf_j_foot_L", "cf_j_toes_L", "cf_j_head"):
            if probe not in sk.name_pid:
                continue
            pid = sk.pid_for(probe)
            print("HEEL %-13s head rest %s -> posed %s" % (
                probe, np.round(sk.rest_world[pid][:3, 3], 4), np.round(W[pid][:3, 3], 4)))
    if "--skin-test" in sys.argv:
        npz = sys.argv[sys.argv.index("--skin-test") + 1]
        d = np.load(npz, allow_pickle=True)
        V = d["positions"].astype(float)
        Wt = d["weights"].astype(float)
        I = d["bone_indices"].astype(int)
        names = sk.raw_bones if hasattr(sk, "raw_bones") else None
        print("SKIN> bones needed from caller")
