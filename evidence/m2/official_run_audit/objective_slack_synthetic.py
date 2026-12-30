"""Synthetic check (tests.randcase, seeds 7000+; no official seed): is the claimed objective above the true tardiness only when the solver stops early?"""
import sys,time; sys.path[:0]=["src","tests"]
from collections import Counter
from randcase import random_case
from frs.model import Instance
from frs.pipeline import reschedule
from frs.validator import validate_revised
c=Counter(); t=time.time(); ex=[]
for s in range(7000,7060):
    if time.time()-t>50: break
    i,o,out=random_case(s,n_jobs=16,n_ops=4,n_machines=5,max_dur=20)
    for j in i["jobs"]: j["due"]=max(1,int(j["due"]*.5))
    r=reschedule(Instance.from_dict(i),o,out,time_limit=1.0)
    st=r["solver"]["status"]
    if r["candidate"] is None: c[st,"none"]+=1; continue
    v=validate_revised(i,o,out,r["candidate"],d_max=r["d_max"]); gap=r["solver"]["objective"]-v["metrics"]["total_tardiness"]
    c[st,"claimed>true" if gap>0 else "equal" if gap==0 else "claimed<true"]+=1
    if gap: ex.append((s,gap,v["valid"],r["engineering_failure_reason"]))
print(dict(c)); print("examples (seed, excess, schedule feasible, recorded reason):",ex)
