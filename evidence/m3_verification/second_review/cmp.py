import json,glob,os,hashlib,csv
os.chdir(r'.')
J=lambda p:json.load(open(p,encoding='utf-8'))
def sh(o,d=0,pre=''):
    for k,v in o.items():
        s=json.dumps(v)
        if len(s)<200: print('  '*d+k+': '+s)
        elif isinstance(v,dict) and d<3: print('  '*d+k+':');sh(v,d+1)
        else: print('  '*d+k+': '+s[:200]+'...')
sh(J('evidence/m3_analysis/heldout_primary.json'));print('=====REPEAT');sh(J('evidence/m3_timing_analysis/heldout_repeat.json'))
mine={r['id']:r for r in J(r'<scratch>')}
rd=list(csv.DictReader(open('evidence/m3_analysis/heldout_primary.csv')));print(len(rd),list(rd[0]))
print('=====GATES')
for p in sorted(glob.glob('evidence/m3*/**/gates/*',recursive=True)):
    g=J(p) if p.endswith('json') else {}
    print(p.replace('\\','/'),{k:g[k] for k in g if k in('passed','ok','allowed','decision','note','reason','step')})
for p in sorted(glob.glob('evidence/m3*/**/supervision.json',recursive=True)):
    s=J(p);print(p.replace('\\','/'),{k:v for k,v in s.items() if not isinstance(v,(dict,list)) and ('time' in k or 'exit' in k or 'abort' in k or 'outcome' in k or 'status' in k or 'started' in k or 'finished' in k or 'peak' in k or 'min' in k)})
    print('   mtime',os.path.getmtime(p))
c=J('evidence/m3/batch_1/generation/complete.json');print(json.dumps(c)[:600])
