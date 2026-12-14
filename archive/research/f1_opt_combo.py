"""F1 优化：组合搜索（N × 择时 × 止损 × 板块上限），目标: 2020/2022 双升且其他年份不降"""
import sys, os, itertools, json
import numpy as np, pandas as pd
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import risk_control as R
from research.f1_opt_engine import load_all, board_of, yearly, mdd, ann
from research.f1_opt_detail import run3

BASE = R.apply_index_filter(run3(), ma=15, cut=0.2, index_code='000852')[0]
BY = yearly(BASE)
print('基线 2020=%.2f%% 2022=%.2f%% ann=%.2f%%' % (BY[2020]*100, BY[2022]*100, ann(BASE)*100), flush=True)

# 1) 先生成所有 base 序列（受 n / stop / board_cap 影响）
bases = {}
for n in [4,5,6]:
    for stop in [None, 0.25, 0.30]:
        for bc in [None, 2]:
            key=(n,stop,bc)
            try:
                bases[key] = run3(n=n, stop=stop, board_cap=bc)
            except Exception as e:
                pass
print('base 变体', len(bases), flush=True)

# 2) 对每个 base 套不同择时，检查约束
rows=[]
for key, r in bases.items():
    for ma in [10,12,15,18,20,25]:
        for cut in [0.0,0.1,0.2,0.3,0.5]:
            t = R.apply_index_filter(r, ma=ma, cut=cut, index_code='000852')[0]
            yy = yearly(t)
            if 2020 not in yy or 2022 not in yy: continue
            others=[y for y in yy if y not in (2020,2022) and y in BY]
            viol=[y for y in others if yy[y] < BY[y]-1e-9]
            rows.append({'n':key[0],'stop':key[1],'bc':key[2],'ma':ma,'cut':cut,
                         'y2020':yy[2020],'y2022':yy[2022],
                         'd2020':yy[2020]-BY[2020],'d2022':yy[2022]-BY[2022],
                         'n_viol':len(viol),'viol':','.join(map(str,viol)),
                         'worst':min(yy[y]-BY[y] for y in others),
                         'ann':ann(t),'mdd':mdd(t)})
df=pd.DataFrame(rows)
df.to_csv('results/attrib_2020_2022/opt_combo.csv', index=False)
print('组合数', len(df), flush=True)
pd.set_option('display.width',260)

print()
print('=== 满足"2020/2022 双升 + 其他年份全不降"的组合 ===')
z = df[(df.d2020>0)&(df.d2022>0)&(df.n_viol==0)]
if len(z):
    print(z.assign(**{c:(z[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','worst','ann','mdd']}).to_string(index=False))
else:
    print('无（0 个）')
print()
print('=== 违反年数最少的组合（且双升）===')
ok = df[(df.d2020>0)&(df.d2022>0)].sort_values(['n_viol','worst'], ascending=[True,False])
print(ok.head(15).assign(**{c:(ok.head(15)[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','worst','ann','mdd']}).to_string(index=False))
print()
print('=== 按全期年化排序（且双升）===')
print(ok.head(0).to_string())
top = df[(df.d2020>0)&(df.d2022>0)].sort_values('ann',ascending=False).head(10)
print(top.assign(**{c:(top[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','worst','ann','mdd']}).to_string(index=False))
