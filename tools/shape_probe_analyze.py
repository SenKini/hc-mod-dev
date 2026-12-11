"""Analyse out/hc/shape/shape_probe.txt: per-slider bone response, linearity, additivity hints."""
import sys, numpy as np

P = 'out/hc/shape/shape_probe.txt'
lines = open(P, encoding='utf-8').read().splitlines()
orig = None
bones = []
sib = []
steps = []            # list of (index, value, dict boneIdx -> (pos3, quat4, scl3))
cur = None
for ln in lines:
    if ln.startswith('orig '):
        orig = np.array([float(x) for x in ln.split()[1].split(',')])
    elif ln.startswith('sibF ') or ln.startswith('sibFace ') or ln.startswith('bones '):
        sib.append(ln)
    elif ln.startswith('step '):
        a = ln.split(); cur = (int(a[1]), float(a[2])); steps.append((cur[0], cur[1], {}))
    elif ln.startswith('b '):
        a = ln.split()
        bi = int(a[1])
        if len(a) < 7:
            continue
        pos = np.array([float(x) for x in a[4].split(',')])
        quat = np.array([float(x) for x in a[5].split(',')])
        scl = np.array([float(x) for x in a[6].split(',')])
        steps[-1][2][bi] = (pos, quat, scl)
        if bi >= len(bones):
            bones.append((a[2], a[3]))

n = len(orig)
print('orig n=%d  bones=%d  steps=%d  sib lines=%d' % (n, len(bones), len(steps), len(sib)))
for s in sib[:40]:
    print('  ', s)

# assume bones contiguous
nb = len(bones)
vals = sorted({s[1] for s in steps})
print('probe values:', vals)

# array: [index][value][bone] -> pos/quat/scl
D = {}
for i, v, d in steps:
    D[(i, v)] = d

def arr(v, i):
    d = D[(i, v)]
    p = np.array([d[b][0] for b in range(nb)])
    q = np.array([d[b][1] for b in range(nb)])
    s = np.array([d[b][2] for b in range(nb)])
    return p, q, s

# 1) which bones move per slider, and how much (0 -> 1)
print('\n idx | #bones moved | maxpos(mm) maxrot(deg) maxscl | moved bones (first 6)')
tot = np.zeros(nb)
for i in range(n):
    p0, q0, s0 = arr(vals[0], i)
    p1, q1, s1 = arr(vals[-1], i)
    dp = np.linalg.norm(p1 - p0, axis=1)
    dq = np.abs(1.0 - np.abs((q1 * q0).sum(1)))   # 0 = same rotation
    ang = np.degrees(2 * np.arccos(np.clip(np.abs((q1 * q0).sum(1)), 0, 1)))
    ds = np.abs(s1 - s0).max(1)
    moved = (dp > 1e-5) | (ang > 0.01) | (ds > 1e-5)
    tot += moved
    nm = [bones[b][0] for b in np.nonzero(moved)[0]][:6]
    print('%3d | %2d | %6.2f %6.2f %6.4f | %s' % (i, moved.sum(), dp.max() * 1000, ang.max(), ds.max(), ','.join(nm)))
print('\nbones touched by >=1 slider:', int((tot > 0).sum()), '/', nb)
print('bones untouched:', [bones[b][0] for b in np.nonzero(tot == 0)[0]])

# 2) linearity: compare mid values against linear interp of endpoints (pos) / nlerp (quat)
print('\n idx | poslin_err(mm) rotlin_err(deg) | per-bone worst (mm)')
for i in range(n):
    p0, q0, s0 = arr(vals[0], i)
    p1, q1, s1 = arr(vals[-1], i)
    pe = re = 0.0
    worst = ('', 0.0)
    for v in vals[1:-1]:
        t = (v - vals[0]) / (vals[-1] - vals[0])
        p, q, s = arr(v, i)
        e = np.linalg.norm(p - (p0 + t * (p1 - p0)), axis=1).max()
        # quaternion: compare to nlerp
        qq = q0 * (1 - t) + q1 * t
        qq /= np.linalg.norm(qq, axis=1, keepdims=True)
        dot = np.clip(np.abs((q * qq).sum(1)), 0, 1)
        a = np.degrees(2 * np.arccos(dot)).max()
        if e * 1000 > worst[1]:
            worst = (bones[int(np.argmax(np.linalg.norm(p - (p0 + t * (p1 - p0)), axis=1)))][0], e * 1000)
        pe = max(pe, e); re = max(re, a)
    print('%3d | %7.3f %8.3f | %s' % (i, pe * 1000, re, worst))