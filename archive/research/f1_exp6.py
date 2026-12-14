"""Experiment 6: hysteresis / confirmation on 3-cohort N6/N7."""
import sys
import numpy as np, pandas as pd
sys.path.insert(0, '.')
from research.f1_lab import Data, run_cohorts, overlay, ma_scale, ma_scale_confirm, stats, slice_stats, evaluate

D=Data()
P={'full':('2011-04-07','2026-12-04'),'pre20':('2011-04-07','2019-12-31'),
   'train':('2020-01-01','2023-06-30'),'test':('2023-07-01','2024-12-31'),
   'oos':('2025-01-01','2026-12-04')}
def m(r,s,tc=0.001):
    g,n,t=evaluate(r,s,tc); o={}
    for k,(a,b) in P.items():
        x=slice_stats(g,a,b); y=slice_stats(n,a,b)
        o[k+'_ann']=x['ann']; o[k+'_mdd']=x['mdd']; o[k+'_net']=y['ann']; o[k+'_netmdd']=y['mdd']
    o['turn']=float(t.sum()/(len(r)/252)); return o
rows=[]
def add(name,r,s):
    o=m(r,s); o['name']=name; rows.append(o)
    print(f"{name:34s} full {o['full_ann']*100:6.1f}/{o['full_mdd']*100:6.1f} "
          f"pre {o['pre20_ann']*100:5.1f}/{o['pre20_mdd']*100:5.1f} "
          f"train {o['train_ann']*100:5.1f}/{o['train_mdd']*100:5.1f} "
          f"test {o['test_ann']*100:5.1f}/{o['test_mdd']*100:5.1f} "
          f"oos {o['oos_ann']*100:5.1f}/{o['oos_mdd']*100:5.1f} "
          f"nETF {o['full_net']*100:5.1f}/{o['full_netmdd']*100:5.1f} turn{o['turn']:.0f}",flush=True)

for n in [6,7]:
    r=run_cohorts(D,offsets=(0,20,40),n=n,rebal=60,cap_mode='daily')
    for h in [0.0,0.005,0.01,0.015,0.02]:
        add(f'N{n} MA15 cut.2 hyst{h}', r, ma_scale(r,D.idx,ma=15,cut=0.2,hyst=h))
    for down,up in [(1,2),(1,3),(2,1),(2,2),(2,3)]:
        add(f'N{n} MA15 cut.2 conf{down}/{up}', r, ma_scale_confirm(r,D.idx,ma=15,cut=0.2,down=down,up=up))
    for down,up in [(1,2),(2,2)]:
        add(f'N{n} MA15 cut0 conf{down}/{up}', r, ma_scale_confirm(r,D.idx,ma=15,cut=0.0,down=down,up=up))
    add(f'N{n} MA20 cut.2 conf1/2', r, ma_scale_confirm(r,D.idx,ma=20,cut=0.2,down=1,up=2))
pd.DataFrame(rows).to_csv('results/f1_exp6.csv',index=False)
print('saved',len(rows))
