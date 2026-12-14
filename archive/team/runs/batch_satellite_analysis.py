"""Direction-2 R30+satellite: corr + 80/20 & 70/30 combos + OOS + phase."""
import sys, json
sys.path.insert(0, "team")
import numpy as np
import pandas as pd
import harness as H

EVAL = ("2026-01-05", "2026-11-04", "2025-12-31")
OOS = ("2025-01-01", "2025-12-31", "2024-12-31")
PHASES = [-10, -5, 0, 5, 10]
WTS = [0.8, 0.7]

specs = {s["id"]: s for s in json.load(open("team/specs/batch_satellite.json"))}
b = H.bundle()
nD = b.n_dates
dates = b.dates

def fresh_sim(spec, phase=0):
    cfg = H.normalize_spec(dict(spec, phase=phase))
    cfg_f = H.with_overrides(cfg, window={"warmup_start": cfg["window"]["eval_start"]})
    return cfg_f, H.run_sim(cfg_f)

def cont_sim(spec, phase=0):
    cfg = H.normalize_spec(dict(spec, phase=phase))
    return cfg, H.run_sim(cfg)

def win_slice(sim, s, e):
    ds, de = pd.Timestamp(s), pd.Timestamp(e)
    sp = max(int(np.searchsorted(dates, ds, "left")), sim["sim_start"])
    ep = min(int(np.searchsorted(dates, de, "right") - 1), sim["ev_end"])
    return sp, ep

def ret_series(sim, s, e):
    ds, de = pd.Timestamp(s), pd.Timestamp(e)
    dd = dates[(dates >= ds) & (dates <= de)]
    vals = sim["equity"].reindex(dd).astype(float)
    vals = vals.ffill().fillna(1.0)
    r = vals.pct_change().fillna(0.0)
    r = r.replace([np.inf, -np.inf], 0.0).fillna(0.0)
    return r

def combo_metrics(eq_curve, idx_dates, rebal, trades, cfg, s, e, bd, ref_sim):
    eq_full = np.full(nD, np.nan)
    sp = int(np.searchsorted(dates, idx_dates[0], "left"))
    eq_full[sp - 1] = 1.0
    eq_full[sp:sp + len(eq_curve)] = eq_curve
    fake = {"eq_full": eq_full, "sim_start": sp - 1, "ev_end": sp + len(eq_curve) - 1,
            "rebal": rebal, "trades": trades,
            "cost_full": ref_sim["cost_full"], "expo_full": ref_sim["expo_full"],
            "nhold_full": ref_sim["nhold_full"], "starhold_full": ref_sim["starhold_full"]}
    return H._window_metrics(fake, s, e, bd, cfg)

CORE = "sat_core_e100"
SATS = ["sat_lowvol_N10", "sat_turnover_N10", "sat_liqlowvol_N10",
        "sat_low_vol_N20", "sat_turnover_N20", "sat_liq_lowvol_N20"]

fresh = {}
for sid in [CORE] + SATS:
    fresh[sid] = fresh_sim(specs[sid])
s, e, bd = EVAL
R = {}
for sid, (cfg_f, sim) in fresh.items():
    R[sid] = ret_series(sim, s, e)
R = pd.DataFrame(R).dropna()
names = [CORE] + SATS
M = np.column_stack([R[k].to_numpy() for k in names])
corr = pd.DataFrame(np.corrcoef(M.T), index=names, columns=names)
corr.to_csv("team/runs/batch_satellite_corr.csv")
print(corr.round(4).to_string())

res = pd.read_csv("team/runs/batch_satellite_results.csv", index_col="id")
qual = []
for sid in SATS:
    c = float(corr.loc[CORE, sid])
    mdd = float(res.loc[sid, "fresh_mdd"])
    tot = float(res.loc[sid, "fresh_total"])
    ok = (c < 0.85) and (mdd >= -0.20)
    print(sid + ": corr=" + str(round(c, 4)) + " fresh_total=" + str(round(tot, 4)) +
          " fresh_mdd=" + str(round(mdd, 4)) + " -> " + ("PASS" if ok else "REJECT"))
    if ok:
        qual.append(sid)
print("QUALIFIED: " + str(qual))

cfg_core, sim_core = fresh[CORE]
rows = []
dd_core = R.index
sp_c = int(np.searchsorted(dates, dd_core[0], "left"))
rb_core = [r for r in sim_core["rebal"]]
rc_all = R[CORE].to_numpy()
for sid in qual:
    rc = rc_all
    rs = R[sid].to_numpy()
    dd = dd_core
    rb = rb_core
    tr = pd.concat([sim_core["trades"], fresh[sid][1]["trades"]], ignore_index=True)
    for w in WTS:
        curve = np.cumprod(1 + w * rc + (1 - w) * rs)
        m = combo_metrics(curve, dd, rb, tr, cfg_core, s, e, bd, sim_core)
        rows.append({"combo": "core" + str(int(w * 100)) + "/" + sid.replace("sat_", ""),
                     "w_core": w, "sat": sid, "total": m.get("total"), "ann": m.get("ann"),
                     "mdd": m.get("mdd"), "win_period": m.get("win_period"),
                     "n_periods": m.get("n_periods"), "win_month": m.get("win_month"),
                     "calmar": m.get("calmar"),
                     "calmar_tm": (m.get("total") / abs(m.get("mdd"))),
                     "vol": m.get("vol"), "sharpe": m.get("sharpe")})
m0 = combo_metrics(np.cumprod(1 + R[CORE].to_numpy()), dd_core, rb_core, sim_core["trades"],
                   cfg_core, s, e, bd, sim_core)
rows.append({"combo": "core100_pure", "w_core": 1.0, "sat": "-",
             "total": m0.get("total"), "ann": m0.get("ann"), "mdd": m0.get("mdd"),
             "win_period": m0.get("win_period"), "n_periods": m0.get("n_periods"),
             "win_month": m0.get("win_month"), "calmar": m0.get("calmar"),
             "calmar_tm": m0.get("total") / abs(m0.get("mdd")),
             "vol": m0.get("vol"), "sharpe": m0.get("sharpe")})
combo_df = pd.DataFrame(rows)
combo_df.to_csv("team/runs/batch_satellite_combo.csv", index=False)
print(combo_df.round(4).to_string(index=False))

cont = {}
for sid in [CORE] + qual:
    cont[sid] = cont_sim(specs[sid])
so, eo, bdo = OOS
oos_rows = []
for sid in qual:
    cfg_cc, sim_cc = cont[CORE]
    sim_cs = cont[sid][1]
    Ro = pd.DataFrame({"c": ret_series(sim_cc, so, eo), "d": ret_series(sim_cs, so, eo)}).dropna()
    rc, rs, dd = Ro["c"].to_numpy(), Ro["d"].to_numpy(), Ro.index
    rb = sim_cc["rebal"]
    tr = pd.concat([sim_cc["trades"], sim_cs["trades"]], ignore_index=True)
    for w in WTS:
        curve = np.cumprod(1 + w * rc + (1 - w) * rs)
        m = combo_metrics(curve, dd, rb, tr, cfg_cc, so, eo, bdo, sim_cc)
        oos_rows.append({"combo": "core" + str(int(w * 100)) + "/" + sid.replace("sat_", "") + "_2025",
                         "total_2025": m.get("total"), "mdd_2025": m.get("mdd"),
                         "win_period_2025": m.get("win_period"), "n_periods": m.get("n_periods"),
                         "win_month_2025": m.get("win_month")})
    m = combo_metrics(np.cumprod(1 + rc), dd, rb, sim_cc["trades"], cfg_cc, so, eo, bdo, sim_cc)
    oos_rows.append({"combo": "core100_pure_2025", "total_2025": m.get("total"),
                     "mdd_2025": m.get("mdd"), "win_period_2025": m.get("win_period"),
                     "n_periods": m.get("n_periods"), "win_month_2025": m.get("win_month")})
oos_df = pd.DataFrame(oos_rows)
oos_df.to_csv("team/runs/batch_satellite_combo_oos2025.csv", index=False)
print(oos_df.round(4).to_string(index=False))

ph_rows = []
for ph in PHASES:
    sc = {}
    for sid in [CORE] + qual:
        c, sm = fresh_sim(specs[sid], phase=ph)
        sc[sid] = (c, sm, ret_series(sm, s, e))
    c0, sm0, rcore = sc[CORE]
    Rp = pd.DataFrame({k: v[2] for k, v in sc.items()}).dropna()
    rc, dd = Rp[CORE].to_numpy(), Rp.index
    rb = sm0["rebal"]
    for sid in qual:
        sm = sc[sid][1]
        rs = Rp[sid].to_numpy()
        tr = pd.concat([sm0["trades"], sm["trades"]], ignore_index=True)
        for w in WTS:
            curve = np.cumprod(1 + w * rc + (1 - w) * rs)
            m = combo_metrics(curve, dd, rb, tr, c0, s, e, bd, sm0)
            ph_rows.append({"phase": ph, "combo": "core" + str(int(w * 100)) + "/" + sid.replace("sat_", ""),
                            "total": m.get("total"), "mdd": m.get("mdd"),
                            "win_period": m.get("win_period")})
    m = combo_metrics(np.cumprod(1 + rc), dd, rb, sm0["trades"], c0, s, e, bd, sm0)
    ph_rows.append({"phase": ph, "combo": "core100_pure", "total": m.get("total"),
                    "mdd": m.get("mdd"), "win_period": m.get("win_period")})
ph_df = pd.DataFrame(ph_rows)
ph_df.to_csv("team/runs/batch_satellite_combo_phase.csv", index=False)
print(ph_df.round(4).to_string(index=False))
print("OK")
