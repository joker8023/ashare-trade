# team/audit/out/ind_neutral_check.py — 行业中性腿字段来源与缺失处理说明(只读,不改harness)
# 行业字段来源: data/industry_map.pkl (DataFrame列 code/name/industry/industry_group),
#   harness.bundle.industry() 取 industry_group 按 codes 重排; 本批全用 industry_group(非细 industry)。
# 缺失处理: industry_map.pkl 本机共 5657 行, industry_group 无空值(0 nulls);
#   若某 code 缺失 → harness._industry_neutral 中该列组别为 NaN → 整列保持 NaN → _top_n 视为 -inf,
#   即缺行业票不可选(保守,不回退到全截面排序); 若整表为空则回退原因子排序。
# 中性化口径: 每日截面内按 industry_group 分组做 pct 排名(rank axis=1), 组间不可比, 只组内排序;
#   再与主板池(universe: 上市≥250d & adv20>5e6 & 市值5-30%分位 & 剔688/689/北交所/创业板)取交集选 TopN。
# 本脚本只读校验: 覆盖率/空值/基线三票(603580/603838/603261)分组归属, 不跑回测不写回测文件。
import pickle
import pandas as pd
m = pickle.load(open('data/industry_map.pkl','rb'))
px = pickle.load(open('data/pivots_long_clean.pkl','rb'))
codes = list(px['close'].columns)
print('industry rows:', len(m), 'null_group:', int(m['industry_group'].isna().sum()))
print('universe codes:', len(codes))
cov = m.set_index('code').reindex(codes)['industry_group']
print('coverage non-null:', int(cov.notna().sum()), '/', len(codes))
print('missing examples:', cov[cov.isna()].index.tolist()[:10])
for c in ['603580','603838','603261']:
    hit = m[m['code']==c][['code','name','industry','industry_group']]
    print(c, '->', hit.to_dict('records') if len(hit) else 'MISSING(该票将不可选)')
print('n_groups:', int(m['industry_group'].nunique()))
print(m['industry_group'].value_counts().head(10).to_string())
