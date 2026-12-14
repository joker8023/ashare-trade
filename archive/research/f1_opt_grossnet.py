"""MA10 方案的成本复核：毛收益 vs 净收益（切换成本 0.4%/次）"""
import sys, os
import numpy as np, pandas as pd
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import risk_control as R
from research.f1_opt_engine import load_all, yearly, mdd, ann

D='results/attrib_2020_2022/'
base=pd.read_pickle(D+'base_rets.pkl')
idx = R._index_series('000852')

def scale_series(ma, cut):
    sig = (idx > idx.rolling(ma).mean()).shift(1)
    on = sig.reindex(base.index.union(idx.index)).ffill().reindex(base.index)
    return on.map({True:1.0, False:cut}).astype(float).fillna(1.0)

def gross_net(ma, cut, c_switch=0.004):
    sc = scale_series(ma, cut)
    sw = (sc.diff().abs() > 1e-9)
    g = base*sc
    cost = sw.astype(float)*c_switch
    n = g - cost
    return g, n, int(sw.sum())

rows=[]
for ma in [8,9,10,11,12,13,14,15,18,20]:
    for cut in [0.0,0.1,0.15,0.2,0.25,0.3,0.5]:
        g,n,ns = gross_net(ma,cut)
        yg, yn = yearly(g), yearly(n)
        rows.append({'ma':ma,'cut':cut,'switches':ns,'sw_per_yr':ns/15.6,
                     **{f'g{y}':yg[y] for y in range(2020,2027)},
                     **{f'n{y}':yn[y] for y in range(2020,2027)},
                     'ann_g':ann(g),'ann_n':ann(n),'mdd_g':mdd(g),'mdd_n':mdd(n)})
df=pd.DataFrame(rows)
df.to_csv('results/attrib_2020_2022/opt_grossnet.csv', index=False)

BASE_G,_ ,_= gross_net(15,0.2)
BYG=yearly(BASE_G)
_, BASE_N, _ = gross_net(15,0.2)
BYN=yearly(BASE_N)
print('基线 MA15/cut0.2: 毛 2020=%.2f%% 2022=%.2f%% ann=%.2f%% | 净 2020=%.2f%% 2022=%.2f%% ann=%.2f%%' % (
    BYG[2020]*100,BYG[2022]*100,ann(BASE_G)*100, BYN[2020]*100,BYN[2022]*100,ann(BASE_N)*100))
print()
KEEP=[2021,2023,2024,2025,2026]
print('=== 毛口径满足约束(2020/2022升, 表内其他年份不降)的参数 ===')
for _,r in df.iterrows():
    ok = all(r[f'g{y}']>=BYG[y]-1e-9 for y in KEEP) and r['g2020']>BYG[2020] and r['g2022']>BYG[2022]
    if ok:
        net_ok = all(r[f'n{y}']>=BYN[y]-1e-9 for y in KEEP) and r['n2020']>BYN[2020] and r['n2022']>BYN[2022]
        print(f"  MA{int(r['ma'])}/cut{r['cut']:.2f}: 切换{r['switches']}次 毛 2020={r['g2020']*100:.2f}% 2022={r['g2022']*100:.2f}% ann={r['ann_g']*100:.2f}% | "
              f"净 2020={r['n2020']*100:.2f}% 2022={r['n2022']*100:.2f}% ann={r['ann_n']*100:.2f}% | 净口径也满足={net_ok}")
print()
print('=== 净口径同时满足的（若存在）===')
found=False
for _,r in df.iterrows():
    if all(r[f'n{y}']>=BYN[y]-1e-9 for y in KEEP) and r['n2020']>BYN[2020] and r['n2022']>BYN[2022]:
        found=True
        print(f"  MA{int(r['ma'])}/cut{r['cut']:.2f}: 切换{r['switches']} 净 2020={r['n2020']*100:.2f}% 2022={r['n2022']*100:.2f}% ann_n={r['ann_n']*100:.2f}%")
if not found: print('  无')
