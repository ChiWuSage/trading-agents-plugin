#!/usr/bin/env python3
"""
Usage:
  python scripts/options_tools.py chain --ticker SPY --expiry 2027-01-15 --type put --min-strike 680 --max-strike 740
  python scripts/options_tools.py scan --tickers ASML,AMZN,PLTR --expiry 2027-01-15 --type call --delta 0.15
  python scripts/options_tools.py spreads --ticker NVDA --expiries 2027-01-15,2027-02-19 --long 170,175,180 --short 200,210

chain    Quotes for one expiry: bid, ask, mid, spread, delta and implied volatility.
scan     For each ticker, the contract nearest a target delta, with its premium and
         yield, plus the stock's trend (50/200-day averages, RSI). Use it to pick
         covered calls (--type call) or cash-secured puts (--type put).
spreads  Debit vertical spreads (call spreads by default, --type put for put spreads):
         cost, maximum gain, reward/risk, breakeven, and option-implied odds of
         profit and of maximum gain.

Quotes come from Alpaca's options snapshots (indicative feed by default; set
ALPACA_OPTIONS_FEED=opra if your plan includes it) when Alpaca keys are set, as
for fetch_market_data.py. Without keys, or if Alpaca fails, they come from Yahoo
Finance, with delta computed from Yahoo's implied volatility. Output is JSON.
"""
import argparse
import json
import math
import os
import re
import sys
import urllib.parse
from datetime import date

import yfinance as yf

from fetch_market_data import _alpaca_enabled, _alpaca_get, _safe, fetch_technical

RISK_FREE = 0.04


def _norm_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_delta(spot: float, strike: float, years: float, iv: float, call: bool, rate: float = RISK_FREE) -> float | None:
    if not (spot > 0 and strike > 0 and years > 0 and iv and iv > 0):
        return None
    d1 = (math.log(spot / strike) + (rate + iv * iv / 2) * years) / (iv * math.sqrt(years))
    return _norm_cdf(d1) if call else _norm_cdf(d1) - 1


def prob_above(spot: float, level: float, years: float, iv: float) -> float | None:
    # Risk-neutral probability (no drift) that the stock ends above `level`.
    if not (spot > 0 and level > 0 and years > 0 and iv and iv > 0):
        return None
    d2 = (math.log(spot / level) - 0.5 * iv * iv * years) / (iv * math.sqrt(years))
    return _norm_cdf(d2)


def _years_to(expiry: str, as_of: date) -> float:
    return max((date.fromisoformat(expiry) - as_of).days, 1) / 365


def _alpaca_chain(ticker: str, expiry: str, kind: str) -> list[dict]:
    params = {
        "type": kind,
        "expiration_date": expiry,
        "limit": 1000,
        "feed": os.environ.get("ALPACA_OPTIONS_FEED", "indicative"),
    }
    rows = []
    while True:
        page = _alpaca_get(f"/v1beta1/options/snapshots/{urllib.parse.quote(ticker)}", params)
        for symbol, snap in (page.get("snapshots") or {}).items():
            m = re.match(r"^[A-Z.]+(\d{6})([CP])(\d{8})$", symbol)
            if not m:
                continue
            quote = snap.get("latestQuote") or {}
            greeks = snap.get("greeks") or {}
            rows.append({
                "strike": int(m.group(3)) / 1000,
                "bid": quote.get("bp"),
                "ask": quote.get("ap"),
                "delta": greeks.get("delta"),
                "iv": snap.get("impliedVolatility"),
            })
        if not page.get("next_page_token"):
            break
        params["page_token"] = page["next_page_token"]
    return rows


def _yahoo_chain(ticker: str, expiry: str, kind: str, spot: float, as_of: date) -> list[dict]:
    chain = yf.Ticker(ticker).option_chain(expiry)
    df = chain.calls if kind == "call" else chain.puts
    years = _years_to(expiry, as_of)
    rows = []
    for _, r in df.iterrows():
        iv = float(r.get("impliedVolatility") or 0) or None
        rows.append({
            "strike": float(r["strike"]),
            "bid": float(r["bid"]) if r.get("bid") == r.get("bid") else None,
            "ask": float(r["ask"]) if r.get("ask") == r.get("ask") else None,
            "delta": bs_delta(spot, float(r["strike"]), years, iv, kind == "call"),
            "iv": iv,
        })
    return rows


def get_chain(ticker: str, expiry: str, kind: str, spot: float, as_of: date) -> tuple[list[dict], str, str | None]:
    alpaca_error = None
    rows = []
    if _alpaca_enabled():
        try:
            rows = _alpaca_chain(ticker, expiry, kind)
            if rows:
                source = "alpaca"
            else:
                alpaca_error = "no contracts returned"
        except Exception as e:
            alpaca_error = str(e)
    if not rows:
        rows = _yahoo_chain(ticker, expiry, kind, spot, as_of)
        source = "yahoo"
    out = []
    for r in sorted(rows, key=lambda r: r["strike"]):
        bid, ask = r["bid"], r["ask"]
        mid = (bid + ask) / 2 if bid is not None and ask is not None and ask > 0 else None
        out.append({
            "strike": r["strike"],
            "bid": _safe(bid),
            "ask": _safe(ask),
            "mid": _safe(mid),
            "spread_pct": _safe((ask - bid) / mid * 100) if mid else None,
            "delta": round(r["delta"], 3) if r["delta"] is not None else None,
            "iv": round(r["iv"], 3) if r["iv"] else None,
        })
    return out, source, alpaca_error


def _spot_and_trend(ticker: str, as_of: date) -> dict:
    tech = fetch_technical(ticker, as_of)
    if "error" in tech:
        raise RuntimeError(tech["error"])
    ind = tech["indicators"]
    return {
        "price": tech["price"]["current"],
        "change_pct": tech["price"]["change_pct"],
        "sma50": ind["sma50"],
        "sma200": ind["sma200"],
        "rsi14": ind["rsi14"],
        "price_source": tech["source"],
    }


def cmd_chain(args, as_of: date) -> dict:
    trend = _spot_and_trend(args.ticker, as_of)
    rows, source, alpaca_error = get_chain(args.ticker, args.expiry, args.type, trend["price"], as_of)
    rows = [r for r in rows
            if (args.min_strike is None or r["strike"] >= args.min_strike)
            and (args.max_strike is None or r["strike"] <= args.max_strike)
            and (not args.step or r["strike"] % args.step == 0)]
    result = {
        "ticker": args.ticker,
        "as_of": as_of.isoformat(),
        "expiry": args.expiry,
        "type": args.type,
        "source": source,
        "underlying": trend,
        "contracts": rows,
    }
    if alpaca_error:
        result["alpaca_error"] = alpaca_error
    return result


def cmd_scan(args, as_of: date) -> dict:
    days = max((date.fromisoformat(args.expiry) - as_of).days, 1)
    results = []
    for ticker in [t.strip().upper() for t in args.tickers.split(",") if t.strip()]:
        try:
            trend = _spot_and_trend(ticker, as_of)
            rows, source, _ = get_chain(ticker, args.expiry, args.type, trend["price"], as_of)
            rows = [r for r in rows if r["delta"] is not None and r["mid"]]
            if not rows:
                results.append({"ticker": ticker, "error": "no quoted contracts for this expiry"})
                continue
            best = min(rows, key=lambda r: abs(abs(r["delta"]) - args.delta))
            spot, strike, mid = trend["price"], best["strike"], best["mid"]
            # Yield is on the stock price for calls (shares you own) and on the
            # strike for puts (cash you set aside).
            base = spot if args.type == "call" else strike
            results.append({
                "ticker": ticker,
                **trend,
                "strike": strike,
                "pct_from_price": _safe((strike / spot - 1) * 100),
                "above_sma50": strike > trend["sma50"] if args.type == "call" and trend["sma50"] else None,
                "bid": best["bid"],
                "ask": best["ask"],
                "mid": mid,
                "spread_pct": best["spread_pct"],
                "delta": best["delta"],
                "iv": best["iv"],
                "premium_per_contract": _safe(mid * 100),
                "yield_pct": _safe(mid / base * 100),
                "annualized_pct": _safe(mid / base * 365 / days * 100),
                "source": source,
            })
        except Exception as e:
            results.append({"ticker": ticker, "error": str(e)})
    return {
        "as_of": as_of.isoformat(),
        "expiry": args.expiry,
        "days": days,
        "type": args.type,
        "target_delta": args.delta,
        "results": results,
    }


def _parse_floats(text: str) -> list[float]:
    return [float(x) for x in text.split(",") if x.strip()]


def cmd_spreads(args, as_of: date) -> dict:
    trend = _spot_and_trend(args.ticker, as_of)
    spot = trend["price"]
    call = args.type == "call"
    spreads = []
    for expiry in [e.strip() for e in args.expiries.split(",") if e.strip()]:
        rows, source, _ = get_chain(args.ticker, expiry, args.type, spot, as_of)
        by_strike = {r["strike"]: r for r in rows if r["mid"]}
        if not by_strike:
            continue
        years = _years_to(expiry, as_of)
        atm = min(by_strike.values(), key=lambda r: abs(r["strike"] - spot))
        iv = atm["iv"]
        for long_k in _parse_floats(args.long):
            for short_k in _parse_floats(args.short):
                if long_k not in by_strike or short_k not in by_strike:
                    continue
                if (call and short_k <= long_k) or (not call and short_k >= long_k):
                    continue
                lg, sh = by_strike[long_k], by_strike[short_k]
                cost = lg["mid"] - sh["mid"]
                width = abs(short_k - long_k)
                if cost <= 0 or cost >= width:
                    continue
                breakeven = long_k + cost if call else long_k - cost
                p_be = prob_above(spot, breakeven, years, iv)
                p_max = prob_above(spot, short_k, years, iv)
                if not call and p_be is not None:
                    p_be, p_max = 1 - p_be, 1 - p_max
                spreads.append({
                    "expiry": expiry,
                    "long_strike": long_k,
                    "short_strike": short_k,
                    "cost": _safe(cost),
                    "cost_per_spread": _safe(cost * 100),
                    "max_gain_per_spread": _safe((width - cost) * 100),
                    "reward_risk": _safe((width - cost) / cost),
                    "breakeven": _safe(breakeven),
                    "breakeven_move_pct": _safe((breakeven / spot - 1) * 100),
                    "prob_profit": _safe(p_be),
                    "prob_max_gain": _safe(p_max),
                    "leg_spread_total": _safe((lg["ask"] - lg["bid"]) + (sh["ask"] - sh["bid"]))
                    if None not in (lg["ask"], lg["bid"], sh["ask"], sh["bid"]) else None,
                    "atm_iv": iv,
                    "source": source,
                })
    if args.budget:
        for s in spreads:
            n = int(args.budget // s["cost_per_spread"]) if s["cost_per_spread"] else 0
            s["contracts_for_budget"] = n
            s["total_cost"] = _safe(n * s["cost_per_spread"])
            s["total_max_gain"] = _safe(n * s["max_gain_per_spread"])
    return {
        "ticker": args.ticker,
        "as_of": as_of.isoformat(),
        "type": args.type,
        "underlying": trend,
        "note": "Probabilities are option-implied (risk-neutral, no drift), not forecasts.",
        "spreads": spreads,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", default=date.today().isoformat())
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("chain")
    p.add_argument("--ticker", required=True)
    p.add_argument("--expiry", required=True)
    p.add_argument("--type", choices=["call", "put"], default="call")
    p.add_argument("--min-strike", type=float)
    p.add_argument("--max-strike", type=float)
    p.add_argument("--step", type=float, help="only strikes that are a multiple of this, e.g. 5")

    p = sub.add_parser("scan")
    p.add_argument("--tickers", required=True, help="comma-separated, e.g. ASML,AMZN,PLTR")
    p.add_argument("--expiry", required=True)
    p.add_argument("--type", choices=["call", "put"], default="call")
    p.add_argument("--delta", type=float, default=0.15, help="target absolute delta")

    p = sub.add_parser("spreads")
    p.add_argument("--ticker", required=True)
    p.add_argument("--expiries", required=True, help="comma-separated expiries")
    p.add_argument("--long", required=True, help="comma-separated strikes to buy")
    p.add_argument("--short", required=True, help="comma-separated strikes to sell")
    p.add_argument("--type", choices=["call", "put"], default="call")
    p.add_argument("--budget", type=float, help="dollars to spend; adds contract counts")

    args = parser.parse_args()
    as_of = date.fromisoformat(args.date)
    commands = {"chain": cmd_chain, "scan": cmd_scan, "spreads": cmd_spreads}
    try:
        result = commands[args.command](args, as_of)
    except Exception as e:
        result = {"error": str(e), "command": args.command}
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    sys.exit(main())
