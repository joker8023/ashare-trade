import json
BASE_SEL = {"size_range": [0.05, 0.3], "min_adv": 5000000, "exclude_star": True, "exclude_bj": True, "exclude_chinext": True, "price_min": None, "price_max": None, "params": {}}
WIN = {"warmup_start": "2024-01-01", "eval_start": "2026-01-05", "eval_end": "2026-11-04"}
COST = {"mode": "realistic", "one_way": 0.005, "capital": 50000, "lot_size": 100}
TIM = {"type": "none", "index": None, "ma": None, "out_asset": "cash"}

def spec(sid, group, sel_type, n, R, tp, exposure, notes):
    exit_cfg = {"trailing_stop": None, "fixed_stop": None, "take_profit": tp, "trailing_take": None, "max_hold_days": None, "stop_exec": "next"}
    sel = dict(BASE_SEL); sel.update({"type": sel_type, "n": n})
    return {"id": sid, "group": group, "selector": sel, "rebalance_days": R, "exit": exit_cfg, "timing": TIM, "portfolio": {"exposure": exposure, "cash_asset": "cash", "fresh_start": True}, "cost": COST, "window": WIN, "phase": 0, "notes": notes}

specs = []
# baseline rerun (same process/factors registered but amihud_60 native)
specs.append(spec("bIq_base_N4_TP45", "baseline", "amihud_60", 4, 30, 0.45, 1.0, "基线复刻 amihud_60 N4/R30/TP45/e1.0 主板池 fresh现实费率 phase0，与FINAL_REPORT收益型同参"))
for n in (4, 5, 6):
    for tp, tag in ((0.45, "TP45"), (0.5, "TP50"), (None, "TPnone")):
        sid = f"bIq_down_N{n}_{tag}"
        specs.append(spec(sid, "illiq_down_R30", "illiq_down_60", n, 30, tp, 1.0, f"ILLIQ-(下跌日amihud60,上涨日权重0) N{n}/R30/{tag}/e1.0 主板池 fresh现实费率 phase0"))
with open("team/specs/batch_illiqu_a.json", "w") as f:
    json.dump(specs, f, ensure_ascii=False, indent=1)
print("wrote", len(specs), "specs to team/specs/batch_illiqu_a.json")
for s in specs:
    print(s["id"], s["selector"]["type"], s["selector"]["n"], s["exit"]["take_profit"])
