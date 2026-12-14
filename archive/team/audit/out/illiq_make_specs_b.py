import json
BASE_SEL = {"size_range": [0.05, 0.3], "min_adv": 5000000, "exclude_star": True, "exclude_bj": True, "exclude_chinext": True, "price_min": None, "price_max": None, "params": {}}
WIN = {"warmup_start": "2024-01-01", "eval_start": "2026-01-05", "eval_end": "2026-11-04"}
COST = {"mode": "realistic", "one_way": 0.005, "capital": 50000, "lot_size": 100}
TIM = {"type": "none", "index": None, "ma": None, "out_asset": "cash"}

def spec(sid, group, sel_type, n, R, tp, notes):
    exit_cfg = {"trailing_stop": None, "fixed_stop": None, "take_profit": tp, "trailing_take": None, "max_hold_days": None, "stop_exec": "next"}
    sel = dict(BASE_SEL); sel.update({"type": sel_type, "n": n})
    return {"id": sid, "group": group, "selector": sel, "rebalance_days": R, "exit": exit_cfg, "timing": TIM, "portfolio": {"exposure": 1.0, "cash_asset": "cash", "fresh_start": True}, "cost": COST, "window": WIN, "phase": 0, "notes": notes}

# OC探针：门控(a)未触发，仅3个sanity点（覆盖最好total/最好mdd/基线同参），不跑全9宫格
specs = [
    spec("bIq_oc_N4_TP45", "oc_probe", "oc_illiq_60", 4, 30, 0.45, "OC_ILLIQ探针：基线同参N4/TP45，检验日内流动性是否复刻基线"),
    spec("bIq_oc_N4_TPnone", "oc_probe", "oc_illiq_60", 4, 30, None, "OC_ILLIQ探针：对标(a)最优N4TPnone，看无TP下OC是否反超"),
    spec("bIq_oc_N6_TP50", "oc_probe", "oc_illiq_60", 6, 30, 0.5, "OC_ILLIQ探针：对标(a)最好mdd档N6TP50，看mdd能否再压"),
]
with open("team/specs/batch_illiqu_b.json", "w") as f:
    json.dump(specs, f, ensure_ascii=False, indent=1)
print("wrote", len(specs))
