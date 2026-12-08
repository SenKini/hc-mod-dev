import UnityPy, os
d=r"D:\game_copy\HC\abdata\list\characustom"
files=sorted(os.listdir(d))
print('characustom bundles:',len(files))
found=[]
for f in files:
    p=os.path.join(d,f)
    try:
        env=UnityPy.Environment(p)
    except Exception as e:
        continue
    try: objs=list(env.objects)
    except Exception: continue
    for o in objs:
        try:
            if getattr(o,'type',None)==49:  # TextAsset
                nm=getattr(o.read(),'m_Name','')
            else:
                continue
        except Exception:
            continue
        if 'hanabi' in str(nm).lower() or '845_050' in str(nm) or '845050' in str(nm):
            print('INNER HIT bundle=',f,'asset=',nm)
            found.append((f,nm))
    # also check the bundle container name
print('TOTAL inner hits',len(found))
# sample: how are bo_head assets named across bundles (list a few)
print('--- sample TextAsset names across characustom (first 30) ---')
c=0
for f in files:
    p=os.path.join(d,f)
    try:
        env=UnityPy.Environment(p)
        for o in env.objects:
            if getattr(o,'type',None)==49:
                nm=getattr(o.read(),'m_Name','')
                if nm.startswith('bo_head'):
                    print('  ',f,'->',nm); c+=1
                if c>=30: break
    except Exception: pass
    if c>=30: break
