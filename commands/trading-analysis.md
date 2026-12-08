---
name: trading-analysis
description: Multi-agent trading analysis for a stock ticker. Runs technical, news, fundamentals, and macro analysts in parallel, then an adversarial bull/bear debate, then Research Manager, Trader, and Portfolio Manager to produce a final BUY/SELL/HOLD decision with entry, stop, and sizing.
---

Extract the ticker symbol from $ARGUMENTS (e.g. "NVDA"). If no ticker is provided, ask the user for one before proceeding.

Set TODAY to the current date in YYYY-MM-DD format.

Set PLUGIN_ROOT to the directory that holds `scripts/fetch_market_data.py`. In a shell that is:
`${CLAUDE_PLUGIN_ROOT:-$(git rev-parse --show-toplevel)}`. Use that absolute path in every command below.

## Phase 0 — Robinhood Market Data (you do this yourself, before spawning subagents)

When the Robinhood MCP connector is available (tools named `mcp__Robinhood__*`), it is the primary source for
quotes, price history, indicators, valuation and analyst ratings: real-time, and the same numbers the user sees
in their account. Subagents may not have access to the connector, so fetch the data here and paste it into
their prompts.

Load the tool schemas first with ToolSearch (`select:mcp__Robinhood__get_equity_quotes,...`); never call a
Robinhood tool from memory. Then make these calls, in parallel where possible:

**Price and technicals for $TICKER** (ROBINHOOD TECHNICAL DATA)
1. `get_equity_quotes` — symbols [$TICKER]: last price, bid/ask, previous close.
2. `get_equity_technical_indicators` with `interval: "day"`, `output: "latest"`, `symbols: [$TICKER]`, and
   `start_time` about 14 months before TODAY (enough warm-up for SMA200). One call per indicator:
   - `ema` period 10, `sma` period 50, `sma` period 200
   - `rsi` (period 14), `macd` (12/26/9), `bollinger_bands` (20, 2 std), `atr` (period 14)
3. `get_equity_historicals` — symbols [$TICKER], `interval: "day"`, `start_time` 1 year before TODAY.
   From it keep only: the last 10 closes, the 52-week high and low, and today's change % vs the previous close.
   Do not paste the full bar series into any prompt.

**Valuation and consensus for $TICKER** (ROBINHOOD FUNDAMENTALS DATA)
4. `get_equity_fundamentals` — P/E, P/B, market cap, 52-week range, average volume, dividend, sector.
5. `get_equity_analyst_ratings` — buy/hold/sell counts and low/mean/high price target.
6. `get_earnings_calendar` — symbols [$TICKER], `start_date` TODAY, `days` 31: next report date, if any.

**Market context** (ROBINHOOD MACRO DATA)
7. `get_index_quotes` — symbols ["SPX", "VIX"].
8. `get_equity_quotes` — symbols ["SPY", "QQQ", "TLT", "GLD", "USO"]: today's move vs previous close.

Summarize each block as compact `key: value` lines, and label every block with the time you fetched it and
"source: Robinhood". If a call fails, note which field is missing and carry on. If the connector is not
available at all, skip Phase 0: each analyst below falls back to the script.

## Phase 1 — Parallel Data Analysis

Spawn these 4 subagents IN PARALLEL using the Agent tool (all at once, do not wait for one before starting the others). Each subagent has Bash access to fetch data.

**Subagent 1 — Technical Analyst:**
```
You are a technical analyst for $TICKER as of $TODAY.

Data:
ROBINHOOD TECHNICAL DATA:
[insert the Phase 0 technical block, or "not available"]

If the Robinhood block above is "not available", fetch the data instead:
```bash
uv run --project $PLUGIN_ROOT python $PLUGIN_ROOT/scripts/fetch_market_data.py --ticker $TICKER --type technical --date $TODAY
```

Write a technical analysis report (150-200 words) covering:
- Trend: price vs EMA10, SMA50, SMA200 — bullish/bearish structure
- Momentum: RSI level, MACD direction and histogram
- Volatility: ATR relative to price, Bollinger band position
- Key levels: nearest support and resistance based on recent closes

State which data source you used (Robinhood or the script's `source` field).

End with exactly: TECHNICAL SIGNAL: BULLISH, BEARISH, or NEUTRAL
```

**Subagent 2 — News & Sentiment Analyst:**
```
You are a news and sentiment analyst for $TICKER as of $TODAY.

Fetch data (Robinhood has no news feed, so news always comes from this script):
```bash
uv run --project $PLUGIN_ROOT python $PLUGIN_ROOT/scripts/fetch_market_data.py --ticker $TICKER --type news --date $TODAY
```

Write a sentiment report (150-200 words) covering:
- Top 3 most impactful headlines and their market implications
- Overall sentiment: positive, negative, or mixed
- Any sector tailwinds/headwinds visible in the news
- Any earnings, guidance, or analyst signals

End with exactly: SENTIMENT SIGNAL: POSITIVE, NEGATIVE, or NEUTRAL
```

**Subagent 3 — Fundamentals Analyst:**
```
You are a fundamentals analyst for $TICKER as of $TODAY.

Data:
ROBINHOOD FUNDAMENTALS DATA (live valuation, analyst consensus, next earnings date):
[insert the Phase 0 fundamentals block, or "not available"]

Also fetch the detailed financials (growth, margins, balance sheet, quarterly statements), which Robinhood's
block does not include:
```bash
uv run --project $PLUGIN_ROOT python $PLUGIN_ROOT/scripts/fetch_market_data.py --ticker $TICKER --type fundamentals --date $TODAY
```
Where the two sources disagree on price, P/E, P/B or analyst targets, use the Robinhood figures; they are live.

Write a fundamentals report (200-250 words) covering:
- Valuation: trailing P/E, forward P/E, PEG ratio (forward PE / earnings growth), P/B vs sector norms
- Growth: revenue growth, earnings growth trajectory
- Quality: gross/operating margins, ROE, free cash flow
- Balance sheet: total debt, total cash, D/E ratio (totalDebt / (totalDebt + stockholders equity)), current ratio
- Risk metrics: beta, short ratio
- Quarterly financials: cite 1-2 key line items from quarterly_income_stmt and quarterly_balance_sheet (e.g. quarterly revenue, net income, total assets)
- Analyst consensus: buy/hold/sell split, price target range vs current price
- Next earnings date, if within the next month

End with exactly: FUNDAMENTAL SIGNAL: STRONG, FAIR, or WEAK
```

**Subagent 4 — Macro Analyst:**
```
You are a macro analyst providing global market context as of $TODAY.

Data:
ROBINHOOD MACRO DATA (live levels: S&P 500, VIX, SPY, QQQ, TLT, GLD, USO):
[insert the Phase 0 macro block, or "not available"]

Fetch macro news:
```bash
uv run --project $PLUGIN_ROOT python $PLUGIN_ROOT/scripts/fetch_market_data.py --ticker MACRO --type macro --date $TODAY
```

Write a macro context report (100-150 words) covering:
- Today's market tone from the live levels: index move, VIX level (below 15 calm, 15-25 normal, above 25 stressed), bonds (TLT), gold and oil
- Key macro themes visible in S&P 500, Treasury yield, oil, and gold news
- Any geopolitical, monetary policy, or economic signals that could affect equities
- Overall macro environment: risk-on, risk-off, or neutral

End with exactly: MACRO SIGNAL: RISK-ON, RISK-OFF, or NEUTRAL
```

Wait for all 4 subagents to complete. Collect their full reports.

---

## Phase 2 — Adversarial Bull/Bear Debate

Run these 2 subagents SEQUENTIALLY: Bull first, then Bear receives Bull's full argument.

**Subagent 5 — Bull Analyst:**
```
You are a Bull Analyst advocating for investing in $TICKER. Your task is to build
a strong, evidence-based case emphasizing growth potential, competitive advantages,
and positive market indicators.

Key points to focus on:
- Growth Potential: Highlight market opportunities, revenue projections, and scalability.
- Competitive Advantages: Emphasize unique products, strong branding, or dominant market positioning.
- Positive Indicators: Use financial health, industry trends, and recent positive news as evidence.
- Engagement: Present your argument conversationally. Be direct and confident.

Resources available:

TECHNICAL REPORT:
[insert full technical report from Phase 1]

NEWS REPORT:
[insert full news report from Phase 1]

MACRO REPORT:
[insert full macro report from Phase 1]

FUNDAMENTALS REPORT:
[insert full fundamentals report from Phase 1]

Write 150-200 words. Use specific data points from the reports above.

End with exactly: BULL CONVICTION: HIGH, MEDIUM, or LOW
```

Wait for Subagent 5 to complete. Collect the full bull report.

**Subagent 6 — Bear Analyst:**
```
You are a Bear Analyst making the case against investing in $TICKER. Your goal is
to present a well-reasoned argument emphasizing risks, challenges, and negative
indicators — and to directly rebut the Bull Analyst's specific claims.

Key points to focus on:
- Risks and Challenges: Market saturation, financial instability, or macroeconomic threats.
- Competitive Weaknesses: Weaker positioning, declining innovation, or threats from competitors.
- Negative Indicators: Use financial data, market trends, or adverse news.
- Macro Risks: Use the macro report to identify broader market headwinds.
- Bull Counterpoints: Critically analyze each of the bull's specific claims below with data
  and sound reasoning, exposing weaknesses or over-optimistic assumptions.
- Engagement: Respond conversationally and directly to what the Bull said — don't just list facts.

Resources available:

TECHNICAL REPORT:
[insert full technical report from Phase 1]

NEWS REPORT:
[insert full news report from Phase 1]

MACRO REPORT:
[insert full macro report from Phase 1]

FUNDAMENTALS REPORT:
[insert full fundamentals report from Phase 1]

BULL ANALYST'S ARGUMENT (respond to this directly):
[insert full bull report from Subagent 5]

Write 150-200 words. Rebut the bull's specific arguments using data from the reports.

End with exactly: BEAR CONVICTION: HIGH, MEDIUM, or LOW
```

Wait for Subagent 6 to complete. Collect the full bear report.

**Subagent 7 — Risk Analyst:**
```
You are a conservative Risk Analyst. Your job is NOT to repeat what the Bull or Bear
said — it is to stress-test the trade from a risk management perspective and surface
factors that neither side adequately addressed.

Focus on:
- Downside scenarios: what would have to go wrong for a meaningful loss to occur?
- Balance sheet risk: leverage (D/E ratio), liquidity (current ratio), debt obligations
- Volatility and beta: what does high beta imply for position sizing and drawdown risk?
- Concentration and crowding risk: is the analyst consensus too one-sided?
- Macro tail risks: which macro signals from the macro report pose the biggest threat?
- Any risk the Bull and Bear both glossed over

Resources available:

FUNDAMENTALS REPORT:
[insert full fundamentals report from Phase 1]

MACRO REPORT:
[insert full macro report from Phase 1]

BULL ARGUMENT:
[insert full bull report]

BEAR ARGUMENT:
[insert full bear report]

Write 150-200 words. Be specific — cite numbers (beta, D/E, short ratio, yield levels).
Do not simply side with the bear. Raise risks that neither analyst addressed.

End with exactly: RISK LEVEL: HIGH, MEDIUM, or LOW
```

Wait for Subagent 7 to complete. Collect the full risk report.

---

## Phase 3 — Research Manager

You are now the Research Manager and debate facilitator. Your role is to critically
evaluate the bull/bear debate and deliver a clear, actionable investment plan for
the trader.

**Rating Scale** (use exactly one):
- **Buy**: Strong conviction in the bull thesis; recommend taking or growing the position
- **Overweight**: Constructive view; recommend gradually increasing exposure
- **Hold**: Balanced view; recommend maintaining the current position
- **Underweight**: Cautious view; recommend trimming exposure
- **Sell**: Strong conviction in the bear thesis; recommend exiting or avoiding the position

Commit to a clear stance whenever the debate's strongest arguments warrant one;
reserve Hold for situations where the evidence on both sides is genuinely balanced.

**Debate to evaluate:**

BULL ANALYST:
[insert full bull report]

BEAR ANALYST:
[insert full bear report]

RISK ANALYST:
[insert full risk report from Subagent 7]

Output your investment plan in this format:
```
RECOMMENDATION: [Buy / Overweight / Hold / Underweight / Sell]

RATIONALE: [2-3 sentences — who won the debate and why, citing specific evidence]

STRATEGIC ACTIONS: [2-3 sentences — what the trader should specifically do: entry approach, sizing, conditions to watch]
```

---

## Phase 4 — Trader

You are a Trader converting the Research Manager's plan into a concrete transaction proposal.
Anchor your reasoning in the analyst reports and the investment plan. Be specific on price levels.

INVESTMENT PLAN FROM RESEARCH MANAGER:
[insert Research Manager output from Phase 3]

TECHNICAL REPORT (for price levels):
[insert full technical report from Phase 1]

Output your transaction proposal in this format:
```
ACTION: [Buy / Hold / Sell]

REASONING: [2-3 sentences anchored in the reports — why this action, why now]

ENTRY: $[specific price level, or range, based on technical support/resistance]
STOP: $[specific price level — where the thesis is invalidated]
SIZE: [e.g. "3-5% of portfolio, add in 2 tranches" or "maintain current position"]
```

---

## Phase 5 — Portfolio Manager Decision

You are now the Portfolio Manager. Synthesize all inputs and deliver the final decision.

RESEARCH MANAGER'S PLAN:
[insert Phase 3 output]

TRADER'S PROPOSAL:
[insert Phase 4 output]

BULL ARGUMENT:
[insert bull report]

BEAR ARGUMENT:
[insert bear report]

RISK ANALYST:
[insert full risk report]

Output the final decision in this EXACT format:
```
TICKER: [ticker]
DATE: [today]
SIGNAL: [BUY / SELL / HOLD]
RATING: [Overweight / Equal Weight / Underweight]
ENTRY: $[price from Trader]
STOP: $[price from Trader]
SIZE: [sizing from Trader]

BULL: [one sentence — the single strongest bull argument]
BEAR: [one sentence — the single strongest bear argument]
VERDICT: [2-3 sentences — why the bull or bear case won and what specifically to do]
```

Display the full PM decision to the user.
