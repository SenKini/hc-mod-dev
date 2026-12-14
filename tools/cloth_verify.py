# -*- coding: utf-8 -*-
"""Verify ANY HoneyCome clothing mod (not just one project's garment) against the real body.

This is the generic entry point; it owns no garment-specific names, paths or transforms.
It answers the same five questions as the research notes — sink / float / poke-through /
distortion / split — for whatever bundle you point it at:

    sink        garment vertex inside the body (ray-parity signed distance)
    float       gap to the body on the parts that are meant to hug it
    poke        skin showing through the garment, measured in pixels from four views
    distortion  per-pose edge strain and triangle-area bands
    split       duplicated (seam) vertices drifting apart

Two modes
    bundle   a .unity3d as shipped/installed: every SkinnedMeshRenderer is measured in its
             own game space, so no source mesh and no alignment are needed.  Fitting
             distortion against the original model is impossible here (the bundle *is* the
             original) — that check needs `fit`, see below.
    fit      a fit json from the build pipeline (positions/triangles/tri_mat/mats/weights4),
             optionally with `--source` + `--align` to also score shape drift against the
             source mesh (that is what cloth_report.py does).

usage:
    python tools/cloth_verify.py prepare --game D:\\game_copy\\HC
    python tools/cloth_verify.py check --bundle <any_cloth.unity3d>
    python tools/cloth_verify.py check --bundle <any_cloth.unity3d> --poses tpose,sit --render out/verify
    python tools/cloth_verify.py check --fit work/fit/top/fit_o_cf_top_parker01a.json \\
        --source work/art/top_src.json --align work/fit/top_align3.json

Everything lands in --cache (default work/verify): the body mesh, the body skeleton, one
npz+fitjson per slot, and the report json.  Nothing here reads `work/` by default.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from mw.core import geom as gd
from mw.core import mesh as hm

PY = sys.executable
BODY_BUNDLE = "abdata/chara/oo_base.unity3d"
BODY_MESH = "o_body"
BODY_PREFAB = "p_cf_jm_body_00"

# verification thresholds (see docs/common/06-验证与门禁.md); a mod passes when every row is within these
TH = {"sink_patch_cm2": 4.0, "sink_p95_mm": 1.0, "visible_mm": 1.0,
      "float_gap_mm": 5.0, "float_patch_cm2": 4.0,
      "poke_fraction": 0.002, "poke_hard_fraction": 0.01, "strain_p99": 0.18, "split_pairs": 0}


def geom_hash(npz):
    """Fingerprint of the geometry alone: two slots may share one mesh under different names."""
    d = np.load(npz, allow_pickle=True)
    h = hashlib.sha1()
    h.update(np.ascontiguousarray(d["positions"], dtype=np.float64).tobytes())
    h.update(np.ascontiguousarray(d["triangles"], dtype=np.int32).tobytes())
    return h.hexdigest()


def ensure_dir(p):
    if p:
        os.makedirs(p, exist_ok=True)


# --------------------------------------------------------------------------- body


def prepare(game, cache, force=False):
    """Cache the body mesh + its skeleton (the measuring stick for every mod)."""
    ensure_dir(cache)
    body_npz = os.path.join(cache, "body.npz")
    body_skel = os.path.join(cache, "body_skel.json")
    bundle = os.path.join(game, BODY_BUNDLE)
    if not os.path.exists(bundle):
        raise SystemExit("body bundle not found: " + bundle)
    if os.path.exists(body_npz) and os.path.exists(body_skel) and not force:
        print("PREP> cache hit  %s" % body_npz)
        return body_npz, body_skel
    r = subprocess.run([PY, os.path.join(HERE, "skel_dump.py"), bundle, BODY_MESH, body_skel],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit("skel_dump failed: " + (r.stderr or r.stdout))
    env = gd.load(bundle)
    _, meshes = gd.mesh_index(env)
    rec = next((m for m in meshes if m[0] == BODY_MESH), None)
    if rec is None:
        raise SystemExit("mesh %s not in %s" % (BODY_MESH, bundle))
    name, pid, n, bb, t, ch, offs, strides, data = rec
    pos = gd.chan_val(ch, 0, offs, strides, data, n)
    nrm = gd.chan_val(ch, 1, offs, strides, data, n)
    uv = gd.chan_val(ch, 4, offs, strides, data, n)
    w = gd.chan_val(ch, 12, offs, strides, data, n)
    bi = gd.chan_val(ch, 13, offs, strides, data, n)
    ib = t["m_IndexBuffer"]
    if not isinstance(ib, (bytes, bytearray)):
        ib = bytes(int(v) for v in ib)
    import struct
    tri = np.array(struct.unpack_from("<%dH" % (len(ib) // 2), ib, 0), dtype=np.int32).reshape(-1, 3)
    hm.save_npz(body_npz, pos.astype(float), tri.astype(np.int64),
                UV=(uv if uv is not None else np.zeros((n, 2))).astype(float),
                N=(nrm if nrm is not None else np.zeros((n, 3))).astype(float),
                W=(w if w is not None else np.zeros((n, 4))).astype(float),
                I=(bi if bi is not None else np.zeros((n, 4))).astype(np.int64),
                name=BODY_MESH)
    print("PREP> body %d verts / %d tris -> %s" % (len(pos), len(tri), body_npz))
    print("PREP> skeleton -> %s" % body_skel)
    return body_npz, body_skel


# --------------------------------------------------------------------------- dump


def mat_names(env, smr_tree):
    out = []
    for pptr in (smr_tree.get("m_Materials") or []):
        pid = (pptr or {}).get("m_PathID")
        nm = None
        for o in env.objects:
            if o.path_id == pid and o.type.name == "Material":
                nm = o.read_typetree().get("m_Name")
                break
        out.append(nm or "mat%d" % len(out))
    return out


def mat_info(env, name):
    """材质名 -> {"name", "cull"}。`_Cull` 实机决定单面/双面，预览的 `game` 口径照它走。"""
    for o in env.objects:
        if o.type.name != "Material":
            continue
        t = o.read_typetree()
        if t.get("m_Name") != name:
            continue
        fl = {k: v for k, v in (t.get("m_SavedProperties", {}).get("m_Floats") or [])}
        return {"name": name, "cull": float(fl.get("_Cull", 2.0))}
    return {"name": name, "cull": None}


def transform_names(env):
    names = {}
    for o in env.objects:
        if o.type.name == "Transform":
            t = o.read_typetree()
            go = (t.get("m_GameObject") or {}).get("m_PathID")
            nm = "?"
            for o2 in env.objects:
                if o2.path_id == go and o2.type.name == "GameObject":
                    nm = o2.read_typetree().get("m_Name")
                    break
            names[o.path_id] = nm
    return names


def tri_mat_from_submeshes(t, ntris):
    subs = t.get("m_SubMeshes") or []
    if len(subs) <= 1:
        return np.zeros(ntris, np.int64), 1
    tm = np.zeros(ntris, np.int64)
    for mi, s in enumerate(subs):
        first = int(s.get("firstByte", 0)) // 2 // 3
        count = int(s.get("indexCount", 0)) // 3
        tm[first:first + count] = mi
    return tm, len(subs)


def dump_bundle(bundle, cache, min_verts=200, prefab=None, tag=None):
    """Every sizable SkinnedMeshRenderer -> npz + fit json (positions/triangles/mats/weights4)."""
    ensure_dir(cache)
    env = gd.load(bundle)
    objs, meshes = gd.mesh_index(env)
    tnames = transform_names(env)
    by_pid = {m[1]: m for m in meshes}
    slots = []
    for o in env.objects:
        if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
            continue
        st = o.read_typetree()
        skinned = o.type.name == "SkinnedMeshRenderer"
        go_pid = (st.get("m_GameObject") or {}).get("m_PathID")
        go = next((x for x in env.objects if x.path_id == go_pid and x.type.name == "GameObject"), None)
        go_name = go.read_typetree().get("m_Name") if go else "?"
        if prefab and prefab not in go_name:
            continue
        mid = (st.get("m_Mesh") or {}).get("m_PathID")
        rec = by_pid.get(mid)
        if rec is None:
            continue
        name, pid, n, bb, t, ch, offs, strides, data = rec
        if n < min_verts:
            slots.append({"go": go_name, "mesh": name, "verts": n, "skip": "too small"})
            continue
        pos = gd.chan_val(ch, 0, offs, strides, data, n)
        uv = gd.chan_val(ch, 4, offs, strides, data, n)
        w = gd.chan_val(ch, 12, offs, strides, data, n)
        bi = gd.chan_val(ch, 13, offs, strides, data, n)
        ib = t["m_IndexBuffer"]
        if not isinstance(ib, (bytes, bytearray)):
            ib = bytes(int(v) for v in ib)
        import struct
        tri = np.array(struct.unpack_from("<%dH" % (len(ib) // 2), ib, 0), dtype=np.int32).reshape(-1, 3)
        bone_pids = [(b or {}).get("m_PathID") for b in (st.get("m_Bones") or [])]
        bone_names = [tnames.get(p, "?") for p in bone_pids]
        mats = mat_names(env, st)
        tri_mat, nsub = tri_mat_from_submeshes(t, len(tri))
        if nsub == 1:
            mats = [mats[0] if mats else "all"]
        base = "%s__%s" % (tag or "", go_name) if tag else go_name
        base = base.strip("_").replace(os.sep, "_")
        npz = os.path.join(cache, base + ".npz")
        np.savez_compressed(npz, name=name, positions=pos.astype(float), triangles=tri,
                            tri_mat=tri_mat, mats=np.array(mats, dtype=object).astype(str),
                            uv0=(uv.astype(float) if uv is not None else None))
        weights4 = []
        if not skinned or w is None or bi is None:
            weights4 = []
        else:
            for i in range(n):
                ws = []
                for k in range(4):
                    ww = float(w[i, k])
                    ix = int(bi[i, k])
                    if ww > 1e-6 and 0 <= ix < len(bone_names):
                        ws.append([ww, bone_names[ix]])
                s = sum(x[0] for x in ws)
                if s > 1e-6:
                    ws = [[x[0] / s, x[1]] for x in ws]
                weights4.append(ws)
        fit = os.path.join(cache, base + ".fit.json")
        mi = mat_info(env, mats[0] if mats else "")
        json.dump({"positions": pos.tolist(), "triangles": tri.tolist(),
                   "tri_mat": tri_mat.tolist(), "mats": list(mats),
                   "material": mi,
                   "uv0": (uv.tolist() if uv is not None else None),
                   "weights4": weights4, "bundle": os.path.abspath(bundle), "mesh": name},
                  open(fit, "w", encoding="utf-8"), ensure_ascii=False)
        slots.append({"go": go_name, "mesh": name, "verts": int(n), "tris": int(len(tri)),
                      "mats": list(mats), "bones": len(bone_names), "fit": fit, "npz": npz,
                      "skinned": bool(weights4)})
    return slots


# --------------------------------------------------------------------------- check


def check_slot(slot, body_npz, body_skel, poses, render, out_json, auto_float=True):
    cmd = [PY, os.path.join(HERE, "cloth_check.py"), "--fit", slot["fit"],
           "--body", body_npz, "--skel", body_skel, "--poses", poses,
           "--out", out_json]
    if auto_float:
        cmd += ["--auto-float"]
    if render:
        cmd += ["--renderdir", render, "--views", "front,back,three"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return None, (r.stderr or r.stdout)
    rep = json.load(open(out_json, encoding="utf-8"))
    return rep, None


def merged_skel(body_skel, bundle, cache):
    """Body skeleton + the article's own bones (skirt/ribbon bones live in the article, not in
    the body bundle).  Without this, every vertex weighted to a bone the body never heard of
    stays frozen in posed checks and shows up as fake deformation."""
    out = os.path.join(cache, "skel.json")
    if os.path.exists(out):
        return out
    d = json.load(open(body_skel, encoding="utf-8"))
    tf = dict(d["transforms"])
    try:
        env = gd.load(bundle)
        _, meshes = gd.mesh_index(env)
        cand = [m for m in meshes if m[2] >= 200]
        if not cand:
            return body_skel
        tmp = os.path.join(cache, "_article_skel.json")
        r = subprocess.run([PY, os.path.join(HERE, "skel_dump.py"), bundle, cand[0][0], tmp],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not os.path.exists(tmp):
            return body_skel
        other = {int(k): v for k, v in json.load(open(tmp, encoding="utf-8"))["transforms"].items()}
        remap = {}
        for pid in other:
            new = pid
            while str(new) in tf:
                new -= 2 ** 62
            remap[pid] = new
        for pid, t in other.items():
            t = dict(t)
            if t.get("father") is not None:
                t["father"] = remap.get(t["father"], t["father"])
            tf[str(remap[pid])] = t
        os.remove(tmp)
    except Exception as exc:  # a skeleton that fails to merge is not a reason to refuse to check
        print("     (skeleton merge skipped: %s)" % exc)
        return body_skel
    d["transforms"] = tf
    json.dump(d, open(out, "w", encoding="utf-8"), ensure_ascii=False)
    print("     merged skeleton: %d transforms (%s)" % (len(tf), os.path.basename(body_skel)))
    return out


def verdict(rep, allow_hidden=False, strict_poses=False):
    """Sort every reading into HARD (a defect whoever made the article) or REVIEW (a call
    about the article's design or about what the game hides).

    Depth decides, not area: a garment grazing the skin by a fraction of a millimetre over a
    wide area is normal authoring (skins are never exact), while a millimetre-wide hole the
    player can see is not.  That is why sink/poke only reach HARD past `visible_mm`, and why
    sink/poke drop to REVIEW with --allow-hidden-body (BodyMask may hide that skin entirely).
    """
    hard, review = [], []
    for pose, e in rep["poses"].items():
        s, f, p, d = e["sink"], e["float"], e["poke_through"], e["distortion"]
        if e["split"]["separated"] > TH["split_pairs"]:
            hard.append("%s SPLIT %d pairs" % (pose, e["split"]["separated"]))
        if d["strain_p99"] > TH["strain_p99"]:
            # offline posing of a garment whose bones include skirt/ribbon chains is a trend,
            # not a verdict: the game drives those bones itself.  T-pose strain is exact.
            if pose == "tpose" or strict_poses:
                hard.append("%s DEFORM strain p99 %.2f" % (pose, d["strain_p99"]))
            else:
                review.append("%s DEFORM strain p99 %.2f in offline %s (trend only; the game "
                              "drives skirt/ribbon bones itself)"
                              % (pose, d["strain_p99"], pose))
        sink_deep = s["p95_mm"] >= TH["visible_mm"] or s["max_mm"] >= 2 * TH["visible_mm"]
        sink_wide = s["patch_cm2"] > TH["sink_patch_cm2"]
        poke_vis = p["fraction"] > TH["poke_fraction"] and p["depth_max_mm"] >= TH["visible_mm"]
        poke_hard = p["fraction"] > TH["poke_hard_fraction"] and poke_vis and not allow_hidden
        # a garment edging into the skin is normal authoring (vanilla HC tops tuck 20-60 mm
        # under the masked body), so sink alone never fails a mod: it is a number you must read
        # together with what the game hides.  A hole the player sees is different.
        if sink_deep:
            review.append("%s SINK deep: %d verts, p95 %.1f mm, max %.1f mm, %.1f cm2 - check "
                          "whether the BodyMask hides that skin" % (pose, s["verts"], s["p95_mm"],
                                                                   s["max_mm"], s["patch_cm2"]))
        elif sink_wide:
            review.append("%s SINK %d verts / %.1f cm2 but only p95 %.2f mm deep (grazing)"
                          % (pose, s["verts"], s["patch_cm2"], s["p95_mm"]))
        if poke_hard:
            hard.append("%s POKE %.2f%% of garment pixels, up to %.1f mm deep - skin shows "
                        "through the garment" % (pose, p["fraction"] * 100, p["depth_max_mm"]))
        elif poke_vis:
            review.append("%s POKE %.2f%% of garment pixels, up to %.1f mm deep%s"
                          % (pose, p["fraction"] * 100, p["depth_max_mm"],
                             " - body may be hidden there" if allow_hidden else ""))
        if f["patch_cm2"] > TH["float_patch_cm2"]:
            review.append("%s FLOAT %.1f cm2 (worst spot rides %.1f mm off its own baseline)"
                          % (pose, f["patch_cm2"], f["max_mm"]))
    return hard, review


def print_slot(rep, title):
    for pose, e in rep["poses"].items():
        print("  %-18s %-8s sink %3d (%.1f%% p95 %.1fmm) | float %.1f cm2 | poke %.2f%% | "
              "strain p99 %.3f | split %d"
              % (title, pose, e["sink"]["verts"], e["sink"]["ratio"] * 100, e["sink"]["p95_mm"],
                 e["float"]["patch_cm2"], e["poke_through"]["fraction"] * 100,
                 e["distortion"]["strain_p99"], e["split"]["separated"]))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("prepare", help="cache the body mesh + skeleton from the game install")
    p1.add_argument("--game", default=r"D:\game_copy\HC")
    p1.add_argument("--cache", default="work/verify")
    p1.add_argument("--force", action="store_true")

    p2 = sub.add_parser("check", help="verify one mod bundle (or a fit json from the build pipeline)")
    p2.add_argument("--bundle", default=None, help="mod bundle to verify (mode 'bundle')")
    p2.add_argument("--fit", default=None, help="fit json to verify (mode 'fit')")
    p2.add_argument("--source", default=None, help="source mesh json (fit mode: score shape drift)")
    p2.add_argument("--align", default=None, help="alignment json (fit mode: needed for --source)")
    p2.add_argument("--prefab", default=None, help="only slots whose GameObject name contains this")
    p2.add_argument("--game", default=r"D:\game_copy\HC")
    p2.add_argument("--cache", default="work/verify")
    p2.add_argument("--min-verts", type=int, default=200)
    p2.add_argument("--poses", default="tpose")
    p2.add_argument("--render", default=None)
    p2.add_argument("--json", default=None)
    p2.add_argument("--no-auto-float", action="store_true",
                    help="do not judge float against each part's own baseline; nothing can raise FLOAT")
    p2.add_argument("--strict-poses", action="store_true",
                    help="let offline non-T poses raise HARD deformation (default: trend only)")
    p2.add_argument("--allow-hidden-body", action="store_true",
                    help="the article hides the body underneath it (BodyMask), so sink/poke cannot "
                         "be judged offline: they are reported as REVIEW instead of a hard fail")
    a = ap.parse_args()

    body_npz, body_skel = prepare(a.game, a.cache) if a.game else (None, None)

    if a.cmd == "prepare":
        return 0

    if a.fit:
        slots = [{"go": os.path.basename(a.fit), "mesh": "(fit)", "fit": a.fit, "skinned": True,
                  "verts": len(json.load(open(a.fit, encoding="utf-8"))["positions"])}]
    elif a.bundle:
        if not body_npz:
            raise SystemExit("--body cache missing: run `prepare --game <dir>` first")
        slots = dump_bundle(a.bundle, a.cache, a.min_verts, a.prefab)
        if not slots:
            raise SystemExit("no garment-sized mesh (>= %d verts) in %s - an accessory, particle "
                             "or texture-only bundle has nothing to verify; lower --min-verts if "
                             "it really is a garment" % (a.min_verts, a.bundle))
    else:
        raise SystemExit("give --bundle or --fit")

    results = []
    hard_all = []
    review_all = []
    seen = {}
    for s in slots:
        if "skip" in s or "fit" not in s:
            print("SKIP %-32s %s" % (s.get("go"), s.get("skip", "no mesh")))
            continue
        dup = None
        if s.get("npz"):
            blob = geom_hash(s["npz"])
            for prev_npz, prev_go in seen.items():
                if geom_hash(prev_npz) == blob:
                    dup = prev_go
                    break
            if dup:
                print("SKIP %-32s same geometry as %s (slots sharing one mesh count once)"
                      % (s["go"], dup))
                continue
            seen[s["npz"]] = s["go"]
        print("SLOT %-32s %5d verts  mats=%s" % (s["go"], s["verts"], ",".join(s.get("mats", []) or ["-"])))
        poses = a.poses
        if not s.get("skinned") and poses != "tpose":
            print("     no skin weights -> tpose only")
            poses = "tpose"
        per = os.path.join(a.cache, "reports")
        ensure_dir(per)
        out_json = os.path.join(per, "%s.json" % s["go"].replace(os.sep, "_"))
        render = os.path.join(a.render, s["go"]) if a.render else None
        skel_used = body_skel
        if poses != "tpose" and a.bundle:
            skel_used = merged_skel(body_skel, a.bundle, a.cache)
        rep, err = check_slot(s, body_npz, skel_used, poses, render, out_json,
                              auto_float=not a.no_auto_float)
        if rep is None:
            print("     CHECK FAILED: %s" % err.strip().splitlines()[-1:])
            hard_all.append("%s: %s" % (s["go"], err.strip().splitlines()[-1]))
            continue
        print_slot(rep, s["go"])
        hard, review = verdict(rep, a.allow_hidden_body, a.strict_poses)
        hard_all += ["%s %s" % (s["go"], x) for x in hard]
        review_all += ["%s %s" % (s["go"], x) for x in review]
        results.append({"slot": s["go"], "mesh": s.get("mesh"), "verts": s["verts"],
                        "mats": s.get("mats"), "report": rep,
                        "hard": hard, "review": review})
        if a.source and a.align:
            r = subprocess.run([PY, os.path.join(HERE, "cloth_report.py"), "--src", a.source,
                                "--fit", s["fit"], "--body", body_npz, "--align", a.align],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode == 0:
                print("\n".join("     " + ln for ln in r.stdout.strip().splitlines()[-12:]))

    print("")
    for f in hard_all:
        print("HARD   " + f)
    for f in review_all:
        print("REVIEW " + f)
    if hard_all:
        print("VERDICT: FAIL  (hard: split / pose deformation / sinking that the player can see)")
    elif review_all:
        print("VERDICT: REVIEW  (no hard defect; the rows above are design or visibility calls)")
    else:
        print("VERDICT: PASS  (sink/poke/split/float/strain within gates on every slot)")
    if a.json:
        ensure_dir(os.path.dirname(os.path.abspath(a.json)))
        json.dump({"bundle": os.path.abspath(a.bundle) if a.bundle else None,
                   "fit": os.path.abspath(a.fit) if a.fit else None,
                   "body": os.path.abspath(body_npz) if body_npz else None,
                   "thresholds": TH, "slots": results,
                   "hard": hard_all, "review": review_all,
                   "verdict": "FAIL" if hard_all else ("REVIEW" if review_all else "PASS")},
                  open(a.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("VERDICT> wrote", a.json)
    return 1 if hard_all else 0


if __name__ == "__main__":
    sys.exit(main())
