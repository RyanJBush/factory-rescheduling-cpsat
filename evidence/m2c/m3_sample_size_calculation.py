"""Planning aid for M3 only: resamples the 16 corrected DEVELOPMENT improvements. No solver, no instances. Not evidence."""
import json,sys,numpy as np
c=json.load(open("evidence/m2c/three_way_comparison.json")); x=np.array([r["improvement_per_job"] for r in c["per_scenario"] if r["set"]=="dev"])
# two-sided 95% t critical values (Cornish-Fisher expansion of the normal quantile; error < 0.001 for df >= 30)
def tcrit(d,z=1.959964): return z+(z**3+z)/(4*d)+(5*z**5+16*z**3+3*z)/(96*d*d)+(3*z**7+19*z**5+17*z**3-15*z)/(384*d**3)
top=np.sort(x)[::-1]; V={"observed":x,"without largest gain":top[1:],"without two largest":top[2:],"all gains halved":x/2,"gains capped at 10":np.minimum(x,10)}
rng=np.random.default_rng(1); B=20000; out={"note":__doc__,"bootstrap_draws":B,"variants":{}}
for k,v in V.items():
    o={"mean":round(float(v.mean()),3),"sd":round(float(v.std(ddof=1)),3),"by_n":{}}
    for r in (2,3,4,6,8,10):
        n=16*r; s=rng.choice(v,(B,n)); m=s.mean(1); h=tcrit(n-1)*s.std(1,ddof=1)/n**.5
        o["by_n"][n]={"seeds_per_configuration":r,"P(mean>=1 and lower>0)":round(float(((m>=1)&(m-h>0)).mean()),3),"P(lower>=1)":round(float((m-h>=1).mean()),3),"median_half_width":round(float(np.median(h)),2),"interval_coverage":round(float((abs(m-v.mean())<=h).mean()),3)}
    out["variants"][k]=o
json.dump(out,open(sys.argv[1],"w",newline="\n"),indent=1)
for k,o in out["variants"].items(): print(k,o["mean"],o["sd"]); [print("  ",n,list(q.values())) for n,q in o["by_n"].items()]
