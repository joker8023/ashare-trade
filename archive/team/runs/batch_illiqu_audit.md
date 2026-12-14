# Direction One Audit: improved Amihud (ILLIQ-minus and OC_ILLIQ) R30/R7 backtest

> Status: NOT QUALIFIED, NOT RECOMMENDED (auditor view, pending Lead ruling). Conclusion first, no exaggeration.
> Caliber: primary = fresh (start empty 2026-01-05) + realistic fees (commission 0.025 pct min 5 CNY + stamp 0.05 pct sell + transfer 0.001 pct + slip 0.2 pct/side) + 50k capital + 100-share lots + signal-t fill-t+1-close + stop/take trigger-t fill-t+1-close + main-board pool (excl 688/689/BE 4-8-920 heads/CHINEXT 300-301-302) + phase 0, window 2026-01-05 to 2026-11-04 base 2025-12-31.
> harness reused read-only, original untouched; new factors in `team/audit/out/illiq_factor_60.py`. harness md5 = 639cbc61 (differs from batch_008 era, but baseline replication error <0.1pp, see s1).

## 0. Conclusion (read this first)

1. (a) ILLIQ-minus (Amihud_60 on down days only, up days weight 0) across the 9-spec R30 main grid: NOT ONE meets total-no-worse AND mdd-or-top3-better. Best N4/TPnone (fresh +76.18 pct) trails baseline (+102.07 pct) by 25.9pp, mdd worse by 2.4pp (-13.81 vs -11.38 pct), top3 worse by 24.3pp (86.14 vs 61.89 pct). Other 8 trail by 37.8-58.9pp. Gate (a)-effective NOT triggered.
2. (b) OC_ILLIQ (intraday open-close version): per protocol only 3 probes (gate untriggered, no full grid), also no improvement. Best N4/TPnone (+71.10 pct) trails by 31.0pp with mdd -20.49 pct BREACHING the 15 pct line; N4/TP45 (+68.06 pct, 66.7 pct segment-win) trails on all three lines; N6/TP50 mdd (-12.15 pct) and top3 (59.22 pct) slightly better but total only +53.45 pct (fresh<60 pct, disqualified). Cross-phase OC beats baseline total only in isolated phases (e.g. ph+10 N4TPnone +81.11 vs +76.95 pct) with mdd -15.94 pct breached. No clean win.
3. Concentration: new factors WORSE than baseline. Excluding 2026 PnL Top3 (fresh realistic rerun): baseline +102.07 to +38.32 pct (retention 37.5 pct), ILLIQ-minus N4TPnone +76.18 to +28.46 pct (37.4 pct), N6TPnone +62.22 to +15.60 pct (25.1 pct). All three CONCENTRATION_RISK (retention <50 pct); new factors share Top names with baseline (603580/603838): same narrow rally, weaker capture.
4. R7: still all-three-fail; new factors worse under R7 than baseline R7. Baseline R7 (N4/TP45) fresh 3 phases (-10/0/+10): +55.11/-16.20/65.4 pct, +63.54/-19.20/59.3 pct, +41.07/-16.06/60.7 pct, no phase passes all three (cross-checks batch_008 R7 family max +77 pct but mdd -17 to -19 pct, segment-win 63 pct, trade-win 47 pct, closed). ILLIQ-minus R7 (N4TPnone) totals only +25-43 pct, mdd -20 to -24 pct, segment-win 52-58 pct: ALL FAIL and strictly behind baseline R7. R7 gate (cut to R7 only if R30 improved) was NOT triggered; these 2 probes exist only to honestly verify R7 still fails.
5. fresh<60 pct specs: 5 (list in s5). R30 83.3 pct segment-win on n=6 must not be read alone (trade-win only 54-60 pct, month-win 70 pct). 2025 OOS all pass (total +90 to +199 pct, segment-win 100 pct) but 2025 was a small-cap bull year; no extrapolation; cannot rescue the 2026 main-window failure.

One line: neither down-day filtering nor intraday-ization improves amihud_60; close Direction One, no more compute.

---

## 1. Baseline replication check (prove the ruler first)

| caliber (fresh realistic) | total | mdd | seg-win | trade-win | month-win | top3 | 2025 total/seg |
|---|---|---|---|---|---|---|---|
| replication bIq_base_N4_TP45 (amihud_60/N4/R30/TP45/e1.0/main/phase0) | +102.07 pct | -11.38 pct | 5/6=83.3 pct | 62.5 pct | 70 pct | 61.89 pct | +137.73 pct/100 pct |
| FINAL_REPORT income leg (same params) | +102.1 pct | -11.4 pct | 5/6=83.3 pct | 62.5 pct | 70 pct | 61.9 pct | +128.1 pct |

Deviation under 0.05pp on main window (2025 diff 9.6pp is version/window-caliber noise, off the main decision chain). Replication PASSED.

## 2. Factor definitions (no-lookahead statement)

- illiq_down_60 (a): daily = abs(ret)/(amount/1e8) if ret<0 else 0; stays NaN where ret is NaN (first row / first valid bar after suspension); 60-day mean (zeros in denominator, i.e. up-day weight 0 means divide by 60, NOT conditional-on-down-days mean). Uses only data at or before t. Sanity 2026-01-05 cross-section: down<=base holds 100 pct, median down/base about 0.55.
- oc_illiq_60 (b): oc = abs(close-open)/open; daily = oc/(amount/1e8); 60-day mean. Uses only same-day open/close/amount, known at t close.
- Main pool = exclude_star=true + exclude_bj=true + exclude_chinext=true (688/689, 4/8/920 heads, 300/301/302 all out), size 5-30 pct, ADV>5M, listed 250+ sessions (harness defaults).

## 3. (a) R30 main grid (phase0, fresh realistic)

| spec (R30/main/e1.0) | fresh total (delta vs base) | mdd | seg-win | trade-win | month-win | top3 (delta) | 2025 total/seg |
|---|---|---|---|---|---|---|---|
| BASE amihud_60 N4 TP45 | +102.07 pct | -11.38 pct | 83.3 pct | 62.5 pct | 70 pct | 61.89 pct | +137.73 pct/100 pct |
| down N4 TPnone | +76.18 pct (-25.9pp) | -13.81 pct | 83.3 pct | 54.2 pct | 70 pct | 86.14 pct (+24.3pp) | +167.73 pct/100 pct |
| down N4 TP45 | +64.31 pct (-37.8pp) | -13.39 pct | 83.3 pct | 54.2 pct | 70 pct | 79.72 pct | +156.01 pct/100 pct |
| down N4 TP50 | +64.31 pct (-37.8pp) | -13.39 pct | 83.3 pct | 54.2 pct | 70 pct | 79.72 pct | +154.25 pct/100 pct |
| down N6 TPnone | +62.22 pct (-39.9pp) | -11.07 pct | 83.3 pct | 60.0 pct | 70 pct | 75.42 pct | +90.41 pct/100 pct |
| down N5 TPnone | +50.10 pct WARN (-52.0pp) | -14.92 pct | 83.3 pct | 56.0 pct | 70 pct | 89.70 pct | +103.68 pct/100 pct |
| down N6 TP45 | +48.97 pct WARN (-53.1pp) | -9.78 pct | 66.7 pct | 60.0 pct | 70 pct | 66.48 pct | +101.88 pct/100 pct |
| down N6 TP50 | +48.97 pct WARN (-53.1pp) | -9.78 pct | 66.7 pct | 60.0 pct | 70 pct | 66.48 pct | +102.46 pct/100 pct |
| down N5 TP45 | +43.18 pct WARN (-58.9pp) | -11.40 pct | 66.7 pct | 56.0 pct | 70 pct | 83.69 pct | +95.89 pct/100 pct |
| down N5 TP50 | +43.18 pct WARN (-58.9pp) | -11.40 pct | 66.7 pct | 56.0 pct | 70 pct | 83.69 pct | +94.54 pct/100 pct |

WARN = fresh<60 pct (see s5). TP45 equals TP50 exactly inside the down family (N4 both 64.31, N6 both 48.97, N5 both 43.18): take-profit level has no discrimination; TPnone is the down-family best (take-profit neutral-to-negative, same direction as known results).

Ruling: 9 specs, NONE satisfies total-no-worse (best -25.9pp); the only mdd-improving bucket (N6 TP45/50, +1.6pp) loses 53.1pp total with seg-win down to 66.7 pct; top3 ALL worse (+4.6 to +27.8pp). Gate untriggered.

## 4. Phases (fresh realistic, -10/-5/0/+5/+10, total matrix; full mdd/seg-win in CSV)

| spec | -10 | -5 | 0 | +5 | +10 | 3-line pass count |
|---|---|---|---|---|---|---|
| base N4TP45 | +51.09 pct | +98.94 pct | +102.07 pct | +87.55 pct | +76.95 pct | 2/5 (0, +10) |
| down N4TPnone | +53.16 pct | +91.70 pct | +76.18 pct | +63.62 pct | +34.08 pct | 1/5 (0) |
| down N4TP45 | +55.53 pct | +77.08 pct | +64.31 pct | +61.10 pct | +34.19 pct | 2/5 (-5, 0) |
| down N4TP50 | +51.92 pct | +76.30 pct | +64.31 pct | +66.96 pct | +34.27 pct | 2/5 (-5, 0) |
| down N6TPnone | +34.21 pct | +65.12 pct | +62.22 pct | +40.67 pct | +21.36 pct | 1/5 (0) |
| down N5TPnone | +56.33 pct | +72.26 pct | +50.10 pct | +49.87 pct | +26.91 pct | 0/5 |
| down N6TP45/50 | +29.72/+27.52 pct | +60.24/+57.98 pct | +48.97 pct | +40-42 pct | +21-22 pct | 0/5 |
| down N5TP45/50 | +47.87/+44.43 pct | +66.96/+64.62 pct | +43.18 pct | +47-52 pct | +26-27 pct | 0/5 |
| oc N4TP45 | +72.58 pct | +69.95 pct | +68.06 pct | +68.12 pct | +67.25 pct | 0/5 (totals pass but mdd/seg-win fail throughout) |
| oc N4TPnone | +88.72 pct | +72.76 pct | +71.10 pct | +69.16 pct | +81.11 pct | 0/5 (mdd -15.9 to -23.0 pct breach or seg-win fail) |
| oc N6TP50 | +52.35 pct | +64.97 pct | +53.45 pct | +67.88 pct | +56.85 pct | 2/5 (-5, +5) but totals <70 pct |

Same-phase comparison: ILLIQ-minus beats baseline total in only 3 of 45 cells (ph-10, +2 to +4pp, e.g. N4TP45 +55.53 vs +51.09 pct), where BOTH sides fail total<60 pct and the new factor mdd is equal-or-worse; the other 42 cells all trail (-4 to -43pp). ph+10 collapses across the down family (best +34.27 vs baseline +76.95 pct). OC beats baseline total only at ph-10 (N4TPnone +88.72 vs +51.09 pct) and ph+10 (+81.11 vs +76.95 pct), with mdd -16.59/-15.94 pct breached. No clean win anywhere.

## 5. Mandatory disclosure: fresh<60 pct list

| spec | fresh total | same-row mdd/seg-win |
|---|---|---|
| down N5 TP45 / TP50 | +43.18 pct | -11.40 pct/66.7 pct |
| down N6 TP45 / TP50 | +48.97 pct | -9.78 pct/66.7 pct |
| down N5 TPnone | +50.10 pct | -14.92 pct/83.3 pct |
| oc N6 TP50 | +53.45 pct | -12.15 pct/83.3 pct (trade-win only 50.0 pct, month-win 60 pct) |

These 5 (42 pct of the 12 new specs) fail even the first line; excluded from any candidacy discussion.

## 6. Mandatory disclosure: concentration (ex-Top3 rerun, fresh realistic phase0)

| spec | Top3 (2026 PnL) | total base to exTop3 | retention | ruling |
|---|---|---|---|---|
| base N4TP45 | 603580/603838/603261 | +102.07 to +38.32 pct | 37.5 pct | CONCENTRATION_RISK (known, same direction as FINAL_REPORT s6: N4 ex-Top3 keeps only about +23.7 pct) |
| down N4TPnone | 603580/603838/605003 | +76.18 to +28.46 pct | 37.4 pct | CONCENTRATION_RISK, shares 603580/603838 with baseline: same rally, weaker capture |
| down N6TPnone | 603580/003004/603838 | +62.22 to +15.60 pct | 25.1 pct | CONCENTRATION_RISK; N6 dispersion does not help, Top3 take 75 pct |

Baseline top3 share 61.89 pct vs down 86.14/75.42 pct: new-factor concentration is 13.5-24.3pp HIGHER than baseline. The so-called down-day liquidity premium just levers harder onto the same few names.

## 7. R7 (fresh realistic; gate untriggered, verifying still-fail only)

| spec (R7/main) | ph-10 | ph0 | ph+10 | 3-line |
|---|---|---|---|---|
| base R7 N4TP45 | +55.11/-16.20/65.4 pct | +63.54/-19.20/59.3 pct | +41.07/-16.06/60.7 pct | ALL FAIL (ph0 total passes but mdd+seg-win fail) |
| down R7 N4TPnone | +43.25/-19.99/57.7 pct | +25.64/-24.28/51.9 pct | +29.49/-22.33/53.6 pct | ALL FAIL and strictly behind baseline R7 |
| down R7 N6TPnone | +28.79/-18.92/69.2 pct | +23.96/-17.37/63.0 pct | +28.86/-19.09/57.1 pct | ALL FAIL |

Cross-checks `team/runs/batch_008_results.csv` (R7 family max +77 pct, mdd -17 to -19 pct, seg-win 63 pct, trade-win 47 pct, closed): R7 is worse under the new factors (total -20 to -38pp, mdd 1-5pp worse). Honest call: R7 still all-three-fail, no overturn.

## 8. Robustness windows (primary realistic caliber; reference, not decision)

- 2025 full year: all 12 new specs total>0 (+90 to +199 pct) with seg-win 100 pct. OOS pass on paper, but 2025 was a small-cap bull year (baseline also +137.73 pct), and down-N4 2025 (+154 to +168 pct) EXCEEDS baseline while 2026 trails it: regime-unstable factor, no extrapolation.
- 2024 full year also all positive (+34 to +77 pct; baseline +36.71 pct).
- Trade-win: down 54.2-60.0 pct vs baseline 62.5 pct (R30 83.3 pct seg-win rides a few big winners; trade-win co-reported, no inflation).
- Month-win: new R30 factors uniformly 70 pct (baseline also 70 pct); oc N6TP50 only 60 pct.

## 9. Limits and declarations

- shares is a current snapshot (mild lookahead in size filter, consistent with harness/ledger); no delisted stocks (survivorship bias uncorrected); no ST filter; 2026 only 10 months with R30 n=6 (Wilson lower bound of 80 pct seg-win about 44 pct, low power: this verdict does not rely on seg-win but on large total/mdd gaps).
- Limit-up/down non-tradability unmodeled (harness LIMITATIONS); suspensions use ffill (PROTOCOL s12); 0.2 pct/side slip + lots included (realistic).
- 13 new specs this round (a:9 + b probes:3 + baseline replication:1), plus 65 phase cells, 3 exTop3 cells, 9 R7 cells; zero highlights under multiple testing, so no data-snooping false-positive risk (nothing to report).
- Write-zone compliance: only new files under team runs, team specs, team audit out; `team/harness.py` and repo-root files untouched (`team/runs/run_log.md` got one auto-appended line from run_batch, standard behavior).

## 10. Reproduce

```bash
cd /Users/joker/coding/ashare-trade
.venv/bin/python team/audit/out/illiq_make_specs.py
.venv/bin/python team/audit/out/illiq_run_a.py
.venv/bin/python team/audit/out/illiq_make_specs_b.py
.venv/bin/python team/audit/out/illiq_run_b.py
.venv/bin/python team/audit/out/illiq_deep1.py
.venv/bin/python team/audit/out/illiq_deep2.py
.venv/bin/python team/audit/out/illiq_deep3.py
.venv/bin/python team/audit/out/illiq_summary.py
```

File list:

- `team/runs/batch_illiqu_audit.md` (this file)
- `team/runs/batch_illiqu_summary.csv` (13-row comparison: fresh total/mdd/wp/wt/wm/top3/2025/phase-pass-count/exTop3 retention)
- `team/runs/batch_illiqu_a_results.csv` and `team/runs/batch_illiqu_b_results.csv` (run_batch full metrics incl. total/mdd/wp/wt/wm/monthly/periods/2025/2024/same/real sensitivities)
- `team/runs/batch_illiqu_phases.csv` (13x5 phase fresh comparison)
- `team/runs/batch_illiqu_concentration.csv` (3-row exTop3)
- `team/runs/batch_illiqu_r7.csv` (9-row R7 probes)
- `team/specs/batch_illiqu_a.json` and `team/specs/batch_illiqu_b.json`
- `team/audit/out/illiq_factor_60.py` (factor registration, harness read-only reuse)
- team/audit/out runners: illiq_run_a.py, illiq_run_b.py, illiq_deep1.py, illiq_deep2.py, illiq_deep3.py, illiq_summary.py, illiq_check.py, illiq_make_specs.py, illiq_make_specs_b.py, illiq_view_a.py, illiq_view_b.py
