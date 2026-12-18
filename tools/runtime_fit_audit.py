# -*- coding: utf-8 -*-
"""运行时贴合复核：读取桥接 meshDump 的件网格与素体网格，量有符号距离。

输入为 HeadBridge_out 下的 meshDump 文本（meshBaked:1 的 BakeMesh）或
positions/triangles 的 npz。输出顶点级与面级（N=10 重心采样）净空读数，
可按包围盒分区统计；面级读数与 M10 弦切口径一致。

用法：
  python tools/runtime_fit_audit.py \
      --body <live_body.txt> \
      --garment top=<live_top.txt> --garment top_b=<live_top_b.txt> \
      --region shoulder=0.06,0.28,1.18,1.32,*,* \
      --out <out>/runtime_fit.json
"""
import argparse
import json
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from mw.core import mesh as hm  # noqa: E402

# 与 fidelity_ops.chord_metrics 的 N=10 面级采样同口径
BARY10 = np.array([
    [1 / 3, 1 / 3, 1 / 3],
    [0.5, 0.5, 0.0], [0.0, 0.5, 0.5], [0.5, 0.0, 0.5],
    [0.6, 0.2, 0.2], [0.2, 0.6, 0.2], [0.2, 0.2, 0.6],
    [0.45, 0.45, 0.10], [0.10, 0.45, 0.45], [0.45, 0.10, 0.45],
], float)


def parse_mesh_dump(path):
    """解析桥接 meshDump 文本，返回 (V, T, meta)。"""
    meta = {"source": "meshDump", "path": os.path.abspath(path)}
    V, T = [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            if s.startswith("mesh "):
                m = re.match(r"^mesh\s+(.*?)\s+verts\s+(\d+)\s+tris\s+(\d+)\s+mode\s+(.+)$", s)
                if m:
                    meta.update(name=m.group(1), verts=int(m.group(2)),
                                tris=int(m.group(3)), mode=m.group(4).strip())
            elif s.startswith("matrix "):
                meta["matrix"] = s[7:].strip()
            elif s.startswith("root "):
                meta["root"] = s[5:].strip()
            elif s.startswith("v "):
                vals = [x for x in s[2:].split(",") if x != ""]
                if len(vals) != 3:
                    raise ValueError("%s: 顶点行格式异常: %s" % (path, s[:120]))
                V.append([float(x) for x in vals])
            elif s.startswith("t "):
                vals = [int(x) for x in s[2:].split()]
                if len(vals) != 3:
                    raise ValueError("%s: 三角行格式异常: %s" % (path, s[:120]))
                T.append(vals)
    V = np.asarray(V, float).reshape(-1, 3)
    T = np.asarray(T, np.int64).reshape(-1, 3)
    if "verts" in meta and meta["verts"] != len(V):
        raise ValueError("%s: 头行 verts=%d 但读出 %d" % (path, meta["verts"], len(V)))
    if "tris" in meta and meta["tris"] != len(T):
        raise ValueError("%s: 头行 tris=%d 但读出 %d" % (path, meta["tris"], len(T)))
    return V, T, meta


def load_mesh_file(path):
    """读取 meshDump 文本或 positions/triangles npz，返回 (V, T, meta)。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".npz":
        z = np.load(path, allow_pickle=True)
        V = np.asarray(z["positions"] if "positions" in z.files else z["V"], float)
        T = np.asarray(z["triangles"] if "triangles" in z.files else z["T"], np.int64)
        meta = {"source": "npz", "path": os.path.abspath(path), "mode": "npz"}
    else:
        V, T, meta = parse_mesh_dump(path)
    if len(V) == 0 or len(T) == 0:
        raise ValueError("%s: 网格为空 (v=%d t=%d)" % (path, len(V), len(T)))
    if T.min() < 0 or T.max() >= len(V):
        raise ValueError("%s: 三角索引越界 (v=%d, idx %d..%d)"
                         % (path, len(V), int(T.min()), int(T.max())))
    return V, T, meta


def parse_region(text):
    """解析 NAME=xmin,xmax,ymin,ymax,zmin,zmax；* 或空表示该侧无界。"""
    if "=" not in text:
        raise argparse.ArgumentTypeError("分区格式应为 NAME=xmin,xmax,ymin,ymax,zmin,zmax")
    name, vals = text.split("=", 1)
    parts = [x.strip() for x in vals.split(",")]
    if len(parts) != 6:
        raise argparse.ArgumentTypeError("分区需要 6 个边界: %s" % text)
    out = []
    for i, x in enumerate(parts):
        if x in ("", "*"):
            out.append(-np.inf if i % 2 == 0 else np.inf)
        elif x in ("inf", "+inf"):
            out.append(np.inf)
        elif x == "-inf":
            out.append(-np.inf)
        else:
            out.append(float(x))
    return name.strip(), tuple(out)


def parse_named_mesh(text):
    if "=" not in text:
        raise argparse.ArgumentTypeError("应为 NAME=PATH: %s" % text)
    name, path = text.split("=", 1)
    return name.strip(), path.strip()


def in_box(P, box):
    x0, x1, y0, y1, z0, z1 = box
    return ((P[:, 0] >= x0) & (P[:, 0] <= x1)
            & (P[:, 1] >= y0) & (P[:, 1] <= y1)
            & (P[:, 2] >= z0) & (P[:, 2] <= z1))


def sd_stats(sd_mm):
    if len(sd_mm) == 0:
        return {"n": 0, "min_mm": None, "p01_mm": None, "p05_mm": None,
                "p50_mm": None, "p95_mm": None, "max_mm": None,
                "neg_n": 0, "neg_lt_0p5_n": 0}
    return {
        "n": int(len(sd_mm)),
        "min_mm": float(sd_mm.min()),
        "p01_mm": float(np.percentile(sd_mm, 1)),
        "p05_mm": float(np.percentile(sd_mm, 5)),
        "p50_mm": float(np.percentile(sd_mm, 50)),
        "p95_mm": float(np.percentile(sd_mm, 95)),
        "max_mm": float(sd_mm.max()),
        "neg_n": int((sd_mm < 0).sum()),
        "neg_lt_0p5_n": int((sd_mm < -0.5).sum()),
    }


def face_samples(V, T):
    """返回每个三角的 N=10 采样点坐标 (ntri, 10, 3)。"""
    A, B, C = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    return (BARY10[None, :, 0:1] * A[:, None]
            + BARY10[None, :, 1:2] * B[:, None]
            + BARY10[None, :, 2:3] * C[:, None])


def audit_one(V, T, sq, regions):
    sd_mm = sq.signed_parity(V)[0] * 1000.0
    out = {"vertex_sd_mm": sd_stats(sd_mm), "regions": {}}
    pts = face_samples(V, T)
    fsd = sq.signed_parity(pts.reshape(-1, 3))[0].reshape(len(T), -1) * 1000.0
    tri_min = fsd.min(1)
    out["face_sd_mm"] = dict(
        samples=int(fsd.size),
        min_mm=float(fsd.min()),
        p01_mm=float(np.percentile(fsd, 1)),
        p05_mm=float(np.percentile(fsd, 5)),
        p50_mm=float(np.percentile(fsd, 50)),
        max_mm=float(fsd.max()),
        inside_n=int((fsd < 0).sum()),
        inside_ratio=float((fsd < 0).mean()),
        tris_inside=int((tri_min < 0).sum()),
        tri_inside_ratio=float((tri_min < 0).mean()),
    )
    for name, box in regions.items():
        vm = in_box(V, box)
        vstat = sd_stats(sd_mm[vm])
        flat = pts.reshape(-1, 3)
        pm = in_box(flat, box)
        fstat = sd_stats(fsd.reshape(-1)[pm])
        if fstat["n"]:
            fstat["inside_n"] = int((fsd.reshape(-1)[pm] < 0).sum())
            fstat["inside_ratio"] = float(fstat["inside_n"] / fstat["n"])
        out["regions"][name] = {"box": list(box), "vertex_sd_mm": vstat,
                                "face_sample_sd_mm": fstat}
    return out


def compare_ref(V, path):
    if not os.path.exists(path):
        return {"path": os.path.abspath(path), "error": "文件不存在"}
    R, _, _ = load_mesh_file(path)
    if len(R) != len(V):
        return {"path": os.path.abspath(path), "error": "顶点数不一致 (%d vs %d)" % (len(V), len(R))}
    d = np.linalg.norm(V - R, axis=1) * 1000.0
    return {
        "path": os.path.abspath(path),
        "n": int(len(d)),
        "p50_mm": float(np.percentile(d, 50)),
        "p95_mm": float(np.percentile(d, 95)),
        "p99_mm": float(np.percentile(d, 99)),
        "max_mm": float(d.max()),
        "max_index": int(d.argmax()),
    }


def main():
    ap = argparse.ArgumentParser(description="运行时 meshDump 贴合复核：顶点/面级有符号距离")
    ap.add_argument("--body", required=True, help="素体网格 meshDump 文本或 npz")
    ap.add_argument("--garment", action="append", required=True, metavar="NAME=PATH",
                    help="被检件网格，可多次；NAME 为输出键名")
    ap.add_argument("--region", action="append", default=[], metavar="NAME=xmin,xmax,ymin,ymax,zmin,zmax",
                    help="分区包围盒（世界坐标，米；* 表示无界），可多次")
    ap.add_argument("--ref", action="append", default=[], metavar="NAME=PATH",
                    help="与同 NAME 件的参考位置 npz 比对逐顶点距离，可多次")
    ap.add_argument("--out", default="", help="JSON 输出路径；省略则只打印摘要")
    ap.add_argument("--save-dir", default="", help="把解析后的网格另存为 npz 的目录")
    args = ap.parse_args()

    regions = dict(parse_region(x) for x in args.region)
    refs = dict(parse_named_mesh(x) for x in args.ref)
    if not os.path.exists(args.body):
        raise SystemExit("--body 文件不存在: %s" % args.body)
    bV, bT, bmeta = load_mesh_file(args.body)
    members = [parse_named_mesh(x) for x in args.garment]
    for _, gp in members:
        if not os.path.exists(gp):
            raise SystemExit("文件不存在: %s" % gp)
    sq = hm.SurfaceQuery(bV, bT)
    print("BODY> %s v=%d t=%d mode=%s" % (bmeta.get("name", os.path.basename(args.body)),
                                         len(bV), len(bT), bmeta.get("mode", "?")))
    if args.save_dir:
        os.makedirs(args.save_dir, exist_ok=True)
        np.savez(os.path.join(args.save_dir, "body_runtime.npz"),
                 positions=bV, triangles=bT)

    result = {
        "body": dict(bmeta, verts=int(len(bV)), tris=int(len(bT)),
                     bbox=[[float(x) for x in bV.min(0)], [float(x) for x in bV.max(0)]]),
        "face_samples_bary": 10,
        "garments": {},
    }

    for name, gp in members:
        V, T, meta = load_mesh_file(gp)
        box = {"bbox": [[float(x) for x in V.min(0)], [float(x) for x in V.max(0)]]}
        warnings = []
        mode = str(meta.get("mode", ""))
        if meta.get("source") == "meshDump" and mode != "baked":
            warnings.append("meshDump mode=%s，非运行时 BakeMesh" % mode)
        entry = dict(meta, **box, verts=int(len(V)), tris=int(len(T)), warnings=warnings)
        entry.update(audit_one(V, T, sq, regions))
        if name in refs:
            entry["ref"] = compare_ref(V, refs[name])
        result["garments"][name] = entry
        if args.save_dir:
            np.savez(os.path.join(args.save_dir, ("%s_runtime.npz" % name)),
                     positions=V, triangles=T)

        vs = entry["vertex_sd_mm"]
        fs = entry["face_sd_mm"]
        print("GARMENT> %s v=%d t=%d mode=%s" % (name, len(V), len(T), mode or "?"))
        for w in warnings:
            print("  WARN: " + w)
        print("  vert sd mm: min %.3f p05 %.3f p50 %.3f max %.3f | neg %d (<-0.5mm %d)"
              % (vs["min_mm"], vs["p05_mm"], vs["p50_mm"], vs["max_mm"],
                 vs["neg_n"], vs["neg_lt_0p5_n"]))
        print("  face sd mm: min %.3f p05 %.3f | inside samples %d (%.4f%%) tris %d"
              % (fs["min_mm"], fs["p05_mm"], fs["inside_n"],
                 fs["inside_ratio"] * 100.0, fs["tris_inside"]))
        for rn in regions:
            rs = entry["regions"][rn]
            v = rs["vertex_sd_mm"]
            f = rs["face_sample_sd_mm"]
            if v["n"] == 0:
                print("  region %s: empty" % rn)
                continue
            print("  region %s: vert n=%d min %.3f neg %d | face samples n=%d min %s inside %s"
                  % (rn, v["n"], v["min_mm"], v["neg_n"], f["n"],
                     "-" if f["min_mm"] is None else "%.3f" % f["min_mm"],
                     f.get("inside_n", 0)))
        if "ref" in entry:
            r = entry["ref"]
            if "error" in r:
                print("  ref: %s" % r["error"])
            else:
                print("  ref: p50 %.3f p95 %.3f p99 %.3f max %.3f mm (idx %d)"
                      % (r["p50_mm"], r["p95_mm"], r["p99_mm"], r["max_mm"], r["max_index"]))

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
        print("saved", args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
