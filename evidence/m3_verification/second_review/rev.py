import json,glob,os,hashlib,random,math,subprocess,collections as C
import numpy as np
os.chdir(r'.')
J=lambda p:json.load(open(p,encoding='utf-8'))
H=lambda p:hashlib.sha256(open(p,'rb').read()).hexdigest()
HL=lambda b:hashlib.sha256(b.replace(b'\r\n',b'\n')).hexdigest()
M=J('docs/M3_HELD_OUT_MANIFEST.json');S=M['scenarios']
P=[]
def bad(*a):P.append(' '.join(map(str,a)))
# manifest rules
assert len(S)==96
cfg=[(s,f,o,d) for s in('small','medium') for f in('low','high') for o in('short','long') for d in('standard','tight')]
for i,s in enumerate(S):
    if not(s['k']==i==16*s['replicate_index']+s['configuration_index'] and s['seed']==700000000+1000*i and s['batch']==s['replicate_index']): bad('rule',i)
    if (s['size'],s['flexibility'],s['outage_level'],s['due_profile'])!=cfg[s['configuration_index']]: bad('cfg',i)
for b in range(6):
    o=list(range(16));random.Random(31415926+b).shuffle(o)
    pos={s['configuration_index']:s['position_in_batch'] for s in S if s['batch']==b}
    if not(all(pos[c]==p for p,c in enumerate(o)) or all(pos[c]==o[c] for c in range(16))): bad('order',b)
    else: print('order batch',b,'positions=index in shuffled list' if all(pos[c]==p for p,c in enumerate(o)) else 'positions=shuffled[c]')
ids={s['id']:s for s in S}
inst={os.path.basename(p)[:-5]:p for p in glob.glob('evidence/m3/batch_*/instances/*.json')}
res={os.path.basename(p)[:-12]:p for p in glob.glob('evidence/m3/batch_*/evaluation/results/*_result.json')}
print('manifest',len(ids),'inst',len(inst),len(glob.glob('evidence/m3/batch_*/instances/*.json')),'res',len(res),len(glob.glob('evidence/m3/batch_*/evaluation/results/*_result.json')),set(ids)==set(inst)==set(res))

def check(I,sch,label,orig=None,out=None):
    """returns (errors,T,D,jobT)"""
    ins=I['instance'];e=[]
    ops={o['id']:(j,n,o) for j in ins['jobs'] for n,o in enumerate(j['ops'])}
    ex=sch['executions'] if isinstance(sch,dict) else sch
    A={x['op']:x for x in ex}
    if len(A)!=len(ex) or set(A)!=set(ops): e.append('op set')
    for k,x in A.items():
        d=ops[k][2]['durations']
        if x['machine'] not in d or x['end']-x['start']!=d.get(x['machine']) or x['start']<0 or type(x['start'])!=int: e.append('elig/dur '+k)
    iv=C.defaultdict(list)
    for x in ex: iv[x['machine']].append((x['start'],x['end']))
    D=0;moved=0
    if out:
        f,a,b=out['machine'],out['start'],out['end'];O={x['op']:x for x in orig}
        frags=[]
        for k,o in O.items():
            x=A[k];key=(x['machine'],x['start'],x['end']);ok=(o['machine'],o['start'],o['end'])
            if o['end']<=a: c='completed'
            elif o['start']<a and o['machine']!=f: c='frozen'
            elif o['start']<a: c='interrupted';frags.append((k,f,o['start'],a))
            else: c='unstarted'
            if c in('completed','frozen'):
                if key!=ok:e.append('fixed moved '+k)
            else:
                if x['start']<a:e.append('before outage '+k)
                if x['machine']==f and x['start']<b and x['end']>a:e.append('in outage '+k)
                D+=abs(x['start']-o['start'])
            if 'status' in x and x['status']!=c and not(x['status'] in('rescheduled','restarted') and c in('unstarted','interrupted')): e.append(f'status {k} {x["status"]} {c}')
        got=sorted((z['op'],z['machine'],z['start'],z['end']) for z in sch.get('fragments',[]))
        if got!=sorted(frags):e.append('fragments')
        for z in frags: iv[z[1]].append((z[2],z[3]))
    for m,l in iv.items():
        l.sort()
        if any(l[i+1][0]<l[i][1] for i in range(len(l)-1)):e.append('overlap '+m)
    JT={}
    for j in ins['jobs']:
        for p,q in zip(j['ops'],j['ops'][1:]):
            if A[q['id']]['start']<A[p['id']]['end']:e.append('precedence '+q['id'])
        JT[j['id']]=max(0,A[j['ops'][-1]['id']]['end']-j['due'])
    for x in e: bad(I['id'],label,x)
    return e,sum(JT.values()),D,JT

def evaluate(path,I):
    R=J(path);r=R['result'];i=I['id']
    if R['scenario']!=I:bad(i,'embedded instance differs')
    orig=I['original']['assignments'];out=I['outage']
    _,T0,_,_=check(I,orig,'orig')
    oa=I['original_objective_accounting'];E=sum(x['end'] for x in orig)
    if T0!=I['original_metrics']['total_tardiness'] or oa['raw_weighted_objective']<oa['tardiness_weight_K']*T0+E or oa['solver_best_bound']>oa['tardiness_weight_K']*T0+E: bad(i,'orig accounting',T0)
    sch={'A':r['baselines']['A']['schedule'],'B':r['baselines']['B']['schedule'],'cand':r['candidate'],'final':r['final']}
    V={k:(check(I,v,k,orig,out) if v else None) for k,v in sch.items()}
    for k,v in sch.items():
        if v is None: bad(i,'missing',k)
    for n in 'AB':
        b=r['baselines'][n]
        if (b['total_tardiness'],b['stability'])!=V[n][1:3]:bad(i,n,'metrics',V[n][1:3])
    Dm=V['A'][2]
    if r['d_max']!=Dm:bad(i,'dmax')
    adm={n:not V[n][0] and V[n][2]<=Dm for n in 'AB'}
    for n in 'AB':
        if adm[n]!=r['baselines'][n]['admissible']:bad(i,'admiss',n)
    if not(adm['A'] or adm['B']): print(P[-8:], i); raise SystemExit
    h=min((V[n][1],V[n][2],n) for n in 'AB' if adm[n])[2]
    if h!=r['best_heuristic']:bad(i,'h*',h,r['best_heuristic'])
    s=r['solver'];acc=r['objective_accounting'];c=V['cand']
    over=None
    if c:
        _,T,D,JT=c
        if s['solver_job_tardiness']!=JT:
            diff={k:(s['solver_job_tardiness'][k],JT[k]) for k in JT if s['solver_job_tardiness'][k]!=JT[k]}
            bad(i,'job tardiness differs',diff)
        if s['solver_stability']<D: bad(i,'solver stability below D')
        if s['raw_objective_value']!=T: over=(s['status'],s['raw_objective_value'],T,acc['exception_invoked'])
        if s['raw_objective_value']<T: bad(i,'objective below truth')
    good=c and not c[0] and c[2]<=Dm and c[1]<V[h][1]
    src='cpsat' if good else h
    if r['final_source']!=src:bad(i,'final source',r['final_source'],src)
    want=sch['cand'] if good else sch[h]
    key=lambda z:sorted((x['op'],x['machine'],x['start'],x['end']) for x in z['executions'])
    if key(r['final'])!=key(want):bad(i,'final schedule')
    Th,Tf=V[h][1],V['final'][1]
    lb=min(Th,Tf,c[1] if c and c[2]<=Dm else 10**9)
    if s['best_bound'] is not None and s['raw_best_bound']>lb+1e-6:bad(i,'bound exceeds',s['raw_best_bound'],lb)
    u=R['unconstrained_diagnostic'];uT=None
    if u.get('schedule'):
        _,uT,uD,uJT=check(I,u['schedule'],'uncon',orig,out)
        us=u['solver']
        if us['solver_job_tardiness']!=uJT:bad(i,'uncon job tardiness',us['status'],us['raw_objective_value'],uT)
        if us['raw_best_bound']>min(uT,lb)+1e-6:bad(i,'uncon bound exceeds')
    n=len(I['instance']['jobs'])
    ms=next(z for z in S if z['id']==i)
    g=I['generator_config']
    if I['seed']!=ms['seed'] or I['instance']['meta']['seed']!=ms['seed'] or (g['size'],g['flexibility'],g['outage_level'],I['due_profile'])!=(ms['size'],ms['flexibility'],ms['outage_level'],ms['due_profile']) or n!=g['n_jobs']:bad(i,'seed/config')
    if not out['start']<out['end']:bad(i,'outage')
    cand_key=key(sch['cand']) if c else None
    return dict(k=ms['k'],id=i,n=n,d=(Th-Tf)/n,Th=Th,Tf=Tf,h=h,src=src,st=s['status'],bound=s['raw_best_bound'],lb=lb,over=over,uover=None if uT is None else (u['solver']['raw_objective_value']!=uT and (u['solver']['status'],u['solver']['raw_objective_value'],uT)),
      admB=adm['B'],validB=not V['B'][0],fb=r['fallback_reason'],eng=r['engineering_failure'],exc=acc['exception_invoked'],cand=cand_key,cT=c[1] if c else None,
      wall=s['solver_wall_time_s'],orig=I['original_solve']['status'],T0=T0,cfg=ms['configuration_index'])
rows=sorted((evaluate(res[i],J(inst[i])) for i in ids),key=lambda x:x['k'])
# hashes
ph=J('evidence/m3/primary_sha256.json');mis=[p for p,h in ph['sha256'].items() if H('evidence/m3/'+p)!=h]
allf={os.path.relpath(os.path.join(a,f),'evidence/m3').replace('\\','/') for a,_,fs in os.walk('evidence/m3') for f in fs}
print('hashes',len(ph['sha256']),'mismatch',mis,'unlisted',sorted(allf-set(ph['sha256'])))
fz=J('evidence/m3/frozen.json')
for k,p in(('protocol_sha256','docs/M3_HELD_OUT_EVALUATION_PLAN.md'),('manifest_sha256','docs/M3_HELD_OUT_MANIFEST.json')):
    b=open(p,'rb').read();print(k,'raw',fz[k]==H(p),'lf',fz[k]==HL(b),'primary same',ph[k]==fz[k])
git=lambda *a:subprocess.run(['git',*a],capture_output=True)
print('HEAD',git('rev-parse','HEAD').stdout.decode().strip(),'reviewed',fz['reviewed_commit'])
for f,h in M['frozen_sources_sha256_lf'].items():
    w=HL(open(f,'rb').read());g=HL(git('show','bd90fc1:'+f).stdout);g2=HL(git('show','f0eeb14:'+f).stdout)
    if not(w==g==g2==h):bad('frozen file',f)
print('frozen files',len(M['frozen_sources_sha256_lf']))
for f in('docs/M3_HELD_OUT_EVALUATION_PLAN.md','docs/M3_HELD_OUT_MANIFEST.json'):
    print(f,'== f0eeb14',HL(open(f,'rb').read())==HL(git('show','f0eeb14:'+f).stdout))
# stats
def tcrit(df):
    c=math.exp(math.lgamma((df+1)/2)-math.lgamma(df/2))/math.sqrt(df*math.pi)
    def cdf(t):
        x=np.linspace(0,t,20001);y=c*(1+x*x/df)**(-(df+1)/2);h=x[1]-x[0]
        return .5+h/3*(y[0]+y[-1]+4*y[1:-1:2].sum()+2*y[2:-1:2].sum())
    lo,hi=0.,20.
    for _ in range(60):
        m=(lo+hi)/2;lo,hi=(m,hi) if cdf(m)<.975 else (lo,m)
    return lo
def ci(x,lbl):
    x=np.array(x);n=len(x);m=x.mean();s=x.std(ddof=1);t=tcrit(n-1);h=t*s/n**.5
    print(f'{lbl}: n={n} mean={m:.10f} median={np.median(x):.6f} sd={s:.10f} t={t:.6f} CI=[{m-h:.10f},{m+h:.10f}]');return m,m-h
d=[r['d'] for r in rows];m,lo=ci(d,'primary')
print('verdict',m>=1 and lo>0,'lower>=1',lo>=1)
print('improved',sum(x>0 for x in d),'tied',sum(x==0 for x in d),'ge1',sum(x>=1 for x in d),'neg',sum(x<0 for x in d),'q',np.percentile(d,[25,75]),min(d),max(d))
o=sorted(rows,key=lambda r:(-r['d'],r['k']));tot=sum(d)
print('share top1',o[0]['d']/tot,'top3',sum(r['d'] for r in o[:3])/tot,[r['id'] for r in o[:3]])
ci([r['d'] for r in o[1:]],'drop1');ci([r['d'] for r in o[3:]],'drop3')
ci([r['d'] for r in rows if not r['eng']],'no eng')
ci([0 if r['src']=='cpsat' and r['over'] else r['d'] for r in rows],'strict raw')
G=[np.array([r['d'] for r in rows if r['cfg']==c]) for c in range(16)]
v=[g.var(ddof=1)/6/256 for g in G];se=sum(v)**.5;df=sum(v)**2/sum(x*x/5 for x in v)
print('strat se',se,'df',df,[m-tcrit(df)*se,m+tcrit(df)*se],'zerovar',[c for c in range(16) if v[c]==0])
rng=np.random.default_rng(27182818)
bs=sum(rng.choice(g,(20000,6)).mean(1) for g in G)/16;print('boot(own draw order)',np.percentile(bs,[2.5,97.5]))
for i,(nm) in enumerate(('size','flex','outage','due')):
    for lv in sorted({cfg[r['cfg']][i] for r in rows}):
        x=[r['d'] for r in rows if cfg[r['cfg']][i]==lv];print(' ',nm,lv,round(np.mean(x),4),sum(a>0 for a in x))
for c in range(16):print('  cfg',c,cfg[c],round(G[c].mean(),3),(G[c]>0).sum())
cnt=lambda k:dict(C.Counter(str(r[k]) for r in rows))
for k in('st','orig','src','h','fb','admB','validB','eng','exc'):print(k,cnt(k))
print('over',[(r['id'],r['over'],r['src'],r['d']) for r in rows if r['over']])
print('uncon over',[(r['id'],r['uover']) for r in rows if r['uover']])
ti=[r for r in rows if r['d']==0]
print('ties: h*=0',sum(r['Th']==0 for r in ti),'proven optimal at h*',sum(r['Th']>0 and r['bound']>=r['Th'] for r in ti),'open',sum(r['bound']<r['Th'] for r in ti))
print('h*=0 total',sum(r['Th']==0 for r in rows),'T0=0',sum(r['T0']==0 for r in rows))
print('mean h*/job',np.mean([r['Th']/r['n'] for r in rows]),'final',np.mean([r['Tf']/r['n'] for r in rows]))
# repeat
rr={os.path.basename(p)[:-12]:p for p in glob.glob('evidence/m3_timing_repeat/evaluation/results/*_result.json')}
print('repeat ks',sorted(ids[i]['k'] for i in rr))
dT=[];dI=[];same=0
for r in rows[:16]:
    q=evaluate(rr[r['id']],J(inst[r['id']]))
    dT.append(q['Tf']-r['Tf']);dI.append(q['d']-r['d']);sm=q['cand']==r['cand'];same+=sm
    if q['bound']>r['lb']+1e-6 or r['bound']>q['lb']+1e-6:bad(r['id'],'cross-run bound contradiction')
    if dT[-1] or not sm or q['st']!=r['st'] or (q['src']!=r['src']) or q['over']!=r['over']: print(' ',r['k'],'Tf',r['Tf'],q['Tf'],'d',r['d'],q['d'],r['st'],q['st'],r['src'],q['src'],'over',r['over'],q['over'],'same',sm,'wall',r['wall'],q['wall'])
print('repeat |dT| median',np.median(np.abs(dT)),'max',max(map(abs,dT)),'|dImp| median',np.median(np.abs(dI)),'max',max(map(abs,dI)),'identical',same,'/16','max |dwall|',max(abs(evaluate(rr[r['id']],J(inst[r['id']]))['wall']-r['wall']) for r in rows[:16]))
print('PROBLEMS',len(P));print('\n'.join(P[:40]))
json.dump(rows,open(r'<scratch>','w'))
