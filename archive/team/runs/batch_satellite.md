# Direction-2 R30 + low-corr satellite (batch_satellite)

Date 2026-11-09. Workspace /Users/joker/coding/ashare-trade. Python .venv/bin/python.
Harness team/harness.py. Protocol team/PROTOCOL.md (R30, realistic cost+lot, t signal t+1 close, TP t-trigger t+1 close).
Window 2026-01-05~2026-11-04, base 2025-12-31. Main table = fresh (start empty 2026-01-05).
Reproduce: .venv/bin/python team/run_batch.py --file team/specs/batch_satellite.json --tag satellite
then .venv/bin/python team/runs/batch_satellite_analysis.py

## 1. Verdict: NEGATIVE - do not add satellite

- All 3 candidate families (low_vol20 / turnover / liq_lowvol, N10+N20, R30/none, main-board pool) are NEGATIVE in 2026 fresh (-10.2% to -18.6%). No qualified satellite exists.
- Correlations with core leg daily returns are 0.41-0.54 (<0.85, see S3): nominally low-correlation, but it is low correlation of negative-return legs. Combos only dilute: mdd improves ~1pp at a cost of total -30pp (80/20) / -43pp (70/30).
- Best 80/20 (turnover_N10) combo: total +72.4% / mdd -10.7% / 5/6 periods - still above Tier lines but NOTHING beats pure core (+102.1%/-11.4%/5/6). Both 70/30 turnover combos fall below the 60% total line (+57-59%).
- Phase sweep (-10/-5/0/+5/+10): combos never beat pure core in any phase. 2025 OOS combos are positive but strictly weaker than pure core.
- Honest negative per task rule: no hard-fitting. Pure core (amihud_60 N4/R30/TP45 e1.0) stays Tier A.

## 2. Single-leg results (team/runs/batch_satellite_results.csv)

- sat_core_e100 amihud_60 N4 R30/TP45 e1.0: fresh +102.1% / mdd -11.4% / 5/6 / monthly 7/10 / per-trade 62.5% / 2025 +137.7%/-11.3%/7/7 / turnover 0.89 = BASELINE
- sat_core_e090 e0.9: fresh +91.2% / mdd -9.6% / 5/6 / 2025 +121.1%/-10.1%/7/7 = alt core
- sat_lowvol_N10: fresh -18.6% / mdd -23.5% / 1/6 / 2025 +28.3% -> REJECT (mdd beyond -20%)
- sat_turnover_N10: fresh -10.2% / mdd -18.0% / 2/6 / monthly 4/10 / per-trade 38.3% / 2025 +84.9%/-11.6%/7/7 / turnover 0.94 -> candidate (mdd ok, return negative)
- sat_liqlowvol_N10: fresh -18.0% / mdd -21.2% / 1/6 / 2025 +32.5% -> REJECT
- sat_low_vol_N20: fresh -13.6% / mdd -20.5% / 1/6 / 2025 +23.1% -> REJECT
- sat_turnover_N20: fresh -11.0% / mdd -16.9% / 2/6 / monthly 5/10 / per-trade 36.4% / 2025 +61.9%/-11.7%/7/7 / turnover 0.87 -> candidate
- sat_liq_lowvol_N20: fresh -13.7% / mdd -19.4% / 1/6 / monthly 5/10 / per-trade 28.4% / 2025 +22.2%/-10.4%/5/7 / turnover 0.79 -> candidate

Selection rule (corr<0.85 AND own mdd>=-20%): PASS = turnover_N10, turnover_N20, liq_lowvol_N20.

## 3. Correlation matrix (2026 fresh daily returns, team/runs/batch_satellite_corr.csv)

- core vs lowvol_N10 0.41 / turnover_N10 0.54 / liqlowvol_N10 0.41 / lowvol_N20 0.41 / turnover_N20 0.50 / liqlowvol_N20 0.44. All < 0.85 (far from the >0.9 no-diversification case).
- But candidate legs correlate 0.74-0.95 with EACH OTHER: same risk exposure, no diversification among themselves.

## 4. Combo results (daily-weighted, simple rebalance to target weights; costs already in leg NAVs; inter-leg rebalance friction ignored = optimistic. team/runs/batch_satellite_combo.csv)

- core100_pure: total +102.1% / ann +141.6% / mdd -11.4% / periods 5/6 / monthly 7/10 / Calmar 12.44 / total-mdd-ratio 8.97 / vol 0.256 / sharpe 3.58
- core80/turnover_N10: +72.4% / +97.9% / -10.7% / 5/6 / 7/10 / Calmar 9.17 / ratio 6.78 / vol 0.229 / sharpe 3.11
- core70/turnover_N10: +59.1% / +79.0% / -10.3% / 5/6 / 7/10 / Calmar 7.65 / ratio 5.73
- core80/turnover_N20: +72.1% / +97.5% / -10.3% / 5/6 / 7/10 / Calmar 9.51 / ratio 7.03
- core70/turnover_N20: +58.7% / +78.4% / -9.7% / 5/6 / 7/10 / Calmar 8.06 / ratio 6.04
- core80/liq_lowvol_N20: +71.1% / +96.1% / -10.4% / 5/6 / 7/10 / Calmar 9.23 / ratio 6.83
- core70/liq_lowvol_N20: +57.3% / +76.5% / -10.0% / 5/6 / 7/10 / Calmar 7.68 / ratio 5.75

Combos vs pure core: total -30pp (80/20) / -43pp (70/30); mdd better by only 0.7-1.7pp; periods tied 5/6; Calmar strictly worse (12.4 -> 7.7-9.5). 70/30 turnover and liq_lowvol combos break the total>=60% line.

## 5. 2025 OOS (same params, continuous, team/runs/batch_satellite_combo_oos2025.csv)

- core100_pure_2025: +145.1% / -10.8% / 7/7 / monthly 8/12
- core80/turnover_N10_2025: +133.0% / -9.8% / 7/7 / 9/12
- core70/turnover_N10_2025: +127.0% / -9.9% / 7/7 / 10/12
- core80/turnover_N20_2025: +126.8% / -9.6% / 7/7 / 9/12
- core70/turnover_N20_2025: +118.0% / -9.7% / 7/7 / 9/12
- core80/liq_lowvol_N20_2025: +114.8% / -9.6% / 7/7 / 8/12
- core70/liq_lowvol_N20_2025: +100.9% / -9.5% / 7/7 / 9/12

OOS all positive with 7/7 periods (sat legs were positive in 2025 too, so drag is smaller); combos still strictly weaker than pure core - no adoption case.

## 6. Phase sensitivity (phase=-10/-5/0/+5/+10, fresh, team/runs/batch_satellite_combo_phase.csv)

- phase -10: pure +51.1%/-16.8%/5/6; combos +31.8-39.9% / mdd -13.3 to -16.8% / 5/6 (collapse together, no protection).
- phase -5: pure +98.9%/-13.8%/4/6; combos +60.9-74.4%.
- phase 0: pure +102.1%; combos +57.3-72.4% (see S4).
- phase +5: pure +87.6%/-16.9%/4/6; combos +48.0-63.4%.
- phase +10: pure +77.0%/-13.4%/4/5; combos +43.8-58.4%.
- Combos NEVER beat pure core total in any phase; mdd better by 0.5-2.6pp per phase while total lags by 15-30pp.
- PROTOCOL S11.2 Tier-A phase rule (>=3 phases passing all three): pure core passes total>=60% in 4/5 phases (-10 fails at +51.1%); 80/20 combos pass only 3-4 phases, 70/30 only 1-2 - satellite worsens phase robustness.

## 7. File list

- team/specs/batch_satellite.json - 8 specs (2 core + 6 satellite legs, main-board pool, realistic cost + lot)
- team/runs/batch_satellite_results.csv / batch_satellite_summary.md - run_batch main table (fresh)
- team/runs/batch_satellite_analysis.py - correlation + combo + OOS + phase script (reproduce)
- team/runs/batch_satellite_corr.csv - daily-return correlation matrix
- team/runs/batch_satellite_combo.csv - 80/20 and 70/30 combo metrics
- team/runs/batch_satellite_combo_oos2025.csv - 2025 OOS
- team/runs/batch_satellite_combo_phase.csv - phase sweep
- team/runs/batch_satellite.md - this report

## 8. Recommendation to Lead

1. Direction-2 is FALSIFIED within (R30 + main-board + lowvol/low-turnover/composite) families: all candidate legs negative in 2026; no low-correlation AND self-sound satellite exists.
2. To continue direction-2, switch candidate families (e.g. R30 + industry-neutral amihud60_neutral, or cross-R satellite such as R15 low-turnover leg) in a NEW batch; do not keep tuning N on this batch.
3. Pure core (amihud_60 N4/R30/TP45 e1.0, fresh +102.1%/-11.4%/5/6) stays Tier A; this batch does not challenge it.
