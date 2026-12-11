# -*- coding: utf-8 -*-
"""Bundle-level helpers shared by the face steps.

Locate objects by name, read a material's shader / texture slots, save a
patched copy through UnityPy's "original" packer (everything not touched is
copied byte for byte), and diff two bundles object by object so a step can
prove that exactly the expected objects changed.
"""
import os
import shutil
import tempfile

import UnityPy


class Bundle(object):
    def __init__(self, path):
        self.path = path
        self.env = UnityPy.load(path)
        self.objs = list(self.env.objects)
        self.dirty = {}
        self.by_id = {o.path_id: o for o in self.objs}
        self.name = {}
        for o in self.objs:
            try:
                self.name[o.path_id] = o.read_typetree().get("m_Name")
            except Exception:
                self.name[o.path_id] = None

    # ---------------- lookup
    def find(self, type_name, name):
        hits = []
        for o in self.objs:
            if o.type.name != type_name:
                continue
            if self.name.get(o.path_id) == name:
                hits.append(o)
        if not hits:
            raise SystemExit("%s %r not found in %s"
                             % (type_name, name, os.path.basename(self.path)))
        if len(hits) > 1:
            raise SystemExit("%d %s named %r" % (len(hits), type_name, name))
        return hits[0]

    def gameobject_name(self, pid):
        return self.name.get(pid)

    def go_of(self, renderer_tree):
        return self.gameobject_name(renderer_tree["m_GameObject"]["m_PathID"])

    def renderer(self, name):
        """SkinnedMeshRenderer / MeshRenderer whose GameObject is `name`."""
        for o in self.objs:
            if o.type.name not in ("SkinnedMeshRenderer", "MeshRenderer"):
                continue
            t = o.read_typetree()
            if self.go_of(t) == name:
                return o, t
        raise SystemExit("renderer on %r not found" % name)

    def material(self, name):
        return self.find("Material", name)

    def shader_name(self, mat_tree):
        pid = mat_tree["m_Shader"]["m_PathID"]
        return self.name.get(pid) or ("pathID %d" % pid)

    def texture_name(self, pid):
        return self.name.get(pid, "pathID %d" % pid) if pid else None

    # ---------------- material editing
    @staticmethod
    def slots(mat_tree):
        sp = mat_tree["m_SavedProperties"]
        return sp.get("m_TexEnvs", [])

    def texenv(self, mat_tree, key):
        for e in self.slots(mat_tree):
            if e[0] == key:
                return e[1]
        return None

    # ---------------- save
    def patch(self, obj, tree):
        """Stage a modified typetree for obj (idempotent per pathID)."""
        self.dirty[obj.path_id] = tree

    def save(self, out_path):
        if os.path.abspath(out_path) == os.path.abspath(self.path):
            raise SystemExit("refusing to overwrite the source bundle")
        tmp = tempfile.mkdtemp(prefix="facebundle_")
        try:
            work = os.path.join(tmp, "in.unity3d")
            shutil.copyfile(self.path, work)
            env = UnityPy.load(work)
            # re-apply every patched typetree, matched by path_id
            for pid, tree in self.dirty.items():
                for o in env.objects:
                    if o.path_id == pid:
                        o.save_typetree(tree)
                        break
                else:
                    raise SystemExit("pathID %d vanished" % pid)
            odir = os.path.join(tmp, "out")
            os.makedirs(odir)
            env.save(pack="original", out_path=odir)
            shutil.copyfile(os.path.join(odir, "in.unity3d"), out_path)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return out_path


def diff(a_path, b_path, limit=40):
    """Objects whose typetree differs between two bundles -> [(type, name)]."""
    ea, eb = UnityPy.load(a_path), UnityPy.load(b_path)
    ta = {o.path_id: o for o in ea.objects}
    tb = {o.path_id: o for o in eb.objects}
    out = []
    only_a = sorted(set(ta) - set(tb))
    only_b = sorted(set(tb) - set(ta))
    for pid in only_a:
        out.append(("removed", ta[pid].type.name, str(pid)))
    for pid in only_b:
        out.append(("added", tb[pid].type.name, str(pid)))
    for pid in sorted(set(ta) & set(tb)):
        oa, ob = ta[pid], tb[pid]
        if oa.type.name != ob.type.name:
            out.append(("retype", oa.type.name, str(pid)))
            continue
        da, db = oa.read_typetree(), ob.read_typetree()
        if da != db:
            nm = da.get("m_Name") or db.get("m_Name") or str(pid)
            out.append(("changed", oa.type.name, nm))
    print("DIFF> %d objects differ (of %d)" % (len(out), len(ta)))
    for kind, typ, nm in out[:limit]:
        print("   %-8s %-16s %s" % (kind, typ, nm))
    if len(out) > limit:
        print("   ... %d more" % (len(out) - limit))
    return out