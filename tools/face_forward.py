# -*- coding: utf-8 -*-
"""Offline forward model of HC's face-shape pipeline.

    shapeValueFace[51] -> cf_anmShapeHead_00 (25 absolute TRS samples per bone block)
                       -> 42 cf_J_* local TRS -> skinning of cf_O_face

Everything here is reproducible from data already on disk; `--validate` replays the
in-game slider probe (out/hc/shape/shape_probe.txt) and reports the per-bone error,
which is the only thing that licenses this model to stand in for the game.

Inputs (defaults):
    out/hc/shape/anm_head_decode.json      92 blocks, recs = [flag, slot, pos3, rot3, scl3]
    out/scratch/fitbase/table_slider_map.json   slider -> [(bone, block, moved channels)]
    out/hc/game/head/bones.json            110 bones: parent / localPosition / localRotation / localScale
    out/scratch/fitbase/stock_skin.npz     V T UV bone_names bindposes widx wval
    out/hc/shape/shape_base.txt            the default character's 51 slider values
"""
import argparse
import json
import os
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHAN = ["pos_x", "pos_y", "pos_z", "rot_x", "rot_y", "rot_z", "scl_x", "scl_y", "scl_z"]


def p(*a):
    return os.path.join(ROOT, *a)


def euler_to_quat_deg(e, order="zxy"):
    """Unity Quaternion.Euler (degrees). e shape (...,3). Returns (...,4) xyzw."""
    e = np.asarray(e, dtype=np.float64) * (np.pi / 180.0)
    x, y, z = e[..., 0], e[..., 1], e[..., 2]
    cx, sx = np.cos(x * .5), np.sin(x * .5)
    cy, sy = np.cos(y * .5), np.sin(y * .5)
    cz, sz = np.cos(z * .5), np.sin(z * .5)
    if order == "zxy":          # Unity's documented Euler order
        qx = sx * cy * cz + cx * sy * sz
        qy = cx * sy * cz - sx * cy * sz
        qz = cx * cy * sz - sx * sy * cz
        qw = cx * cy * cz + sx * sy * sz
    elif order == "xyz":
        qx = sx * cy * cz - cx * sy * sz
        qy = cx * sy * cz + sx * cy * sz
        qz = cx * cy * sz - sx * sy * cz
        qw = cx * cy * cz + sx * sy * sz
    elif order == "yxz":
        qx = sx * cy * cz - cx * sy * sz
        qy = cx * sy * cz + sx * cy * sz
        qz = cx * cy * sz + sx * sy * cz
        qw = cx * cy * cz - sx * sy * sz
    else:
        raise ValueError(order)
    q = np.stack([qx, qy, qz, qw], axis=-1)
    return q / np.linalg.norm(q, axis=-1, keepdims=True)


def quat_to_mat(q):
    q = np.asarray(q, dtype=np.float64)
    x, y, z, w = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    m = np.empty(q.shape[:-1] + (3, 3))
    m[..., 0, 0] = 1 - 2 * (y * y + z * z); m[..., 0, 1] = 2 * (x * y - z * w); m[..., 0, 2] = 2 * (x * z + y * w)
    m[..., 1, 0] = 2 * (x * y + z * w); m[..., 1, 1] = 1 - 2 * (x * x + z * z); m[..., 1, 2] = 2 * (y * z - x * w)
    m[..., 2, 0] = 2 * (x * z - y * w); m[..., 2, 1] = 2 * (y * z + x * w); m[..., 2, 2] = 1 - 2 * (x * x + y * y)
    return m


def local_mat(pos, quat, scl):
    m = np.eye(4)
    m[:3, :3] = quat_to_mat(quat) * np.asarray(scl)[None, :]
    m[:3, 3] = pos
    return m


class FaceModel:
    def __init__(self, table=None, smap=None, bones=None, skin=None, base=None, order="zxy"):
        self.table = json.load(open(table or p("out/hc/shape/anm_head_decode.json"), encoding="utf-8"))
        self.smap = json.load(open(smap or p("out/scratch/fitbase/table_slider_map.json"), encoding="utf-8"))["slider_map"]
        bj = json.load(open(bones or p("out/hc/game/head/bones.json"), encoding="utf-8"))
        self.bones = bj["bones"]
        self.rest_world = bj.get("rest_world", {})
        sk = np.load(skin or p("out/scratch/fitbase/stock_skin.npz"), allow_pickle=True)
        self.V = sk["V"].astype(np.float64) * 1000.0          # mm
        self.T = sk["T"]
        self.UV = sk["UV"]
        self.bone_names = [str(b) for b in sk["bone_names"]]
        self.bindposes = sk["bindposes"].astype(np.float64)
        self.widx = sk["widx"]
        self.wval = sk["wval"].astype(np.float64)
        self.order = order
        self.base = self._read_base(base) if base else self._read_base(p("out/hc/shape/shape_base.txt"))
        self.root_fix = None

        # block lookup + channel -> slider assignment, derived per COMPONENT from the probe
        # (the grouped "rot" in table_slider_map hides which euler axis a slider writes).
        self.block_of = {b["bone"]: b for b in self.table}
        self.probe_steps, self.probe_orig = self._read_probe(p("out/hc/shape/shape_probe.txt"))
        self.chan_slider, self.conflicts = self._assign_channels()
        self.driven_bones = sorted({b for b, _ in self.chan_slider})
        # hierarchy order (parents first)
        self.order_names = self._topo()

    @staticmethod
    def _read_probe(path):
        steps, cur, orig = [], None, None
        for ln in open(path, encoding="utf-8"):
            t = ln.split()
            if not t:
                continue
            if t[0] == "orig":
                orig = np.array([float(x) for x in t[1].split(",")])
            elif t[0] == "step":
                cur = {"slider": int(t[1]), "value": float(t[2]), "bones": {}}
                steps.append(cur)
            elif t[0] == "b" and cur is not None:
                cur["bones"][t[2]] = (np.array([float(x) for x in t[4].split(",")]),
                                    np.array([float(x) for x in t[5].split(",")]),
                                    np.array([float(x) for x in t[6].split(",")]))
        return steps, orig

    @staticmethod
    def quat_to_euler_deg(q, order="zxy"):
        """Inverse of euler_to_quat_deg for the Unity ZXY convention."""
        q = np.asarray(q, dtype=np.float64)
        x, y, z, w = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
        # Unity ZXY: build rotation matrix then extract
        m = quat_to_mat(q)
        # for ZXY (R = Ry * Rx * Rz):  m[1,2] = -sin(x) ...
        sx = -m[..., 1, 2]
        sx = np.clip(sx, -1, 1)
        ex = np.arcsin(sx)
        ey = np.arctan2(m[..., 0, 2], m[..., 2, 2])
        ez = np.arctan2(m[..., 1, 0], m[..., 1, 1])
        return np.stack([ex, ey, ez], axis=-1) * (180.0 / np.pi)

    def _assign_channels(self):
        by = {}
        for st in self.probe_steps:
            for name, (pos, quat, scl) in st["bones"].items():
                eul = self.quat_to_euler_deg(quat, self.order)
                rec = by.setdefault((st["slider"], name), {"pos": [], "rot": [], "scl": []})
                rec["pos"].append(pos); rec["rot"].append(eul); rec["scl"].append(scl)
        chan_slider, conflicts = {}, {}
        for (k, name), rec in sorted(by.items()):
            arr = np.concatenate([np.array(rec["pos"]), np.array(rec["rot"]), np.array(rec["scl"])], axis=1)
            span = arr.max(0) - arr.min(0)
            for ci, ch in enumerate(CHAN):
                if span[ci] <= (1e-6 if ci < 3 else (1e-3 if ci < 6 else 1e-5)):
                    continue
                key = (name, ch)
                if key in chan_slider and chan_slider[key] != k:
                    conflicts.setdefault(key, set()).add(chan_slider[key]); conflicts[key].add(k)
                chan_slider[key] = k
        return chan_slider, conflicts

    @staticmethod
    def _read_base(path):
        for ln in open(path, encoding="utf-8"):
            if ln.startswith("shape_values"):
                return np.array([float(x) for x in ln.split(None, 1)[1].strip().split(",")])
        raise ValueError("no shape_values in " + path)

    def _topo(self):
        names = list(self.bones)
        done, out = set(), []
        while len(out) < len(names):
            prog = False
            for n in names:
                if n in done:
                    continue
                par = self.bones[n]["parent"]
                if par not in self.bones or par in done:
                    out.append(n); done.add(n); prog = True
            if not prog:
                out += [n for n in names if n not in done]
                break
        return out

    def samples(self, bone):
        b = self.block_of[bone]
        a = np.array([r[2] + r[3] + r[4] for r in b["recs"]], dtype=np.float64)  # (25,9)
        return a

    @staticmethod
    def _unwrap_deg(a):
        """Make a 25-sample euler track continuous (the table stores angles in [0,360))."""
        a = np.array(a, dtype=np.float64)
        out = a.copy()
        for i in range(1, len(a)):
            d = out[i] - out[i - 1]
            out[i] -= 360.0 * np.round(d / 360.0)
        return out

    def bone_locals(self, v):
        """Return {bone: (pos3, quat4, scl3)} for every bone, driven ones sampled at v.

        pos/scl interpolate the raw samples linearly; rot interpolates each *driven* euler
        component on an unwrapped track (undriven components stay at the rest euler), which
        is what the in-game probe shows the engine doing.
        """
        v = np.asarray(v, dtype=np.float64)
        loc = {}
        for n, b in self.bones.items():
            loc[n] = [np.array(b["localPosition"], dtype=np.float64),
                      np.array(b["localRotation"], dtype=np.float64),
                      np.array(b["localScale"], dtype=np.float64)]
        per_bone = {}
        for (bone, ch), k in self.chan_slider.items():
            per_bone.setdefault(bone, {})[ch] = k
        for bone, chs in per_bone.items():
            if bone not in self.bones:
                continue
            S = self.samples(bone)                       # (25,9)
            pos = loc[bone][0].copy(); scl = loc[bone][2].copy()
            rest_eul = self.quat_to_euler_deg(loc[bone][1], self.order)
            eul = rest_eul.copy()
            has_rot = False
            for ch, k in chs.items():
                ci = CHAN.index(ch)
                t = float(v[k]) * (len(S) - 1)
                i0 = int(np.floor(t)); i1 = min(i0 + 1, len(S) - 1); f = t - i0
                if ci < 3:
                    pos[ci] = S[i0, ci] * (1 - f) + S[i1, ci] * f
                elif ci < 6:
                    tr = self._unwrap_deg(S[:, ci])
                    eul[ci - 3] = tr[i0] * (1 - f) + tr[i1] * f
                    has_rot = True
                else:
                    scl[ci - 6] = S[i0, ci] * (1 - f) + S[i1, ci] * f
            rot = euler_to_quat_deg(eul, self.order) if has_rot else loc[bone][1]
            loc[bone] = [pos, rot, scl]
        return loc

    def world_mats(self, loc):
        W = {}
        for n in self.order_names:
            m = local_mat(*loc[n])
            par = self.bones[n]["parent"]
            W[n] = (W[par] @ m) if par in W else m
        return W

    def skin(self, v):
        loc = self.bone_locals(v)
        W = self.world_mats(loc)
        M = np.stack([W[b] @ self.bindposes[i] for i, b in enumerate(self.bone_names)])  # (42,4,4)
        # per-vertex blended matrix
        B = np.einsum("vi,vijk->vjk", self.wval, M[self.widx])       # (N,4,4)
        Vh = np.concatenate([self.V, np.ones((len(self.V), 1))], axis=1)
        out = np.einsum("vij,vj->vi", B, Vh)[:, :3]
        return out, loc, W

    # ---- validation against the in-game probe ----
    def validate(self, probe_path=None, tol_report=20):
        steps = self.probe_steps
        base = self.probe_orig if self.probe_orig is not None else self.base
        errs = {"pos": [], "rot": [], "scl": []}
        worst = []
        for st in steps:
            v = base.copy(); v[st["slider"]] = st["value"]
            loc = self.bone_locals(v)
            for name, (pos, quat, scl) in st["bones"].items():
                if name not in loc:
                    continue
                mp, mq, ms = loc[name]
                dp = np.max(np.abs(mp - pos)) * 1000.0
                dq = 1.0 - abs(float(np.dot(mq, quat)))
                ds = np.max(np.abs(ms - scl))
                errs["pos"].append(dp); errs["rot"].append(dq); errs["scl"].append(ds)
                worst.append((dp, dq, ds, st["slider"], st["value"], name))
        worst.sort(key=lambda r: -r[0])
        print("steps=%d bones/step=%d" % (len(steps), len(steps[0]["bones"]) if steps else 0))
        print("pos  max %.6f mm  p99 %.6f  mean %.6f" % (max(errs["pos"]), np.percentile(errs["pos"], 99), np.mean(errs["pos"])))
        print("rot  max %.3e (1-|dot|)  p99 %.3e" % (max(errs["rot"]), np.percentile(errs["rot"], 99)))
        print("scl  max %.3e  p99 %.3e" % (max(errs["scl"]), np.percentile(errs["scl"], 99)))
        print("worst %d by pos:" % tol_report)
        for dp, dq, ds, k, val, name in worst[:tol_report]:
            print("  slider %2d v=%.2f %-24s dp=%.4fmm dq=%.2e ds=%.2e" % (k, val, name, dp, dq, ds))
        return errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--order", default="zxy")
    ap.add_argument("--probe")
    ap.add_argument("--skin-out", help="write skinned vertices (mm) at --values to this npz")
    ap.add_argument("--values", help="json {slider:value} overrides on top of base")
    args = ap.parse_args()
    m = FaceModel(order=args.order)
    print("driven bones=%d  channel assignments=%d  conflicts=%s"
          % (len(m.driven_bones), len(m.chan_slider), {k: sorted(v) for k, v in m.conflicts.items()}))
    if args.validate:
        m.validate(args.probe)
    if args.skin_out:
        v = m.base.copy()
        if args.values:
            for k, val in json.load(open(args.values, encoding="utf-8")).items():
                v[int(k)] = float(val)
        P, loc, W = m.skin(v)
        np.savez(args.skin_out, V=P, T=m.T, UV=m.UV, values=v)
        print("skinned -> %s  bbox %s .. %s mm" % (args.skin_out, P.min(0).round(2), P.max(0).round(2)))


if __name__ == "__main__":
    main()