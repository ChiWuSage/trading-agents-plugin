# trading-agents-plugin

Multi-agent trading analysis as a Claude Code plugin — powered entirely by your Claude subscription, no external LLM API cost.

## Install

```
/plugin marketplace add lucemia/trading-agents-plugin
/plugin install trading-agents-plugin
```

Then install the Python data dependency (fetches market data via yfinance):

```bash
git clone https://github.com/lucemia/trading-agents-plugin
cd trading-agents-plugin
uv sync   # or: pip install yfinance pandas
```

## Usage

```
/trading-analysis NVDA
/trading-analysis GOOG
/trading-analysis SOXL
```

## Pipeline

```
Phase 1 (parallel):    Technical + News + Fundamentals + Macro analyst
Phase 2 (sequential):  Bull → Bear rebuts Bull directly → Risk Analyst stress-tests both
Phase 3:               Research Manager synthesizes all three voices
Phase 4:               Trader sets entry / stop / size anchored to technicals
Phase 5:               Portfolio Manager → final BUY / SELL / HOLD
```

7 subagents total. Each phase uses Claude Code's native `Agent` tool. Data is fetched for free via [yfinance](https://github.com/ranaroussi/yfinance) — no OpenAI, Anthropic, or any other LLM API key required.

## What each analyst covers

| Analyst | Coverage |
|---------|---------|
| **Technical** | EMA10/SMA50/SMA200 trend, RSI14, MACD, Bollinger Bands, ATR, key support/resistance |
| **News** | Top headlines, sentiment, sector tailwinds/headwinds, earnings signals |
| **Fundamentals** | P/E, forward P/E, PEG, P/B, revenue/earnings growth, margins, ROE, FCF, D/E ratio, current ratio, beta, short ratio, quarterly income/balance sheet statements, analyst consensus |
| **Macro** | S&P 500, 10Y Treasury, gold, oil news — geopolitical/monetary policy signals |
| **Bull** | Strongest buy case using all Phase 1 data |
| **Bear** | Directly rebuts Bull's specific claims with data |
| **Risk** | Stress-tests both sides — crowding risk, beta drawdown scenarios, tail risks neither Bull nor Bear addressed |

## Sample output

```
TICKER: NVDA
DATE:   2026-05-02
SIGNAL: BUY
RATING: Overweight
ENTRY:  $197–$199 (tranche 1); $188–$190 (tranche 2 if macro deteriorates)
STOP:   $183 (below SMA200)
SIZE:   2–3% of portfolio initial; reserve 2% for second tranche

BULL: PEG 0.18, FCF $58.1B, net cash $51B, and 57 analysts pricing in 35% upside —
      NVDA's AI dominance is structurally mispriced.
BEAR: Beta 2.33 in RISK-OFF macro with crowded longs means a guidance miss could
      trigger a 20%+ unwind against a 30.7x P/B backdrop.
VERDICT: Bull wins on fundamentals — no operational weakness identified. Risk Analyst
         flagged crowding and ~23% beta drawdown scenario, reducing sizing to 2–3%
         initial with staged second entry near SMA50.
```

## Data sources

### Robinhood (preferred when connected)

If the Robinhood MCP connector is connected to your Claude session, `/trading-analysis` pulls its market data from Robinhood first: the orchestrating agent fetches it once (Phase 0) and passes it to the analysts.

| Data | From Robinhood | Still from the script |
|------|----------------|-----------------------|
| Price, technicals (EMA10, SMA50/200, RSI, MACD, Bollinger, ATR, last 10 closes, 52-week range) | ✅ live quote + Robinhood-computed indicators | only if Robinhood isn't connected |
| Valuation (P/E, P/B, market cap), analyst ratings and price targets, next earnings date | ✅ | |
| Growth, margins, balance sheet, quarterly statements | | yfinance |
| Market context (S&P 500, VIX, SPY, QQQ, TLT, GLD, USO) | ✅ live levels | macro news from Yahoo / Alpaca |
| Company news | (no news feed) | Yahoo / Alpaca |

Robinhood data only exists inside a Claude session. For standalone scripts and backtests, use Yahoo or Alpaca as below.

### Yahoo and Alpaca (scripts)

By default the scripts get all data from Yahoo Finance via yfinance. To use [Alpaca](https://alpaca.markets) for price bars and news instead, set your key in the environment or in a `.env` file at the repo root:

```bash
APCA_API_KEY_ID=your-key-id
APCA_API_SECRET_KEY=your-secret
```

`ALPACA_API_KEY` and `ALPACA_SECRET_KEY` are accepted as alternative names.

| Data | With Alpaca key | Without |
|------|-----------------|---------|
| Daily price bars (technical) | Alpaca (SIP feed; set `ALPACA_DATA_FEED=iex` if your plan rejects SIP) | yfinance |
| Company news | Alpaca news, filtered to the `--date` you pass | yfinance / Yahoo RSS, always latest |
| Macro news | Alpaca news on SPY, IEF, GLD, USO | Yahoo news on ^GSPC, ^TNX, GC=F, CL=F |
| Fundamentals | yfinance (Alpaca has no fundamentals) | yfinance |

If an Alpaca request fails, the script falls back to Yahoo. Each JSON result has a `source` field showing which one it used, and technical results include `alpaca_error` when the fallback happened.

## Options tools

Two scripts for options income strategies (covered calls, cash-secured puts, the wheel, call spreads). Both print JSON and use the same Alpaca / Yahoo data setup as above.

`scripts/options_tools.py` works with live option quotes:

```bash
# One expiry's quotes: bid, ask, mid, spread %, delta, implied vol
uv run python scripts/options_tools.py chain --ticker SPY --expiry 2027-01-15 --type put --min-strike 680 --max-strike 740 --step 10

# The contract nearest a target delta for each ticker, with premium, yield and trend
uv run python scripts/options_tools.py scan --tickers ASML,AMZN,PLTR --expiry 2027-01-15 --type call --delta 0.15

# Compare debit call spreads, with option-implied odds and contract counts for a budget
uv run python scripts/options_tools.py spreads --ticker NVDA --expiries 2027-01-15,2027-02-19 --long 170,175 --short 200,210 --budget 2500
```

Alpaca quotes use its free indicative feed unless you set `ALPACA_OPTIONS_FEED=opra`. Without Alpaca keys, quotes come from Yahoo and delta is computed from Yahoo's implied volatility.

`scripts/backtest_options.py` tests a strategy on price history with Black-Scholes premiums, opening a trade each monthly expiry:

```bash
uv run python scripts/backtest_options.py stats --ticker ASML                     # volatility, drawdowns, monthly move odds
uv run python scripts/backtest_options.py covered-call --ticker ASML --delta 0.15  # sell monthly calls, buy back if in the money
uv run python scripts/backtest_options.py covered-call --ticker ASML --otm 0.47 --hold-days 440   # long-dated calls
uv run python scripts/backtest_options.py short-put --ticker SPY --delta 0.20
uv run python scripts/backtest_options.py wheel --ticker SPY --delta 0.25 --margin-rate 0.0475
uv run python scripts/backtest_options.py long-call --ticker SPY --moneyness 0.85 --hold-days 365 --margin-rate 0.0475
uv run python scripts/backtest_options.py margin --ticker SPY --margin-rate 0.0475   # buy and hold with borrowed money
```

Premiums are model estimates (implied vol = `--iv-mult` × trailing realized vol), with no bid-ask spread, skew or early exits, so treat results as a comparison between strategies rather than a forecast. Run with `--help` for all options.

## Additional skills

`skills/` also bundles 68 trading, DeFi and quant skills from [agiprolabs/claude-trading-skills](https://github.com/agiprolabs/claude-trading-skills) (MIT): market data APIs, on-chain analysis, backtesting, risk and position sizing, statistical and ML methods, execution, and tax tooling. Most target crypto and Solana; skills such as `risk-management`, `position-sizing`, `volatility-modeling`, `regime-detection`, `options-pricing` and `backtrader` apply to equities too. Claude picks them up automatically based on the request.

Upstream commit and license: [`third_party/claude-trading-skills/`](third_party/claude-trading-skills/). Execution skills (`raptor-dex`, `jito-bundles`, `solana-tx-building`, `dex-execution`) can submit real on-chain transactions in live mode; they default to demo or simulation.

## Requirements

- [Claude Code](https://claude.ai/code) with an active subscription
- Python 3.10+, [uv](https://github.com/astral-sh/uv) (or pip)

## Manual install (alternative)

If you prefer not to use the plugin system:

```bash
git clone https://github.com/lucemia/trading-agents-plugin
cd trading-agents-plugin
uv sync
mkdir -p ~/.claude/commands
cp .claude/commands/trading-analysis.md ~/.claude/commands/
```

Then update the script path in `~/.claude/commands/trading-analysis.md` to match your local clone path.

## Inspiration

Inspired by [TradingAgents](https://github.com/TauricResearch/TradingAgents) — a multi-agent LLM trading framework by Tauric Research. This project adapts their analyst pipeline design as a native Claude Code plugin, replacing the LangGraph/OpenAI stack with Claude's built-in `Agent` tool and yfinance for free market data.

## License

MIT
