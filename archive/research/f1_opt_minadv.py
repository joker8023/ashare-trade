"""F1 优化：流动性下限 min_adv 扫描（针对 2020 超低流动性票）+ 组合"""
import sys, os
import numpy as np, pandas as pd
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import risk_control as R
from research.f1_opt_engine import load_all, board_of, yearly, mdd, ann
from research.f1_opt_detail import run3, timed

BASE = timed(run3()); BY = yearly(BASE)
print('基线 2020=%.2f%% 2022=%.2f%% ann=%.2f%% mdd=%.2f%%' % (BY[2020]*100,BY[2022]*100,ann(BASE)*100,mdd(BASE)*100))
print()
rows=[]
for adv in [5e6, 8e6, 1.0e7, 1.5e7, 2.0e7, 3.0e7, 5.0e7]:
    r = run3(min_adv=adv); t = timed(r); yy = yearly(t)
    others=[y for y in yy if y not in (2020,2022) and y in BY]
    viol=[y for y in others if yy[y] < BY[y]-1e-9]
    rows.append({'min_adv':adv/1e6,'y2020':yy[2020],'y2022':yy[2022],
                 'd2020':yy[2020]-BY[2020],'d2022':yy[2022]-BY[2022],
                 'n_viol':len(viol),'viol_years':','.join(map(str,viol)),
                 'worst':min(yy[y]-BY[y] for y in others),'ann':ann(t),'mdd':mdd(t)})
    print(f'min_adv={adv/1e6:5.1f}百万  2020={yy[2020]*100:7.2f}% 2022={yy[2022]*100:7.2f}% '
          f'd20={rows[-1]["d2020"]*100:+6.2f} d22={rows[-1]["d2022"]*100:+6.2f} '
          f'viol={len(viol):2d}[{rows[-1]["viol_years"]}] worst={rows[-1]["worst"]*100:+7.2f} ann={ann(t)*100:6.2f}%', flush=True)
pd.DataFrame(rows).to_csv('results/attrib_2020_2022/opt_minadv.csv', index=False)
