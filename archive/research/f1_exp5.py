"""Experiment 5: MA x cut grid on 3-cohort N6/N7; focus on 2015 tail."""
import sys
import numpy as np, pandas as pd
sys.path.insert(0, '.')
from research.f1_lab import Data, run_cohorts, overlay, stats, slice_stats, evaluate

D = Data()
PERIODS = {
    'full': ('2011-04-07','2026-12-04'),
    'pre20': ('2011-04-07','2019-12-31'),
    'train': ('2020-01-01','2023-06-30'),
    'test': ('2023-07-01','2024-12-31'),
    'oos': ('2025-01-01','2026-12-04'),
}
def m(r,s,tc=0.001):
    g,n,t=evaluate(r,s,tc); o={}
    for k,(a,b) in PERIODS.items():
        x=slice_stats(g,a,b); y=slice_stats(n,a,b)
        o[k+'_ann']=x['ann']; o[k+'_mdd']=x['mdd']; o[k+'_net']=y['ann']; o[k+'_netmdd']=y['mdd']
    o['turn']=float(t.sum()/(len(r)/252)); return o
rows=[]
for n in [6,7]:
    r=run_cohorts(D,offsets=(0,20,40),n=n,rebal=60,cap_mode='daily')
    for ma in [5,10,15,20]:
        for cut in [0.0,0.1,0.2,0.3]:
            s=overlay(r,D.idx,'ma',ma=ma,cut=cut); o=m(r,s); o.update(name=f'N{n} MA{ma} cut{cut}',n=n,ma=ma,cut=cut); rows.append(o)
            print(f"N{n} MA{ma:2d} cut{cut:.1f} full {o['full_ann']*100:6.1f}/{o['full_mdd']*100:6.1f} "
                  f"pre {o['pre20_ann']*100:5.1f}/{o['pre20_mdd']*100:5.1f} "
                  f"test {o['test_ann']*100:5.1f}/{o['test_mdd']*100:5.1f} "
                  f"oos {o['oos_ann']*100:5.1f}/{o['oos_mdd']*100:5.1f} "
                  f"nETF {o['full_net']*100:5.1f}/{o['full_netmdd']*100:5.1f} turn{o['turn']:.0f}",flush=True)
pd.DataFrame(rows).to_csv('results/f1_exp5.csv',index=False)
print('saved',len(rows))
