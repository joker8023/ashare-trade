#!/usr/bin/env python3
"""
F1 多相位错峰三腿轮动策略（基于 Tushare + 东财 F10 事件面板）
================================================================
目的：
  消除单一调仓相位（phase=0）带来的运气偏差，在最新 data/pivots_2020_clean.pkl
  （Tushare 前复权日线 + 东财 F10 时变流通股本/市值）上实测多相位错峰集成的
  真实年度收益（2021~2026）、滚动区间（1m/3m/6m/1y/2y/3y）与最大回撤。

关键修正与口径：
  1. 严格使用逐日时变 mktcap（raw_close × outstanding_share）与逐日流通股本
     计算市值分位和换手率，杜绝历史静态股本前视偏差。
  2. 每个相位 ph 独立运行完整的三腿轮动：
       - A 腿（防御）：c_a60_vol，N=3，R=30，take=0.80
       - B 腿（换手）：c_a60_turn，N=6，R=30，take=0.80
       - C 腿（爆发）：amihud_5，N=4，R=30，take=0.80
     包含 RS(90)、非对称滞后（hyst_a=0.005, hyst_b=0.005, hyst_c=0.08）、
     E18 动量插队（mom_lb=30, mom_thresh=0.15 -> C）及回撤刹车（12%/5%/0.40）。
  3. 独立子账户合并（不做每日跨相位再平衡）：总资金等分 K 份给各相位独立运行，
     从共同起算日起按 1/K 初始净值等权求和得到错峰组合净值曲线。

用法示例：
  .venv/bin/python research/f1_3leg_multiphase.py
  .venv/bin/python research/f1_3leg_multiphase.py --phases 0,5,10,15,20,25 --slip 0.002
  .venv/bin/python research/f1_3leg_multiphase.py --all-phases --slip 0.004 --st-filter
"""
from __future__ import annotations

import argparse
import gc
import json
import sys
import textwrap
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "team" / "audit"))
sys.path.insert(0, str(ROOT / "research"))

import prior_check as pc
from inputs_d27 import DInputs
from switch_ns import (
    AA, BB, CC, DD, EE, FF, GG, SIG, PICKLINE, LOOPEND,
    EVAL_OLD, EVAL_NEW, SWLOG, atomic_write_json,
)
import switch_ns3 as S3

POOL_EXCLUDE = {
    "mb": ("688", "689", "300", "301", "8", "4"),
    "star": ("300", "301", "8", "4"),
    "all": ("8", "4"),
    "none": (),
}

WINDOWS = [("1m", 21), ("3m", 63), ("6m", 126), ("1y", 252), ("2y", 504), ("3y", 756)]
YEARS = [2021, 2022, 2023, 2024, 2025, 2026]

_MOM_TAIL = """
            _MX = {}
            for _mmx, _eqx in (("A", shadow_a), ("B", shadow_b), ("C", shadow_c)):
                if _eqx is None:
                    _MX[_mmx] = None
                else:
                    _jx = int(_eqx.index.searchsorted(dates[sig_i], side="right") - 1)
                    if _jx >= _MOM_LB:
                        _MX[_mmx] = float(_eqx.iloc[_jx] / _eqx.iloc[_jx - _MOM_LB] - 1.0)
                    else:
                        _MX[_mmx] = None
            _mom_best = None
            _mom_bestv = None
            for _mmx in _MOM_LEGS:
                _vx = _MX.get(_mmx)
                if _vx is not None and _vx >= _MOM_TH and (_mom_bestv is None or _vx > _mom_bestv):
                    _mom_best = _mmx
                    _mom_bestv = _vx
            if _mom_best is not None and _mom_best != mode and (sig_i - _last_switch_i) >= _MIN_HOLD:
                desired = _mom_best
                _confirm_count = 0"""


class TushareDInputs(DInputs):
    """适配 Tushare + 东财 F10 时变股本面板的 DInputs。"""

    def __init__(self, piv: dict, band=(0.05, 0.30), gate60=-1.0, min_adv=5e6,
                 max_win=20, max_cut=0.70, use_max=True, sel="amihud_60",
                 st_filter: bool = False):
        super().__init__(
            piv, band=band, gate60=gate60, min_adv=min_adv,
            max_win=max_win, max_cut=max_cut, use_max=use_max, sel=sel,
        )
        # 用时变流通市值覆盖父类中 close * static_shares 的伪市值
        if "mktcap" in piv and isinstance(piv["mktcap"], pd.DataFrame):
            self.cap = piv["mktcap"].astype("float64")
        # 用时变流通股本覆盖 turn20；若无矩阵则回退 amount / mktcap（无量纲一致）
        if "outstanding_share" in piv and isinstance(piv["outstanding_share"], pd.DataFrame):
            shr = piv["outstanding_share"].astype("float64").replace(0, np.nan)
            vol = piv["volume"].astype("float64").replace(0, np.nan) if "volume" in piv else None
            if vol is not None:
                self.turn20 = (vol / shr).rolling(20, min_periods=20).mean()
            else:
                self.turn20 = (self.amount / self.cap.replace(0, np.nan)).rolling(20, min_periods=20).mean()
        elif "mktcap" in piv:
            self.turn20 = (self.amount / self.cap.replace(0, np.nan)).rolling(20, min_periods=20).mean()

        self.st_filter = st_filter
        if st_filter:
            self.st_mask = self.ret.abs().rolling(250, min_periods=120).max() <= 0.055
        else:
            self.st_mask = None

    def picks(self, t, n, size_range=None, min_adv=None, exclude=(), factor=None):
        res = super().picks(
            t, n * 3 if self.st_filter else n,
            size_range=size_range, min_adv=min_adv, exclude=exclude, factor=factor,
        )
        if not self.st_filter or not res:
            return res[:n]
        st_row = self.st_mask.loc[t]
        filtered = [c for c in res if not bool(st_row.get(c, False))]
        return filtered[:n]


def build_ns3x(
    bx=0.12, by_=0.05, bf=0.40, hyst=0.02, min_hold=0, confirm=1,
    hyst_a=0.005, hyst_b=0.005, hyst_c=0.08,
    rs_decay_hl=None, rg_mult=None, rg_thresh=1.0, rg_eval_th=None,
    mom_lb=30, mom_thresh=0.15, mom_legs=("C",),
):
    assert bf > 0
    src = (ROOT / "research" / "switch_engine.py").read_text()
    _HA = hyst if hyst_a is None else hyst_a
    _HB = hyst if hyst_b is None else hyst_b
    _HC = hyst if hyst_c is None else hyst_c

    def _once(old, new):
        assert src.count(old) == 1, (old[:60], src.count(old))
        return src.replace(old, new)

    add = (
        "\n    _brake = False\n    _brake_trough = 0.0\n    _brake_peak = 0.0\n"
        "    _brake_log: List = []\n    _BRAKE_X = %s\n    _BRAKE_Y = %s\n"
        "    _BRAKE_F = %s\n    _HYST = %s\n    _MIN_HOLD = %d\n    _CONFIRM = %d\n"
        "    _confirm_count = 0\n    _last_switch_i = -1000000000"
        % (bx, by_, bf, hyst, min_hold, confirm)
    )
    src = _once(AA, AA + add)
    src = _once(BB, BB + ", _brake, _brake_trough, _brake_peak, _brake_log, _confirm_count, _last_switch_i")
    src = _once(
        "    _confirm_count = 0\n    _last_switch_i = -1000000000",
        "    _confirm_count = 0\n    _last_switch_i = -1000000000\n    _HYST_A = %s\n    _HYST_B = %s\n    _HYST_C = %s"
        % (_HA, _HB, _HC),
    )
    brake_eval = (
        "\n        tb_mv_pre = 0.0\n        for tb_cc, tb_p in pos.items():\n"
        "            tb_px = px_ffill_or_nan(mark, day, tb_cc)\n"
        "            if pd.isna(tb_px):\n"
        "                tb_px = tb_p.entry_px\n"
        "            tb_mv_pre += tb_p.shares * tb_px\n"
        "        tb_eq_pre = cash + tb_mv_pre\n"
        "        if tb_eq_pre > _brake_peak:\n"
        "            _brake_peak = tb_eq_pre\n"
        "        if not _brake and _brake_peak > 0 and (_brake_peak - tb_eq_pre) / _brake_peak >= _BRAKE_X:\n"
        "            _brake = True\n"
        "            _brake_trough = tb_eq_pre\n"
        "            _brake_log.append((str(day.date()), 'ON', round(float((_brake_peak - tb_eq_pre) / _brake_peak) * 100, 2)))\n"
        "        elif _brake:\n"
        "            if tb_eq_pre < _brake_trough:\n"
        "                _brake_trough = tb_eq_pre\n"
        "            if _brake_trough > 0 and tb_eq_pre >= _brake_trough * (1.0 + _BRAKE_Y):\n"
        "                _brake = False\n"
        "                _brake_log.append((str(day.date()), 'OFF', round(float(tb_eq_pre / _brake_trough - 1) * 100, 2)))"
    )
    brake_gated = (
        "\n        _brake_gate = brake_daily or (sig_i in sig_a) or (sig_i in sig_b) or (sig_i in sig_c)\n"
        "        if _brake_gate:" + textwrap.indent(brake_eval, "    ")
    )
    src = _once(CC, CC + brake_gated)
    src = _once(DD, DD + "\n        if not switching and set(picks) == set(pos):\n            return False")
    src = _once(
        PICKLINE,
        "        _ex = (exclude_a if mode == 'A' else (exclude_b if mode == 'B' else exclude_c)) "
        "if (exclude_a is not None or exclude_b is not None or exclude_c is not None) else exclude\n"
        + PICKLINE.replace("exclude=exclude", "exclude=_ex"),
    )
    src = _once(SIG, SIG + "\n    exclude_a=None,\n    exclude_b=None,\n    exclude_c=None,")
    src = _once(
        SIG + "\n    exclude_a=None,\n    exclude_b=None,\n    exclude_c=None,",
        SIG + "\n    exclude_a=None,\n    exclude_b=None,\n    exclude_c=None,\n    evalfreq='grid',\n    brake_daily=False,\n    stop_c=None,",
    )
    src = _once(
        "    shadow_a=None, shadow_b=None,",
        "    shadow_a=None, shadow_b=None,\n    shadow_c=None,\n    inp_c=None,\n    cfg_c=None,",
    )
    src = _once(EE, "        alloc = alloc * (_BRAKE_F if _brake else 1.0)\n" + EE)
    src = _once(FF, FF + "\n        if (cash + mv) > _brake_peak:\n            _brake_peak = cash + mv")
    src = _once(GG, "        rebalance_snapshots=rebal_snap, switch_log=switch_log, final_mode=mode, brake_log=_brake_log,")
    src = _once("        stop_b=_stop_b,", "        stop_b=_stop_b,\n        stop_c=_stop_c,")
    _RG_EVON = rg_eval_th is not None
    _EXEC_EXTRA = " or True" if _RG_EVON else ""
    execmap = (
        "\n    if evalfreq == 'daily'" + _EXEC_EXTRA + ":\n"
        "        for _t in range(loop_start, loop_end + 1):\n"
        "            _ei = _t + 1 + sig_lag\n"
        "            if _ei <= loop_end:\n"
        "                exec_map.setdefault(_ei, _t)"
    )
    src = _once(LOOPEND, LOOPEND + execmap)
    threeway = S3._THREEWAY + (_MOM_TAIL if mom_thresh is not None else "")
    eval3 = (
        "        desired = mode\n"
        "        _reg_sh = 0.0\n"
        "        if _USE_REGEVAL and inp_b is not None and shadow_c is not None:\n"
        "            for _ree in (shadow_a, shadow_b, shadow_c):\n"
        "                _rsv9 = _rs_sharpe(_ree, sig_i)\n"
        "                if _rsv9 is not None and abs(_rsv9) > abs(_reg_sh):\n"
        "                    _reg_sh = _rsv9\n"
        "        _eval_daily = (evalfreq == 'daily') or (_USE_REGEVAL and abs(_reg_sh) >= _REGIME_EVAL_TH)\n"
        "        if lock_mode is None and inp_b is not None and ((sig_i in sig_a) or _eval_daily):\n"
        "            if _USE_DECAY:\n"
        "                ra = _rs_w(shadow_a, sig_i)\n"
        "                rb = _rs_w(shadow_b, sig_i)\n"
        "                rc = _rs_w(shadow_c, sig_i) if shadow_c is not None else None\n"
        "            else:\n"
        "                ra = _rs(shadow_a, sig_i)\n"
        "                rb = _rs(shadow_b, sig_i)\n"
        "                rc = _rs(shadow_c, sig_i) if shadow_c is not None else None\n"
        "            if rc is None and shadow_c is None:\n"
        + textwrap.indent("\n".join(EVAL_NEW.split("\n")[3:]), "    ")
        + "\n            else:\n"
        + textwrap.indent(threeway, "    ")
    )
    _RSW_SRC = (
        "    def _rs_w(eq_s, s_idx):\n"
        "        if eq_s is None:\n            return None\n"
        "        j = int(eq_s.index.searchsorted(dates[s_idx], side=\"right\") - 1)\n"
        "        if j < rs_lookback:\n            return None\n"
        "        _rr = eq_s.pct_change().iloc[j - rs_lookback + 1:j + 1]\n"
        "        _wsum = 0.0\n        _acc = 0.0\n"
        "        for _k, _rv in enumerate(_rr.fillna(0.0)):\n"
        "            _w = 0.5 ** ((rs_lookback - 1 - _k) / _RS_HL)\n"
        "            _acc += _w * float(_rv)\n            _wsum += _w\n"
        "        if _wsum <= 0:\n            return None\n"
        "        return float(_acc / _wsum * rs_lookback)"
    )
    mom_const = "\n    _MOM_LB = %r\n    _MOM_TH = %r\n    _MOM_LEGS = %r" % (
        mom_lb, mom_thresh if mom_thresh is not None else 0.0, tuple(mom_legs)
    )
    src = _once(
        "    def board_limit(code: str) -> float:",
        "    _RS_HL = " + repr(rs_decay_hl)
        + "\n    _USE_DECAY = " + repr(rs_decay_hl is not None)
        + "\n" + _RSW_SRC
        + "\n    _USE_REGIME = " + repr(rg_mult is not None)
        + "\n    _REGIME_THRESH = " + repr(rg_thresh)
        + "\n    _REGIME_MULT = " + repr(rg_mult if rg_mult is not None else 1.0)
        + "\n" + S3._RSHARPE_SRC
        + "\n    _USE_REGEVAL = " + repr(_RG_EVON)
        + "\n    _REGIME_EVAL_TH = " + repr(rg_eval_th if _RG_EVON else 1.0)
        + mom_const
        + "\n    def board_limit(code: str) -> float:",
    )
    src = _once(EVAL_OLD, eval3)
    src = _once(SWLOG, SWLOG + "\n            _last_switch_i = sig_i\n            _confirm_count = 0")
    src = _once(
        "    grid_b = []",
        "    grid_b = []\n    grid_c = []\n    if inp_c is not None:\n"
        "        assert cfg_c is not None\n"
        "        grid_c = inp_c.grid(cfg_c[\"rebal\"], phase, legacy=legacy_grid)\n"
        "        grid_c = [i for i in grid_c if dates[i] >= run_ts]",
    )
    src = _once("    sig_a, sig_b = set(grid), set(grid_b)", "    sig_a, sig_b = set(grid), set(grid_b)\n    sig_c = set(grid_c)")
    src = _once("    for i in grid + grid_b:", "    for i in grid + grid_b + grid_c:")
    src = _once(
        '        on_grid = (sig_i in sig_a) if desired == "A" else (sig_i in sig_b)',
        '        on_grid = (sig_i in sig_a) if desired == "A" else ((sig_i in sig_b) if desired == "B" else (sig_i in sig_c))',
    )
    src = _once(
        '            state_take = take if mode == "A" else cfg_b["take"]\n'
        '            state_stop = stop if mode == "A" else _stop_b\n'
        '            state_n = n if mode == "A" else cfg_b["n"]\n'
        '            state_exposure = exposure if mode == "A" else cfg_b["exposure"]',
        '            _cfgm = cfg_b if mode == "B" else cfg_c\n'
        '            state_take = take if mode == "A" else _cfgm["take"]\n'
        '            state_stop = stop if mode == "A" else (_stop_b if mode == "B" else _stop_c)\n'
        '            state_n = n if mode == "A" else _cfgm["n"]\n'
        '            state_exposure = exposure if mode == "A" else _cfgm["exposure"]',
    )
    src = _once("        inp_cur = inp if mode == \"A\" else inp_b", "        inp_cur = inp if mode == \"A\" else (inp_b if mode == \"B\" else inp_c)")
    old_init = (
        '    mode = lock_mode or "A"  # switch_log 记的是信号日 sig_day, 实际成交在 sig_day+1, 按日期统计切换频率时注意偏移 1 日\n'
        '    state_take = take if mode == "A" else cfg_b["take"]\n'
        '    _stop_b = stop if stop_b is None else stop_b\n'
        '    state_stop = stop if mode == "A" else _stop_b  # A 腿恒用 stop, B 腿用 stop_b(默认=stop)\n'
        '    state_n = n if mode == "A" else cfg_b["n"]\n'
        '    state_exposure = exposure if mode == "A" else cfg_b["exposure"]'
    )
    new_init = (
        '    mode = lock_mode or "A"\n'
        '    _stop_b = stop if stop_b is None else stop_b\n'
        '    _stop_c = stop if stop_c is None else stop_c\n'
        '    _cfgm0 = cfg_b if mode == "B" else (cfg_c if mode == "C" else None)\n'
        '    state_take = take if mode == "A" else _cfgm0["take"]\n'
        '    state_stop = stop if mode == "A" else (_stop_b if mode == "B" else _stop_c)\n'
        '    state_n = n if mode == "A" else _cfgm0["n"]\n'
        '    state_exposure = exposure if mode == "A" else _cfgm0["exposure"]'
    )
    src = _once(old_init, new_init)
    ns = {}
    exec(compile(src, "switch_engine_multiphase_3leg", "exec"), ns)
    return ns


def calc_mdd(s: pd.Series) -> float:
    return float((s / s.cummax() - 1.0).min())


def calc_metrics(eq: pd.Series) -> dict:
    eq = eq.dropna()
    r = eq.pct_change().dropna()
    yrs = len(eq) / 252.0
    total = float(eq.iloc[-1] / eq.iloc[0] - 1.0)
    ann = float((eq.iloc[-1] / eq.iloc[0]) ** (1.0 / yrs) - 1.0) if yrs > 0 else 0.0
    mdd = calc_mdd(eq)
    vol = float(r.std() * np.sqrt(252)) if len(r) > 2 else 0.0
    sharpe = float(r.mean() * 252 / vol) if vol > 0 else 0.0
    calmar = float(ann / abs(mdd)) if mdd < 0 else 0.0
    return {
        "start": str(eq.index[0].date()),
        "end": str(eq.index[-1].date()),
        "bars": int(len(eq)),
        "total_pct": round(total * 100, 2),
        "ann_pct": round(ann * 100, 2),
        "mdd_pct": round(mdd * 100, 2),
        "sharpe": round(sharpe, 2),
        "calmar": round(calmar, 2),
    }


def calc_trailing(eq: pd.Series) -> dict:
    eq = eq.dropna()
    out = {}
    for lab, nd in WINDOWS:
        sub = eq.iloc[-(nd + 1):] if len(eq) > nd else eq
        out[lab] = {
            "ret_pct": round(float(sub.iloc[-1] / sub.iloc[0] - 1.0) * 100, 2),
            "mdd_pct": round(calc_mdd(sub) * 100, 2),
            "start": str(sub.index[0].date()),
            "end": str(sub.index[-1].date()),
            "bars": int(len(sub) - 1),
        }
    return out


def calc_yearly(eq: pd.Series, years=YEARS) -> dict:
    eq = eq.dropna()
    out = {}
    for y in years:
        sub = eq[eq.index.year == y]
        if len(sub) < 2:
            out[str(y)] = {"ret_pct": None, "mdd_pct": None}
            continue
        prev = eq[eq.index.year < y]
        base = float(prev.iloc[-1]) if len(prev) else float(sub.iloc[0])
        curve = pd.concat([pd.Series([base], index=[prev.index[-1] if len(prev) else sub.index[0]]), sub])
        out[str(y)] = {
            "ret_pct": round(float(sub.iloc[-1] / base - 1.0) * 100, 2),
            "mdd_pct": round(calc_mdd(curve) * 100, 2),
        }
    return out


def run_single_phase(
    phase: int,
    inp_a: TushareDInputs,
    inp_b: TushareDInputs,
    inp_c: TushareDInputs,
    dates: pd.DatetimeIndex,
    eval_end: pd.Timestamp,
    exclude: tuple[str, ...],
    cost_one_way: float | None,
    slip: float,
    capital: float,
    ns: dict,
):
    t0 = time.time()
    grid30 = [dates[i] for i in range(300 + phase, len(dates), 30)]
    run_start = str(dates[0].date())
    first_sig = next(d for d in grid30 if d >= pd.Timestamp(run_start))

    cfg_a = dict(n=3, rebal=30, take=0.80, exposure=1.0)
    cfg_b = dict(n=6, rebal=30, take=0.80, exposure=1.0)
    cfg_c = dict(n=4, rebal=30, take=0.80, exposure=1.0)

    common = dict(
        factor="amihud_60",
        stop=0.25,
        stop_exec="next",
        exclude=exclude,
        capital=capital,
        lot=100,
        cost_one_way=cost_one_way,
        slip=slip,
        run_start=run_start,
        eval_start=first_sig,
        eval_end=eval_end,
        legacy_grid=False,
        full_liquidate=True,
    )

    ra = pc.run_strategy(inp_a, phase=phase, **{**common, **cfg_a})
    rb = pc.run_strategy(inp_b, phase=phase, **{**common, **cfg_b})
    rc = pc.run_strategy(inp_c, phase=phase, **{**common, **cfg_c})

    sha = ra.eq.iloc[:, 0] if isinstance(ra.eq, pd.DataFrame) else ra.eq
    shb = rb.eq.iloc[:, 0] if isinstance(rb.eq, pd.DataFrame) else rb.eq
    shc = rc.eq.iloc[:, 0] if isinstance(rc.eq, pd.DataFrame) else rc.eq

    kw = dict(
        n=cfg_a["n"], rebal=cfg_a["rebal"], take=cfg_a["take"], exposure=1.0, phase=phase,
        inp_b=inp_b, cfg_b=cfg_b,
        inp_c=inp_c, cfg_c=cfg_c,
        shadow_a=sha, shadow_b=shb, shadow_c=shc,
        rs_lookback=90,
        exclude_a=exclude, exclude_b=exclude, exclude_c=exclude,
        evalfreq="grid", brake_daily=False,
        **{k: v for k, v in common.items() if k != "exclude"},
    )
    res = ns["run_strategy_switch"](inp_a, lock_mode=None, **kw)
    eq = res.eq.iloc[:, 0] if isinstance(res.eq, pd.DataFrame) else res.eq
    eq = eq.dropna()

    summary = {
        "phase": phase,
        "metrics": calc_metrics(eq),
        "yearly": calc_yearly(eq),
        "trailing": calc_trailing(eq),
        "switches": len(res.meta["switch_log"]),
        "trades": int(len(res.trades)),
        "cost": round(float(res.meta["total_cost"]), 0),
        "final_mode": res.meta["final_mode"],
        "secs": round(time.time() - t0, 1),
    }
    del ra, rb, rc, res
    gc.collect()
    return eq, summary


def main():
    ap = argparse.ArgumentParser(description="F1 多相位错峰三腿轮动回测（Tushare+东财时变股本）")
    ap.add_argument("--pivots", default="data/pivots_2020_clean.pkl", help="pivots pkl 路径")
    ap.add_argument("--phases", default="0,5,10,15,20,25", help="逗号分隔相位列表，例如 0,5,10,15,20,25")
    ap.add_argument("--all-phases", action="store_true", help="运行全部 0..29 个相位")
    ap.add_argument("--pool", default="mb", choices=list(POOL_EXCLUDE.keys()), help="股票池过滤")
    ap.add_argument("--band", nargs=2, type=float, default=[0.05, 0.30], help="流通市值分位区间")
    ap.add_argument("--max-cut", type=float, default=0.70, help="MAX 过滤分位上限")
    ap.add_argument("--st-filter", action="store_true", help="过滤近 250 日类似 ST 标的")
    ap.add_argument("--cost", type=float, default=None, help="固定单边费率，如 0.005；默认 None 使用现实费率+滑点")
    ap.add_argument("--slip", type=float, default=0.002, help="现实费率模式下的单边滑点")
    ap.add_argument("--capital", type=float, default=50000.0, help="单相位子账户初始本金")
    ap.add_argument("--eval-end", default=None, help="评估截止日 YYYY-MM-DD，默认取数据末日")
    args = ap.parse_args()

    piv_path = ROOT / args.pivots
    if not piv_path.exists():
        raise SystemExit(f"找不到数据文件: {piv_path}")

    piv = pd.read_pickle(piv_path)
    dates = piv["close"].index
    eval_end = pd.Timestamp(args.eval_end) if args.eval_end else dates[-1]
    phases = list(range(30)) if args.all_phases else [int(x.strip()) for x in args.phases.split(",") if x.strip()]
    exclude = POOL_EXCLUDE[args.pool]

    print(
        f"数据: {piv_path.name} ({dates[0].date()} ~ {dates[-1].date()}, {len(dates)} bars, "
        f"mktcap={'mktcap' in piv}, outstanding_share={'outstanding_share' in piv})",
        flush=True,
    )
    print(
        f"配置: phases={phases} (K={len(phases)}) | pool={args.pool} | band={tuple(args.band)} | "
        f"st_filter={args.st_filter} | cost={args.cost} | slip={args.slip} | eval_end={eval_end.date()}",
        flush=True,
    )

    band = tuple(args.band)
    inp_a = TushareDInputs(piv, band=band, gate60=-1.0, max_cut=args.max_cut, max_win=20, use_max=True, sel="c_a60_vol", st_filter=args.st_filter)
    inp_b = TushareDInputs(piv, band=band, gate60=-1.0, max_cut=args.max_cut, max_win=20, use_max=True, sel="c_a60_turn", st_filter=args.st_filter)
    inp_c = TushareDInputs(piv, band=band, gate60=-1.0, max_cut=args.max_cut, max_win=20, use_max=True, sel="amihud_5", st_filter=args.st_filter)

    ns = build_ns3x(
        bx=0.12, by_=0.05, bf=0.40, hyst=0.02, min_hold=0, confirm=1,
        hyst_a=0.005, hyst_b=0.005, hyst_c=0.08,
        mom_lb=30, mom_thresh=0.15, mom_legs=("C",),
    )

    sleeve_eqs = {}
    phase_summaries = []
    for ph in phases:
        eq_ph, summ = run_single_phase(
            ph, inp_a, inp_b, inp_c, dates, eval_end,
            exclude=exclude, cost_one_way=args.cost, slip=args.slip,
            capital=args.capital, ns=ns,
        )
        sleeve_eqs[f"ph{ph:02d}"] = eq_ph
        phase_summaries.append(summ)
        yr = summ["yearly"]
        yr_str = " ".join(
            f"{y}:{yr[str(y)]['ret_pct']:+5.1f}%/{yr[str(y)]['mdd_pct']:5.1f}%"
            if yr[str(y)]["ret_pct"] is not None else f"{y}:n/a"
            for y in YEARS
        )
        print(
            f"  [ph={ph:02d}] ann={summ['metrics']['ann_pct']:5.1f}% mdd={summ['metrics']['mdd_pct']:6.2f}% "
            f"Calmar={summ['metrics']['calmar']:4.2f} sw={summ['switches']:2d} | {yr_str} ({summ['secs']}s)",
            flush=True,
        )

    # 独立子账户等权合成（从所有相位均就绪的共同起算日起，不做每日跨相位再平衡）
    eq_df = pd.DataFrame(sleeve_eqs).sort_index()
    common_start = eq_df.dropna(how="any").index.min()
    eq_df = eq_df.loc[common_start:].ffill()
    eq_norm = eq_df.div(eq_df.iloc[0])
    ensemble_eq = eq_norm.mean(axis=1)
    ensemble_eq.name = "ensemble"

    ens_metrics = calc_metrics(ensemble_eq)
    ens_yearly = calc_yearly(ensemble_eq)
    ens_trailing = calc_trailing(ensemble_eq)

    # 跨相位年度离散度统计
    disp_yearly = {}
    for y in YEARS:
        ys = str(y)
        rets = [s["yearly"][ys]["ret_pct"] for s in phase_summaries if s["yearly"][ys]["ret_pct"] is not None]
        mdds = [s["yearly"][ys]["mdd_pct"] for s in phase_summaries if s["yearly"][ys]["mdd_pct"] is not None]
        if rets:
            disp_yearly[ys] = {
                "ret_min": round(float(np.min(rets)), 2),
                "ret_median": round(float(np.median(rets)), 2),
                "ret_max": round(float(np.max(rets)), 2),
                "mdd_worst": round(float(np.min(mdds)), 2),
                "mdd_median": round(float(np.median(mdds)), 2),
            }

    print("\n=== 多相位错峰组合表现 (独立子账户等权合成) ===")
    print(
        f"区间: {ens_metrics['start']} ~ {ens_metrics['end']} ({ens_metrics['bars']} bars) | "
        f"累计: {ens_metrics['total_pct']:+.2f}% | 年化: {ens_metrics['ann_pct']:.2f}% | "
        f"最大回撤: {ens_metrics['mdd_pct']:.2f}% | Sharpe: {ens_metrics['sharpe']:.2f} | Calmar: {ens_metrics['calmar']:.2f}"
    )
    print("\n滚动区间 (1m / 3m / 6m / 1y / 2y / 3y):")
    for lab, _ in WINDOWS:
        t = ens_trailing[lab]
        print(f"  {lab:3s}: {t['ret_pct']:+7.2f}% / {t['mdd_pct']:7.2f}%  ({t['start']} ~ {t['end']})")

    print("\n历年收益与最大回撤 (2021 ~ 2026) vs 单相位中位数:")
    for y in YEARS:
        ys = str(y)
        ey = ens_yearly[ys]
        dy = disp_yearly.get(ys, {})
        print(
            f"  {ys}: 组合 {ey['ret_pct']:+6.2f}% / {ey['mdd_pct']:6.2f}%  "
            f"(单相位区间 [{dy.get('ret_min')}% ~ {dy.get('ret_max')}%], 中位 {dy.get('ret_median')}%)"
        )

    tag = eval_end.strftime("%Y%m%d")
    out_dir = ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    json_path = out_dir / f"f1_3leg_multiphase_{tag}.json"
    csv_path = out_dir / f"f1_3leg_multiphase_daily_{tag}.csv"

    payload = {
        "config": {
            "pivots": str(piv_path),
            "phases": phases,
            "k_sleeves": len(phases),
            "pool": args.pool,
            "band": list(band),
            "max_cut": args.max_cut,
            "st_filter": args.st_filter,
            "cost_one_way": args.cost,
            "slip": args.slip,
            "eval_end": str(eval_end.date()),
        },
        "ensemble": {
            "metrics": ens_metrics,
            "trailing": ens_trailing,
            "yearly": ens_yearly,
        },
        "phase_dispersion_yearly": disp_yearly,
        "phases": phase_summaries,
    }
    atomic_write_json(json_path, payload)
    daily_out = pd.concat([ensemble_eq, eq_norm], axis=1)
    daily_out.index.name = "date"
    daily_out.to_csv(csv_path)
    print(f"\n已保存:\n  {json_path}\n  {csv_path}", flush=True)


if __name__ == "__main__":
    main()
