"""小资金方案对比：N=3 / 首手成本过滤 / 剩余现金按比例加仓"""
import sys, os
import numpy as np, pandas as pd
from pathlib import Path
BASE=Path('/Users/joker/coding/ashare-trade'); os.chdir(BASE); sys.path.insert(0, str(BASE))
import risk_control as R
from research.f1_opt_engine import load_all, board_of, yearly, mdd, ann

P,C,ADV20,SEASONED,FAC = load_all()
def picks_with_filter(n=4, max_price=None, size=(0.02,0.15), min_adv=5e6):
    dates=C.index; cap=C*P['shares']; out={}
    for i in range(300, len(dates)-62, 60):
        t=dates[i]
        valid = SEASONED.loc[t] & (ADV20.loc[t]>min_adv) & C.loc[t].notna() & FAC.loc[t].notna()
        cp_=cap.loc[t]; lo,hi=cp_.quantile(size[0]),cp_.quantile(size[1])
        valid &= ((cp_>=lo)&(cp_<=hi)).fillna(False)
        if max_price is not None:
            valid &= (C.loc[t]<=max_price).fillna(False)
        pool=valid[valid].index
        if len(pool)<n: continue
        out[t]=list(FAC.loc[t,pool].nlargest(n).index)
    return out

def sim(pk, capital, lot=100, invest_leftover=True):
    rows=[]
    for t, codes in pk.items():
        i=C.index.get_loc(t); t1=C.index[i+1]; t2=C.index[min(i+61,len(C.index)-1)]
        px=np.array([C.loc[t1,c] if c in C.columns else np.nan for c in codes], float)
        ok=~np.isnan(px)
        if ok.sum()==0: continue
        n=max(ok.sum(),1); target=capital/n
        sh=np.zeros(len(codes))
        for j in range(len(codes)):
            if not ok[j]: continue
            sh[j]=int(np.floor(target/px[j]/lot))*lot
        mv=sh*px; inv=mv.sum()
        if inv<=0: continue
        cash=capital-inv
        # 期末
        end=np.zeros(len(codes))
        for j,c in enumerate(codes):
            if sh[j]<=0: continue
            p1=C.loc[t2,c] if (t2 in C.index and c in C.columns) else np.nan
            end[j]= sh[j]*(p1 if not np.isnan(p1) else px[j])
        if invest_leftover and cash>0:
            # 剩余现金按已买入市值比例加仓（近似：按比例放大收益）
            base_ret=(end.sum()-inv)/inv if inv>0 else 0.0
            ret=(end.sum()+cash-capital)/capital
            ret_l=(1+base_ret)-1  # 全仓等效
            rows.append({'rebal':t,'ret':ret,'ret_full':base_ret,'cash':cash/capital,'nf':int((sh>0).sum())})
        else:
            rows.append({'rebal':t,'ret':(end.sum()+cash-capital)/capital,'ret_full':(end.sum()-inv)/inv if inv>0 else 0.0,
                         'cash':cash/capital,'nf':int((sh>0).sum())})
    return pd.DataFrame(rows)

def annual(df, col='ret'):
    d={}
    for y,g in df.groupby(df['rebal'].dt.year):
        d[y]=np.prod(1+g[col])-1
    return d

base_pk = picks_with_filter(4)
print('=== 方案对比（期收益按年复利，基准 100 股整手）===')
print('%-30s %6s %6s %8s %8s %8s %8s' % ('方案','空转','建满','2020','2022','2025','2026'))
rows=[]
for name, pk, N, cap in [
    ('理想等权(无约束)', base_pk, 4, 10**9),
    ('N=4 / 1万', base_pk, 4, 10000),
    ('N=4 / 2万', base_pk, 4, 20000),
    ('N=3 / 1万', picks_with_filter(3), 3, 10000),
    ('N=4+首手<=25元 / 1万', picks_with_filter(4, max_price=25.0), 4, 10000),
    ('N=4+首手<=20元 / 1万', picks_with_filter(4, max_price=20.0), 4, 10000),
]:
    df=sim(pk,cap); a=annual(df)
    print('%-30s %5.1f%% %5.2f %8.2f%% %8.2f%% %8.2f%% %8.2f%%' % (
        name, df['cash'].mean()*100, df['nf'].mean(), a.get(2020,np.nan)*100,
        a.get(2022,np.nan)*100, a.get(2025,np.nan)*100, a.get(2026,np.nan)*100))
    rows.append((name,a))
print()
print('=== 首手过滤对全期收益的影响（理想等权口径）===')
for cap_px in [None, 30.0, 25.0, 20.0]:
    pk=picks_with_filter(4, max_price=cap_px); df=sim(pk,10**9); a=annual(df)
    tot=np.prod([1+a[y] for y in sorted(a)])-1
    print('  首手上限 %-6s 累计 %.0f%% 2020 %.1f%% 2022 %.1f%% 2025 %.1f%%' % (
        ('无' if cap_px is None else f'{cap_px:.0f}元'), tot*100, a.get(2020,0)*100, a.get(2022,0)*100, a.get(2025,0)*100))
