# -*- coding: utf-8 -*-
"""Write the game pose (bone matrices from the probe) to npz, then render body + sock
textured in that pose with tex_render."""
import json
import subprocess
import sys

import numpy as np

sys.path.insert(0, "tools")
from mw.core import mesh as hm
import cloth_pose as cp

TRUTH = "work/probe/on/845620.json"
PY = sys.executable


def main():
    d = json.load(open(TRUTH, encoding="utf-8"))
    node = [n for n in d["nodes"] if (n.get("renderer") or {}).get("boneLocalToWorld")][0]
    r = node["renderer"]
    paths, mats = r["bonePaths"], np.array(r["boneLocalToWorld"], float).reshape(-1, 4, 4)
    sk = cp.Skeleton("work/verify/body_skel.json")
    sk.anchor_score = {}
    posed = {}
    for p, M in zip(paths, mats):
        pid = sk.name_pid.get(p.split("/")[-1])
        if pid is not None:
            posed[pid] = M
    bs = json.load(open("work/verify/body_skel.json", encoding="utf-8"))["bones"]

    b = hm.load_npz("work/verify/body.npz")
    Vb = sk.skin_indexed(b["V"], b["W"], b["I"], bs, posed=posed)
    np.savez_compressed("work/socks/pose_body.npz", positions=Vb, triangles=b["T"].reshape(-1),
                        uv0=b["UV"], normals=np.zeros_like(Vb), weights=b["W"],
                        bone_indices=b["I"], name="body")

    # merged sock in the same pose
    P, T, UV, W4, I4 = [], [], [], [], []
    off = 0
    names = ["mod_R", "mod_L", "trim_R", "trim_L", "trim_L_low"]
    for nm in names:
        d0 = np.load("work/socks/%s.npz" % nm, allow_pickle=True)
        V = sk.skin_indexed(d0["positions"], d0["weights"], d0["bone_indices"], bs, posed=posed)
        P.append(V)
        T.append(d0["triangles"].reshape(-1, 3) + off)
        UV.append(d0["uv0"])
        off += len(V)
    P = np.concatenate(P)
    T = np.concatenate(T)
    UV = np.concatenate(UV)
    np.savez_compressed("work/socks/pose_sock.npz", positions=P, triangles=T.reshape(-1),
                        uv0=UV, normals=np.zeros_like(P), name="sock")
    print("posed npz: body %d v, sock %d v" % (len(Vb), len(P)))

    for view, out in (("legs", "pose_legs"), ("legL", "pose_legL"), ("legR", "pose_legR"),
                      ("full", "pose_full")):
        cmd = [PY, "-X", "utf8", "tools/tex_render.py",
               "--atlas", "work/socks/tex/tex_pad.png",
               "--body", "work/socks/pose_body.npz",
               "--sock", "work/socks/pose_sock.npz",
               "--views", view, "--size", "1100",
               "--out", "work/view/legs/%s.png" % out, "--tag", out]
        r2 = subprocess.run(cmd, capture_output=True, text=True)
        print(view, r2.returncode, (r2.stdout or "").strip().splitlines()[-1:] or r2.stderr[-200:])


if __name__ == "__main__":
    sys.exit(main())
