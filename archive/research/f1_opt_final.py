"""
F1 优化最终方案：自适应择时（波动分位切换快慢均线）
=====================================================
规则（无未来函数，全部用 t-1 及以前数据）:
  1. 计算中证1000 的 120 日已实现波动率（年化）
  2. 阈值 = 该波动率序列的扩张分位 60%（min_periods=250）
  3. 需连续 5 个交易日高于阈值，才认定为"高波动状态"
  4. 高波动状态 -> 用 MA12 择时（快线，止损更及时）；否则 -> 用 MA15 择时（慢线，少鞭打）
  5. 择时口径不变：指数收盘 < 均线 -> 仓位 20%，否则 100%

用法:
  .venv/bin/python research/f1_opt_final.py          # 输出对比表
  .venv/bin/python research/f1_opt_final.py --json   # JSON
"""
import sys, os, json, argparse
import numpy as np, pandas as pd
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import risk_control as R
from research.f1_opt_engine import yearly, mdd, ann

D='results/attrib_2020_2022/'
WIN, Q, CONF, FAST, SLOW, CUT = 120, 0.60, 5, 12, 15, 0.2

def scale_of(ma, cut, index):
    sig=(index>index.rolling(ma).mean()).shift(1)
    return sig

def build_scale(base, idx, win=WIN, q=Q, conf=CONF, fast=FAST, slow=SLOW, cut=CUT):
    i = idx.reindex(base.index.union(idx.index)).ffill()
    vol = (i.pct_change().rolling(win).std()*np.sqrt(252)).shift(1).reindex(base.index).ffill()
    thr = vol.expanding(min_periods=250).quantile(q)
    regime = (vol>thr).astype(float).rolling(conf).min().fillna(0).astype(bool)
    def sc(ma):
        s = (i>i.rolling(ma).mean()).shift(1).reindex(base.index)
        return s.map({True:1.0, False:cut}).astype(float).fillna(1.0)
    return pd.Series(np.where(regime.values, sc(fast).values, sc(slow).values), index=base.index)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--json',action='store_true'); a=ap.parse_args()
    base=pd.read_pickle(D+'base_rets.pkl'); idx=R._index_series('000852')
    S15=(idx.reindex(base.index.union(idx.index)).ffill() > idx.reindex(base.index.union(idx.index)).ffill().rolling(15).mean()).shift(1).reindex(base.index).map({True:1.0,False:0.2}).astype(float).fillna(1.0)
    Snew=build_scale(base, idx)
    res={}
    for name,S in [('基线 MA15/cut0.2',S15),('自适应方案',Snew)]:
        g=base*S; turn=S.diff().abs().fillna(0)
        y=yearly(g)
        res[name]={'yearly':{int(k):float(v) for k,v in y.items()},
                   'ann':ann(g),'mdd':mdd(g),'turnover_pa':float(turn.sum()/15.6),
                   'net_ann_0.1pct':ann(g-turn*0.001),
                   'net_ann_0.4pct':ann(g-turn*0.004)}
    if a.json: print(json.dumps(res,ensure_ascii=False,indent=2)); return
    df=pd.DataFrame({k:v['yearly'] for k,v in res.items()})*100
    for tag in ['ann','mdd','turnover_pa','net_ann_0.1pct','net_ann_0.4pct']:
        df.loc[tag]={k:v[tag]*100 if tag!='turnover_pa' else v[tag] for k,v in res.items()}
    pd.set_option('display.width',200)
    print(df.round(2).to_string())
    print()
    print('相对基线变化 (pp):')
    for y in sorted(res['基线 MA15/cut0.2']['yearly']):
        d=(res['自适应方案']['yearly'][y]-res['基线 MA15/cut0.2']['yearly'][y])*100
        print(f'  {y}: {d:+7.2f}pp' + ('  <-- 下降' if d<-0.01 else ''))

if __name__=='__main__': main()
