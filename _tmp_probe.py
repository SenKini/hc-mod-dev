# -*- coding: utf-8 -*-
"""Dump the vanilla boundary loop ordered along the loop, to find the cuff opening."""
import numpy as np

for p in ('work/socks/van_cm00.npz', 'work/socks/van_cm02.npz'):
    d = np.load(p, allow_pickle=True)
    V = d['positions'].astype(float)
    T = np.asarray(d['triangles']).astype(int).reshape(-1, 3)
    E = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    u, c = np.unique(E, axis=0, return_counts=True)
    B = u[c == 1]
    m = (V[B[:, 0], 0] > 0.02) & (V[B[:, 1], 0] > 0.02)
    Bs = B[m]
    adj = {}
    for a, b in Bs:
        adj.setdefault(int(a), set()).add(int(b))
        adj.setdefault(int(b), set()).add(int(a))
    start = max(adj, key=lambda x: V[x, 1])
    order, prev, cur = [start], None, start
    while True:
        nxt = [y for y in adj[cur] if y != prev]
        if not nxt or nxt[0] == order[0]:
            break
        prev, cur = cur, nxt[0]
        order.append(cur)
        if len(order) > 400:
            break
    q = V[order]
    print('==', p, 'loop n', len(order))
    print('   idx  y       x       z')
    for i in range(0, len(order), 4):
        print('   %3d  %.4f  %+.4f  %+.4f' % (i, q[i, 1], q[i, 0], q[i, 2]))
