# -*- coding: utf-8 -*-
"""Sock-line probe: shape readings of a sock mesh against the HC body.

For a vanilla sock or a candidate mod mesh (both in HC mesh space, Y up, +Z forward) it
reports the numbers a sock has to be judged by, so "looks normal" becomes "matches the
vanilla distribution":

  * extent: y range (top of the sock relative to hip/knee/ankle/sole), footprint
  * sole: how flat the underside is (plane fit of the low band) -> heel-raised or flat
  * clearance: signed distance of the sock surface to the body (min / p05 / median),
    and the penetration count (the "does it float / does it clip" pair)
  * coverage: is the foot closed (fraction of foot-region surface below the sole line)
  * weights: bone histogram, so the template's bone set can be matched

usage:
  python tools/sock_probe.py <sock.npz> [--body work/verify/body.npz]
        [--skel work/verify/body_skel.json] [--tag NAME] [--json out.json] [--sock-clear 0.02]
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hcmesh as hm  # noqa: E402

FMT = "%-22s %s"


def pct(v, q):
    return float(np.percentile(v, q))


def sole_plane(V, band=0.012):
    """Fit a line y = a*z + b to the lowest band of the foot; returns (tilt_deg, a, b, n)."""
    y0 = V[:, 1].min()
    m = V[:, 1] < y0 + band
    if m.sum() < 6:
        return None
    z, y = V[m, 2], V[m, 1]
    A = np.stack([z, np.ones_like(z)], 1)
    (a, b), *_ = np.linalg.lstsq(A, y, rcond=None)
    return float(np.degrees(np.arctan(a))), float(a), float(b), int(m.sum())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sock")
    ap.add_argument("--body", default="work/verify/body.npz")
    ap.add_argument("--skel", default="work/verify/body_skel.json")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--heel-band", type=float, default=0.012)
    a = ap.parse_args()

    d = np.load(a.sock, allow_pickle=True)
    S = d["positions"].astype(float)
    ST = d["triangles"].astype(int).reshape(-1, 3)
    uv = d["uv0"] if "uv0" in d else None
    W = d["weights"] if "weights" in d else None
    BI = d["bone_indices"] if "bone_indices" in d else None
    tag = a.tag or os.path.basename(a.sock)
    out = {"tag": tag, "file": a.sock, "verts": int(len(S)), "tris": int(len(ST))}

    lo, hi = S.min(0), S.max(0)
    out["bbox"] = {"min": lo.tolist(), "max": hi.tolist()}
    print("=" * 74)
    print("SOCK %s  verts=%d tris=%d" % (tag, len(S), len(ST)))
    print("  bbox x %.4f..%.4f  y %.4f..%.4f  z %.4f..%.4f"
          % (lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]))

    b = hm.load_npz(a.body)
    B = b["V"]
    BT = b["T"]
    b_lo, b_hi = B.min(0), B.max(0)
    print("  body bbox y %.4f..%.4f (sole plane %.4f)" % (b_lo[1], b_hi[1], b_lo[1]))

    # body landmarks from the skinning skeleton (cf_s_*), when available
    lm = {}
    if os.path.exists(a.skel):
        try:
            import cloth_pose as cp
            sk = cp.Skeleton(a.skel)
            for n in ("cf_s_thigh01_L", "cf_s_knee_L", "cf_s_leg03_L", "cf_s_thigh01_R",
                      "cf_s_knee_R", "cf_s_leg03_R"):
                pid = sk.name_pid.get(n)
                if pid is not None:
                    lm[n] = sk.rest_world[pid][:3, 3]
        except Exception as e:
            print("  (skeleton landmarks skipped: %s)" % e)
    if lm:
        for n, v in lm.items():
            print("  bone %-16s y=%.4f z=%.4f" % (n, v[1], v[2]))
        out["bones"] = {n: v.tolist() for n, v in lm.items()}

    # sole / foot pose
    sp = sole_plane(S, a.heel_band)
    if sp:
        tilt, slope, icpt, n = sp
        print("  sole band (%.1f mm): n=%d  tilt=%.1f deg (y=%.3f*z%+.4f)  -> %s"
              % (a.heel_band * 1000, n, tilt, slope, icpt,
                 "flat" if abs(tilt) < 12 else "heel-raised / tilted"))
        out["sole"] = {"tilt_deg": tilt, "slope": slope, "icpt": icpt, "n": n}

    # footprint: how far forward/back the low band reaches
    y0 = S[:, 1].min()
    low = S[S[:, 1] < y0 + 0.03]
    print("  low band (<%.0f mm): n=%d  z %.3f..%.3f  x %.3f..%.3f"
          % (30, len(low), low[:, 2].min(), low[:, 2].max(), low[:, 0].min(), low[:, 0].max()))
    out["low_band"] = {"n": int(len(low)), "z": [float(low[:, 2].min()), float(low[:, 2].max())],
                       "y": [float(low[:, 1].min()), float(low[:, 1].max())]}

    # foot coverage: per side, the fraction of the y-range that is below the ankle
    sq = hm.SurfaceQuery(B, BT)
    sd, cp, nrm, ti = sq.signed(S)
    tgt = B[BT[ti]].mean(1)
    print("  clearance to body (mm): min %.1f  p05 %.1f  median %.1f  p95 %.1f  max %.1f"
          % (sd.min() * 1000, pct(sd, 5) * 1000, np.median(sd) * 1000, pct(sd, 95) * 1000, sd.max() * 1000))
    print("  penetration: %d/%d verts below -1 mm (%.2f%%), deepest %.1f mm"
          % ((sd < -0.001).sum(), len(sd), 100.0 * (sd < -0.001).mean(), -min(0.0, sd.min()) * 1000))
    out["clearance_mm"] = {"min": float(sd.min() * 1000), "p05": pct(sd, 5) * 1000,
                           "median": float(np.median(sd) * 1000), "p95": pct(sd, 95) * 1000,
                           "max": float(sd.max() * 1000)}
    out["penetration"] = {"count": int((sd < -0.001).sum()), "frac": float((sd < -0.001).mean()),
                          "deepest_mm": float(-min(0.0, sd.min()) * 1000)}

    # per-side / per-height profile: sock top and ankle band radius
    for side, sm in (("L(x>0)", S[:, 0] > 0.005), ("R(x<0)", S[:, 0] < -0.005)):
        if sm.sum() < 10:
            continue
        ys = S[sm, 1]
        print("  side %-7s n=%-5d y %.4f..%.4f (height %.4f)" % (side, sm.sum(), ys.min(), ys.max(), ys.max() - ys.min()))
        out.setdefault("sides", {})[side] = {"n": int(sm.sum()), "y": [float(ys.min()), float(ys.max())]}

    # bone histogram
    if W is not None and BI is not None:
        cnt = {}
        for i in range(len(S)):
            for k in range(W.shape[1]):
                if W[i, k] > 0.01:
                    cnt[int(BI[i, k])] = cnt.get(int(BI[i, k]), 0) + 1
        top = sorted(cnt.items(), key=lambda kv: -kv[1])[:12]
        print("  bone slots used: %s" % ", ".join("%d:%d" % (k, v) for k, v in top))
        out["bone_slots"] = {str(k): v for k, v in cnt.items()}

    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)
        print("PROBE> json -> %s" % a.json)


if __name__ == "__main__":
    main()
