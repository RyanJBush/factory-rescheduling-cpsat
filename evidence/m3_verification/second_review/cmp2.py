import json,glob,os,hashlib,csv,time
os.chdir(r'.')
J=lambda p:json.load(open(p,encoding='utf-8'))
H=lambda p:hashlib.sha256(open(p,'rb').read()).hexdigest()
rows=J(r'<scratch>')
rd={x['id']:x for x in csv.DictReader(open('evidence/m3_analysis/heldout_primary.csv'))}
mm=[(r['id'],k) for r in rows for k,v in(('T_best_heuristic',r['Th']),('T_final',r['Tf']),('improvement_per_job_vs_best_heuristic',r['d']),('best_heuristic',r['h']),('final_source',r['src']),('solver_status',r['st'])) if (float(rd[r['id']][k])!=v if isinstance(v,(int,float)) else rd[r['id']][k]!=v)]
print('csv mismatches',mm)
ov=[];opt=[];js=0
for p in sorted(glob.glob('evidence/m3/batch_*/instances/ho_*.json')):
    I=J(p);a=I['original_objective_accounting'];ends=sum(x['end'] for x in I['original']['assignments'])
    true=a['tardiness_weight_K']*I['original_metrics']['total_tardiness']+ends
    if a['raw_weighted_objective']!=true: ov.append((I['id'][:5],a['solver_status'],a['raw_weighted_objective']-true,a['exception_invoked']))
print('orig over',len(ov),ov)
# complete.json chain + per-step hashes
steps=[f'batch_{b}/{ph}' for ph in('generation','evaluation') for b in range(6)]
prev=None
for s in steps:
    p=f'evidence/m3/{s}/complete.json';c=J(p);base=f'evidence/m3/{s.split("/")[0]}/'
    bad=[k for k,v in c['sha256'].items() if H(base+k)!=v]
    pr=c.get('previous_record_sha256')
    print(s,'bad',bad,'chain',pr==prev if prev else ('first',pr[:12] if pr else pr));prev=H(p)
def mt(g):
    l=[os.path.getmtime(p) for p in glob.glob(g)];return min(l),max(l)
for n,g in(('frozen','evidence/m3/frozen.json'),('instances','evidence/m3/batch_*/instances/ho_*.json'),('results','evidence/m3/batch_*/evaluation/results/*.json'),('primary_sha','evidence/m3/primary_sha256.json'),('repeat','evidence/m3_timing_repeat/evaluation/results/*.json')):
    print(n,[time.strftime('%H:%M:%S',time.localtime(x)) for x in mt(g)])
c=J('evidence/m3_timing_repeat/evaluation/complete.json');print('repeat bad',[k for k,v in c['sha256'].items() if not any(os.path.exists(b+k) and H(b+k)==v for b in('evidence/m3_timing_repeat/','evidence/m3_timing_repeat/evaluation/'))])
a=[];
for p in glob.glob('evidence/m3/batch_*/evaluation/results/*.json'):
    R=J(p);r=R['result'];n=R['summary']['n_jobs']
    a.append((r['baselines']['A']['total_tardiness']/n,r['baselines']['B']['total_tardiness']/n,r['final_validation']['metrics']['total_tardiness']/n,r['baselines']['B']['total_tardiness']<r['final_validation']['metrics']['total_tardiness']))
import numpy as np
x=np.array(a,float);print('mean T/job A,B(unrestricted),final',x[:,:3].mean(0),'B beats final',x[:,3].sum())
