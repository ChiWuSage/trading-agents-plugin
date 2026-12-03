#!/usr/bin/env python3
"""
Usage:
  python scripts/backtest_options.py stats --ticker ASML
  python scripts/backtest_options.py covered-call --ticker ASML --delta 0.15
  python scripts/backtest_options.py covered-call --ticker ASML --otm 0.47 --hold-days 440
  python scripts/backtest_options.py short-put --ticker SPY --delta 0.20
  python scripts/backtest_options.py wheel --ticker SPY --delta 0.25 --margin-rate 0.0475
  python scripts/backtest_options.py long-call --ticker SPY --moneyness 0.85 --hold-days 365
  python scripts/backtest_options.py margin --ticker SPY --margin-rate 0.0475

stats         Realized volatility, CAGR, drawdowns, yearly returns, and how often the
              stock moves more than 3-20% between monthly expiries.
covered-call  Sell a call on 100 shares; if it ends in the money, buy it back so you
              keep the shares. Reports the option P&L only (the shares are held either way).
short-put     Sell a put; if it ends in the money, settle at the loss (as if assigned and
              sold at once).
wheel         Sell puts until assigned, then hold the shares and sell calls at or above
              the assignment strike until called away. Charges margin interest while
              holding shares.
long-call     Buy a call and hold it to expiry. --margin-rate charges interest on the premium.
margin        Buy the stock with borrowed money: price return including dividends, minus interest.

Trades open on each monthly expiry (third Friday). Without --hold-days each trade
runs to the next monthly expiry; with it, a new trade opens every month and runs
that many calendar days, so trades overlap and yearly figures are averages.

Option prices are Black-Scholes estimates, not real fills: implied volatility is
--iv-mult times trailing realized volatility (30 trading days for monthly trades,
one year for longer ones), with a floor of --iv-floor. There is no bid-ask spread,
skew, early exercise or taking profit early. Prices are split- and dividend-adjusted.
Results are percent of the stock price at entry. Output is JSON.
"""
import argparse
import json
import math
import sys
from datetime import date

import numpy as np
import pandas as pd

from fetch_market_data import _history, _safe


def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(spot: float, strike: float, years: float, iv: float, call: bool, rate: float) -> tuple[float, float]:
    d1 = (math.log(spot / strike) + (rate + iv * iv / 2) * years) / (iv * math.sqrt(years))
    d2 = d1 - iv * math.sqrt(years)
    call_px = spot * _norm_cdf(d1) - strike * math.exp(-rate * years) * _norm_cdf(d2)
    if call:
        return call_px, _norm_cdf(d1)
    return call_px - spot + strike * math.exp(-rate * years), _norm_cdf(d1) - 1


def strike_for_delta(spot: float, years: float, iv: float, call: bool, target: float, rate: float) -> float:
    # Bisection on strike for the requested absolute delta.
    lo, hi = (spot, spot * 3) if call else (spot * 0.3, spot)
    for _ in range(60):
        k = (lo + hi) / 2
        _, d = bs_price(spot, k, years, iv, call, rate)
        if abs(d) > target:
            lo, hi = (k, hi) if call else (lo, k)
        else:
            lo, hi = (lo, k) if call else (k, hi)
    return (lo + hi) / 2


def load_closes(ticker: str, start: date, end: date) -> tuple[pd.Series, str]:
    hist, source, err = _history(ticker, start, end)
    if hist.empty:
        raise RuntimeError(f"No price data for {ticker}" + (f" ({err})" if err else ""))
    close = hist["Close"].astype(float)
    idx = pd.to_datetime(close.index)
    if idx.tz is not None:
        idx = idx.tz_convert(None)
    close.index = idx.normalize()
    return close[~close.index.duplicated(keep="last")], source


def monthly_expiries(close: pd.Series, start: pd.Timestamp) -> list[pd.Timestamp]:
    days = close.index
    out = []
    for p in pd.period_range(days[0], days[-1], freq="M"):
        first = pd.Timestamp(p.year, p.month, 1)
        third_friday = first + pd.Timedelta(days=(4 - first.weekday()) % 7) + pd.Timedelta(weeks=2)
        on_or_before = days[days <= third_friday]
        if len(on_or_before):
            out.append(on_or_before[-1])
    return sorted(e for e in set(out) if e >= start)


class Model:
    def __init__(self, close: pd.Series, args):
        self.close = close
        self.logret = np.log(close).diff().dropna()
        self.args = args

    def iv(self, at: pd.Timestamp, window: int) -> float:
        rv = self.logret[:at][-window:].std() * math.sqrt(252)
        return max(rv * self.args.iv_mult, self.args.iv_floor)

    def trades(self, expiries: list[pd.Timestamp]):
        # (entry, exit) pairs: back-to-back monthly cycles, or overlapping fixed-length trades.
        days = self.close.index
        if not self.args.hold_days:
            return list(zip(expiries[:-1], expiries[1:]))
        pairs = []
        for a in expiries:
            target = a + pd.Timedelta(days=self.args.hold_days)
            if target > days[-1]:
                break
            pairs.append((a, days[days <= target][-1]))
        return pairs

    def window(self) -> int:
        return 252 if (self.args.hold_days or 0) > 60 else 30


def _summarize(rows: list[dict], overlapping: bool, hold_days: int | None) -> dict:
    df = pd.DataFrame(rows).set_index("exit")
    pnl = df["pnl"]
    by_year = pnl.groupby(lambda d: d.year)
    summary = {
        "trades": len(df),
        "win_rate_pct": _safe((pnl > 0).mean() * 100),
        "best_trade_pct": _safe(pnl.max() * 100),
        "worst_trade_pct": _safe(pnl.min() * 100),
    }
    if overlapping:
        years_per_trade = hold_days / 365
        summary["avg_pnl_per_trade_pct"] = _safe(pnl.mean() * 100)
        summary["median_pnl_per_trade_pct"] = _safe(pnl.median() * 100)
        summary["avg_pnl_per_year_pct"] = _safe(pnl.mean() / years_per_trade * 100)
        yearly = {str(y): _safe(v * 100) for y, v in by_year.mean().items()}
        yearly_note = "average P&L per trade, by exit year"
    else:
        yearly_sum = by_year.sum()
        summary["avg_pnl_per_year_pct"] = _safe(yearly_sum.mean() * 100)
        summary["worst_year_pct"] = _safe(yearly_sum.min() * 100)
        cum = pnl.cumsum()
        summary["max_drawdown_pct"] = _safe((cum - cum.cummax()).min() * 100)
        yearly = {str(y): _safe(v * 100) for y, v in yearly_sum.items()}
        yearly_note = "sum of monthly P&L, by year"
    return {"summary": summary, "yearly_pct": yearly, "yearly_note": yearly_note}


def run_option(model: Model, expiries, kind: str) -> dict:
    a = model.args
    call = kind in ("covered-call", "long-call")
    rows = []
    for entry, exit_ in model.trades(expiries):
        spot = model.close[entry]
        years = (exit_ - entry).days / 365
        iv = model.iv(entry, model.window())
        if kind == "long-call":
            strike = spot * a.moneyness
        elif a.otm is not None:
            strike = spot * (1 + a.otm) if call else spot * (1 - a.otm)
        else:
            strike = strike_for_delta(spot, years, iv, call, a.delta, a.rate)
        premium, delta = bs_price(spot, strike, years, iv, call, a.rate)
        st = model.close[exit_]
        intrinsic = max(st - strike, 0) if call else max(strike - st, 0)
        if kind == "long-call":
            pnl = intrinsic - premium - premium * (a.margin_rate or 0) * years
        else:
            pnl = premium - intrinsic
        rows.append({
            "exit": exit_, "pnl": pnl / spot, "premium": premium / spot,
            "paid_back": intrinsic / spot, "in_the_money": intrinsic > 0,
            "on_premium": pnl / premium if premium else 0.0, "delta": delta,
            "stock_move": st / spot - 1,
        })
    out = _summarize(rows, bool(a.hold_days), a.hold_days)
    df = pd.DataFrame(rows)
    s = out["summary"]
    s["avg_premium_pct_of_price"] = _safe(df["premium"].mean() * 100)
    s["avg_delta"] = _safe(df["delta"].abs().mean())
    s["ended_in_the_money_pct"] = _safe(df["in_the_money"].mean() * 100)
    s["avg_stock_move_pct"] = _safe(df["stock_move"].mean() * 100)
    if kind == "long-call":
        s["avg_return_on_premium_pct"] = _safe(df["on_premium"].mean() * 100)
        s["median_return_on_premium_pct"] = _safe(df["on_premium"].median() * 100)
        s["lost_over_half_pct"] = _safe((df["on_premium"] < -0.5).mean() * 100)
        s["lost_everything_pct"] = _safe((df["on_premium"] <= -0.99).mean() * 100)
    else:
        collected, paid = df["premium"].sum(), df["paid_back"].sum()
        s["premium_collected_pct"] = _safe(collected * 100)
        s["paid_back_pct"] = _safe(paid * 100)
        s["kept_pct_of_premium"] = _safe((collected - paid) / collected * 100) if collected else None
    return out


def run_wheel(model: Model, expiries) -> dict:
    a = model.args
    rows = []
    holding, basis = False, None
    assigned = called = months_holding = 0
    for entry, exit_ in zip(expiries[:-1], expiries[1:]):
        spot, st = model.close[entry], model.close[exit_]
        years = (exit_ - entry).days / 365
        iv = model.iv(entry, 30)
        if not holding:
            k = strike_for_delta(spot, years, iv, False, a.delta, a.rate)
            prem, _ = bs_price(spot, k, years, iv, False, a.rate)
            pnl = prem - max(k - st, 0)
            if st < k:
                holding, basis = True, k
                assigned += 1
        else:
            months_holding += 1
            k = max(strike_for_delta(spot, years, iv, True, a.delta, a.rate), basis)
            prem, _ = bs_price(spot, k, years, iv, True, a.rate)
            pnl = (st - spot) + prem - max(st - k, 0) - (a.margin_rate or 0) * years * spot
            if st > k:
                holding = False
                called += 1
        rows.append({"exit": exit_, "pnl": pnl / spot})
    out = _summarize(rows, False, None)
    out["summary"].update({
        "times_assigned": assigned,
        "times_called_away": called,
        "months_holding_shares": months_holding,
        "months_total": len(rows),
    })
    return out


def run_margin(model: Model, expiries) -> dict:
    rate = model.args.margin_rate or 0
    rows = [{"exit": b, "pnl": model.close[b] / model.close[a] - 1 - rate * (b - a).days / 365}
            for a, b in zip(expiries[:-1], expiries[1:])]
    return _summarize(rows, False, None)


def run_stats(close: pd.Series, expiries) -> dict:
    r = np.log(close).diff().dropna()
    years = (close.index[-1] - close.index[0]).days / 365
    dd = close / close.cummax() - 1
    cycle = pd.Series([close[e] for e in expiries], index=expiries).pct_change().dropna()
    yearly = close.resample("YE").last().pct_change().dropna()
    return {
        "first_date": close.index[0].date().isoformat(),
        "last_date": close.index[-1].date().isoformat(),
        "last_close": _safe(close.iloc[-1]),
        "realized_vol_pct": {
            "20d": _safe(r[-20:].std() * math.sqrt(252) * 100),
            "60d": _safe(r[-60:].std() * math.sqrt(252) * 100),
            "1y": _safe(r[-252:].std() * math.sqrt(252) * 100),
            "all": _safe(r.std() * math.sqrt(252) * 100),
        },
        "cagr_pct": _safe(((close.iloc[-1] / close.iloc[0]) ** (1 / years) - 1) * 100) if years > 0 else None,
        "max_drawdown_pct": _safe(dd.min() * 100),
        "max_drawdown_date": dd.idxmin().date().isoformat(),
        "current_drawdown_pct": _safe(dd.iloc[-1] * 100),
        "yearly_return_pct": {str(d.year): _safe(v * 100) for d, v in yearly.items()},
        "monthly_cycles": len(cycle),
        "monthly_move_odds_pct": {
            f"{int(k * 100)}%": {"up_more": _safe((cycle > k).mean() * 100), "down_more": _safe((cycle < -k).mean() * 100)}
            for k in (0.03, 0.05, 0.07, 0.10, 0.15, 0.20)
        },
        "best_month_pct": _safe(cycle.max() * 100),
        "worst_month_pct": _safe(cycle.min() * 100),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["stats", "covered-call", "short-put", "wheel", "long-call", "margin"])
    parser.add_argument("--ticker", required=True)
    parser.add_argument("--start", default="2016-01-01", help="first trade date (data loads from a year earlier)")
    parser.add_argument("--end", default=date.today().isoformat())
    parser.add_argument("--delta", type=float, default=0.15, help="absolute delta of the option sold")
    parser.add_argument("--otm", type=float, help="strike as a fraction away from the price instead of --delta, e.g. 0.12")
    parser.add_argument("--moneyness", type=float, default=1.0, help="long-call strike / price, e.g. 0.85 for 15%% in the money")
    parser.add_argument("--hold-days", type=int, help="calendar days per trade; trades overlap")
    parser.add_argument("--margin-rate", type=float, default=0.0, help="annual interest rate, e.g. 0.0475")
    parser.add_argument("--iv-mult", type=float, default=1.15, help="implied vol = this x realized vol")
    parser.add_argument("--iv-floor", type=float, default=0.12)
    parser.add_argument("--rate", type=float, default=0.04, help="risk-free rate for option pricing")
    args = parser.parse_args()

    try:
        start = pd.Timestamp(args.start)
        end = date.fromisoformat(args.end)
        close, source = load_closes(args.ticker, (start - pd.Timedelta(days=400)).date(), end)
        expiries = monthly_expiries(close, start)
        if len(expiries) < 3:
            raise RuntimeError("not enough history after --start")
        if args.command == "stats":
            body = run_stats(close[close.index >= start], expiries)
        else:
            model = Model(close, args)
            if args.command == "wheel":
                body = run_wheel(model, expiries)
            elif args.command == "margin":
                body = run_margin(model, expiries)
            else:
                body = run_option(model, expiries, args.command)
        params = {k: v for k, v in vars(args).items() if v is not None and k not in ("command", "ticker")}
        result = {"ticker": args.ticker, "command": args.command, "source": source, "params": params, **body}
    except Exception as e:
        result = {"error": str(e), "ticker": args.ticker, "command": args.command}
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    sys.exit(main())
