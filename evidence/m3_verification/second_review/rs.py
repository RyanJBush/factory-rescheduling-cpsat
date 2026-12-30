import json,glob,os
os.chdir(r'.')
bad=[];n=0
for p in glob.glob('evidence/m3/batch_*/evaluation/results/*.json'):
    R=json.load(open(p));I=R['scenario'];out=I['outage'];f,a,b=out['machine'],out['start'],out['end']
    O={x['op']:x for x in I['original']['assignments']}
    pred={q['id']:p_['id'] for j in I['instance']['jobs'] for p_,q in zip(j['ops'],j['ops'][1:])}
    end={};mend={}
    exp={}
    for x in sorted(O.values(),key=lambda x:(x['start'],x['op'])):
        k,m=x['op'],x['machine']
        fixed=x['end']<=a or (x['start']<a and m!=f)
        s=x['start'] if fixed else max(x['start'],a,end.get(pred.get(k),0),mend.get(m,0),b if m==f else 0)
        e=s+x['end']-x['start'];end[k]=e;mend[m]=e;exp[k]=(m,s,e)
    got={x['op']:(x['machine'],x['start'],x['end']) for x in R['result']['baselines']['A']['schedule']['executions']}
    n+=1
    if got!=exp: bad.append(I['id'])
print('right-shift recomputed',n,'mismatch',len(bad),bad[:5])
