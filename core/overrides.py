"""Persistence and live return recalculation for user-configured actual trade prices."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from core.data_loader import ROOT

OVERRIDES_DIR = ROOT / "state" / "overrides"
OVERRIDES_DIR.mkdir(parents=True, exist_ok=True)


def _override_file(strategy_id: str) -> Path:
    safe_id = "".join(ch for ch in strategy_id if ch.isalnum() or ch in ("_", "-"))
    if not safe_id:
        raise ValueError(f"Invalid strategy_id: {strategy_id}")
    return OVERRIDES_DIR / f"{safe_id}.json"


def load_overrides(strategy_id: str) -> dict[str, dict[str, Any]]:
    path = _override_file(strategy_id)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def save_overrides(strategy_id: str, overrides: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    OVERRIDES_DIR.mkdir(parents=True, exist_ok=True)
    cleaned: dict[str, dict[str, Any]] = {}
    for tid, item in (overrides or {}).items():
        if not isinstance(item, dict):
            continue
        entry: dict[str, Any] = {}
        for key in ("actual_buy_px", "actual_sell_px"):
            val = item.get(key)
            if val is not None and val != "":
                num = float(val)
                if num > 0:
                    entry[key] = round(num, 4)
        sh_val = item.get("actual_shares")
        if sh_val is not None and sh_val != "":
            sh_num = int(float(sh_val))
            if sh_num >= 0:
                entry["actual_shares"] = sh_num
        if item.get("note"):
            entry["note"] = str(item["note"])[:200]
        if entry:
            cleaned[str(tid)] = entry

    path = _override_file(strategy_id)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return cleaned


def clear_overrides(strategy_id: str) -> None:
    path = _override_file(strategy_id)
    if path.exists():
        path.unlink()


def _calc_buy_fee(amount: float) -> float:
    return max(5.0, amount * 0.00025) if amount > 0 else 0.0


def _calc_sell_fee(amount: float) -> float:
    return (max(5.0, amount * 0.00025) + amount * 0.0005) if amount > 0 else 0.0


def apply_overrides_and_recalc(
    sim_result: dict[str, Any],
    overrides: dict[str, dict[str, Any]],
    capital: float,
) -> dict[str, Any]:
    """
    Merge user-configured actual buy/sell prices & shares into strategy trades and
    recompute per-trade and portfolio actual returns (net of real commission & stamp duty).
    """
    trades = sim_result.get("trades", [])
    enriched_trades: list[dict[str, Any]] = []

    total_actual_pnl = 0.0
    total_actual_fees = 0.0
    total_rec_no_slip_pnl = 0.0
    actual_closed_wins = 0
    actual_closed_cnt = 0
    actual_holding_mv = 0.0
    actual_holding_cost = 0.0
    override_count = 0

    for t in trades:
        tid = t["trade_id"]
        ov = overrides.get(tid, {})
        has_ov = bool(ov)
        if has_ov:
            override_count += 1

        rec_buy = float(t["rec_buy_px"])
        rec_sell = float(t["rec_sell_px"]) if t.get("rec_sell_px") is not None else None
        latest_px = float(t["latest_px"]) if t.get("latest_px") is not None else rec_buy
        sim_shares = int(t["shares"])

        eff_shares = int(ov["actual_shares"]) if "actual_shares" in ov else sim_shares
        eff_buy = float(ov["actual_buy_px"]) if "actual_buy_px" in ov else rec_buy

        is_closed = (t["status"] == "closed") or ("actual_sell_px" in ov)
        if "actual_sell_px" in ov:
            eff_sell = float(ov["actual_sell_px"])
        elif t["status"] == "closed" and rec_sell is not None:
            eff_sell = rec_sell
        else:
            eff_sell = latest_px

        buy_val = eff_shares * eff_buy
        sell_val = eff_shares * eff_sell
        buy_fee = _calc_buy_fee(buy_val)
        sell_fee = _calc_sell_fee(sell_val) if is_closed else 0.0
        total_fee = buy_fee + sell_fee

        gross_ret = (eff_sell / eff_buy - 1.0) if (eff_buy > 0 and eff_shares > 0) else 0.0
        net_pnl = (sell_val - buy_val - total_fee) if eff_shares > 0 else 0.0
        net_ret = (net_pnl / (buy_val + buy_fee)) if (buy_val + buy_fee) > 0 else 0.0

        # Reference recommended no-slip net P&L for clean apples-to-apples comparison
        rec_ref_sell = rec_sell if (t["status"] == "closed" and rec_sell is not None) else latest_px
        rec_buy_val = sim_shares * rec_buy
        rec_sell_val = sim_shares * rec_ref_sell
        rec_ref_fee = _calc_buy_fee(rec_buy_val) + (_calc_sell_fee(rec_sell_val) if t["status"] == "closed" else 0.0)
        rec_no_slip_pnl = rec_sell_val - rec_buy_val - rec_ref_fee
        total_rec_no_slip_pnl += rec_no_slip_pnl

        total_actual_pnl += net_pnl
        total_actual_fees += total_fee
        if is_closed and eff_shares > 0:
            actual_closed_cnt += 1
            if net_pnl > 0:
                actual_closed_wins += 1
        elif eff_shares > 0:
            actual_holding_mv += sell_val
            actual_holding_cost += buy_val + buy_fee

        row = dict(t)
        row.update(
            {
                "actual_buy_px": ov.get("actual_buy_px"),
                "actual_sell_px": ov.get("actual_sell_px"),
                "actual_shares": ov.get("actual_shares"),
                "note": ov.get("note", ""),
                "has_override": has_ov,
                "eff_buy_px": round(eff_buy, 4),
                "eff_sell_px": round(eff_sell, 4),
                "eff_shares": eff_shares,
                "actual_status": "closed" if is_closed else "holding",
                "actual_gross_ret": round(gross_ret, 6),
                "actual_net_ret": round(net_ret, 6),
                "actual_net_pnl": round(net_pnl, 2),
                "actual_fees": round(total_fee, 2),
            }
        )
        enriched_trades.append(row)

    # Refresh current_holdings with actual prices
    trade_map = {t["trade_id"]: t for t in enriched_trades}
    enriched_holdings = []
    for h in sim_result.get("current_holdings", []):
        row = dict(h)
        t = trade_map.get(h["trade_id"])
        if t:
            row["actual_buy_px"] = t["actual_buy_px"]
            row["actual_sell_px"] = t["actual_sell_px"]
            row["eff_buy_px"] = t["eff_buy_px"]
            row["eff_shares"] = t["eff_shares"]
            row["actual_net_ret"] = t["actual_net_ret"]
            row["actual_net_pnl"] = t["actual_net_pnl"]
            row["actual_status"] = t["actual_status"]
        enriched_holdings.append(row)

    actual_total_ret = (total_actual_pnl / capital) if capital > 0 else 0.0
    rec_no_slip_ret = (total_rec_no_slip_pnl / capital) if capital > 0 else 0.0

    out = dict(sim_result)
    out["trades"] = enriched_trades
    out["current_holdings"] = enriched_holdings
    out["actual_summary"] = {
        "capital": round(capital, 2),
        "actual_total_pnl": round(total_actual_pnl, 2),
        "actual_total_ret": round(actual_total_ret, 6),
        "actual_equity": round(capital + total_actual_pnl, 2),
        "actual_fees": round(total_actual_fees, 2),
        "actual_win_rate": round(actual_closed_wins / actual_closed_cnt, 4) if actual_closed_cnt > 0 else None,
        "actual_closed_count": actual_closed_cnt,
        "actual_holding_mv": round(actual_holding_mv, 2),
        "rec_no_slip_pnl": round(total_rec_no_slip_pnl, 2),
        "rec_no_slip_ret": round(rec_no_slip_ret, 6),
        "override_count": override_count,
    }
    return out
