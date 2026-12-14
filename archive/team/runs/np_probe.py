import json, sys
sys.path.insert(0, 'team')
import pandas as pd, numpy as np
import harness as H
specs = json.load(open('team/specs/batch_narrowpool.json'))
for sp in specs:
    cfg = H.normalize_spec(sp)
    cfg_f = H.with_overrides(cfg, window={'warmup_start': cfg['window']['eval_start']})
    sim = H.run_sim(cfg_f)
    dates = H.bundle().dates
    ev0 = pd.Timestamp(cfg['window']['eval_start'])
    tr = sim['trades']
    tr26 = tr[pd.to_datetime(tr['entry_date']) >= ev0]
    fills = tr26.groupby('entry_pos').size().to_dict()
    rb = [x for x in sim['rebal'] if dates[x['pos']] >= ev0 and x.get('on')]
    skips, evts = 0, 0
    for x in rb:
        f = int(fills.get(x['pos'], 0))
        s = max(0, x['n_picks'] - f)
        skips += s
        evts += 1
    g = tr26.groupby('code')['pnl'].sum().sort_values(ascending=False)
    tot = tr26['pnl'].sum()
    top3 = [(c, round(float(v), 1), round(float(v / tot), 3) if tot else 0) for c, v in g.head(3).items()]
    print(sp['id'] + ': events=' + str(evts) + ' skipped=' + str(skips) + ' avg_skip=' + format(skips / max(evts, 1), '.2f') + ' top3=' + str(top3))
