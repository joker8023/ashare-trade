"""1万本金 + 100股整手约束下 F1 的真实可实现收益（对比理想等权）"""
import sys, os
import numpy as np, pandas as pd
from pathlib import Path
BASE=Path('/Users/joker/coding/ashare-trade'); os.chdir(BASE)
sys.path.insert(0, str(BASE))
import risk_control as R
from research.f1_opt_engine import load_all, yearly, mdd, ann

P,C,ADV20,SEASONED,FAC = load_all()
D='results/attrib_2020_2022/'
picks=pd.read_csv(D+'picks.csv'); picks['rebal']=pd.to_datetime(picks['rebal'])
picks['buy']=pd.to_datetime(picks['buy']); picks['sell']=pd.to_datetime(picks['sell'])
picks['code']=picks['code'].astype(str).str.zfill(6)

def simulate(capital, N=4, lot=100, cost=0.005):
    """按真实手数建仓；买不起的票资金留现金；返回逐期组合收益"""
    out=[]
    for rebal, grp in picks.groupby('rebal'):
        t=grp['buy'].iloc[0]; t2=grp['sell'].iloc[0]
        codes=list(grp['code'])
        px=[]; 
        for cd in codes:
            v = C.loc[t, cd] if cd in C.columns else np.nan
            px.append(v)
        px=np.array(px, float)
        ok = ~np.isnan(px)
        if ok.sum()==0: continue
        # 目标：等权；按整手取整
        target = capital/max(N, len(codes))
        shares=np.zeros(len(codes))
        for i in range(len(codes)):
            if not ok[i]: continue
            n = int(np.floor(target/px[i]/lot))*lot
            shares[i]=n
        # 每只实际市值
        mv = shares*px
        invested = mv.sum()
        if invested<=0: continue
        # 期末市值
        end=[]
        for i,cd in enumerate(codes):
            if shares[i]<=0: end.append(0.0); continue
            p1 = C.loc[t2, cd] if (t2 in C.index and cd in C.columns) else np.nan
            if np.isnan(p1) or np.isnan(px[i]): end.append(mv[i])
            else: end.append(shares[i]*p1)
        end=np.array(end)
        # 期收益 = (期末总市值 + 未投现金 - 本金) / 本金
        cash = capital - invested
        ret = (end.sum()+cash-capital)/capital
        out.append({'rebal':rebal,'ret':ret,'invested':invested,'cash_ratio':cash/capital,
                    'n_filled':int((shares>0).sum()),'max_price':np.nanmax(px)})
    return pd.DataFrame(out)

print('=== 1万 / 2万 / 5万 本金，N=4，100股整手 ===')
res={}
for cap in [10000, 20000, 50000]:
    df=simulate(cap)
    r=df.set_index('rebal')['ret']
    # 按 60 日持有期对齐到日频（用每期收益复利近似年度）
    per_year = {}
    for _,row in df.iterrows():
        y=row['rebal'].year
        per_year.setdefault(y,[]).append(1+row['ret'])
    ann_ret={y:np.prod(v)-1 for y,v in per_year.items()}
    res[cap]=ann_ret
    print(f'本金 {cap:>6d}: 平均未投现金 {df["cash_ratio"].mean()*100:5.1f}% | '
          f'平均建满只数 {df["n_filled"].mean():.2f}/4 | 建满率 {(df["n_filled"]==4).mean()*100:4.0f}%')
ideal=pd.read_csv(D+'periods.csv'); ideal['rebal']=pd.to_datetime(ideal['rebal'])
iy={}
for _,row in ideal.iterrows():
    iy.setdefault(row['rebal'].year,[]).append(1+row['port_ret'])
ideal_ann={y:np.prod(v)-1 for y,v in iy.items()}
print()
print('%-6s %10s %10s %10s %10s' % ('年份','理想等权','1万','2万','5万'))
for y in sorted(ideal_ann):
    if y<2019: continue
    print('%-6d %9.2f%% %9.2f%% %9.2f%% %9.2f%%' % (y, ideal_ann[y]*100,
        res[10000].get(y,np.nan)*100, res[20000].get(y,np.nan)*100, res[50000].get(y,np.nan)*100))
print()
print('=== 买不起的期数（有票 1 手都买不起）===')
for cap in [10000,20000]:
    df=simulate(cap)
    miss = df[df['n_filled']<4]
    print(f'  本金 {cap}: {len(miss)}/{len(df)} 期有票买不满; 其中只买到 2 只以下的 {int((df["n_filled"]<3).sum())} 期; '
          f'最高股价中位 {df["max_price"].median():.1f} 元')
