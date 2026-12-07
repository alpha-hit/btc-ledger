# STRATEGY.md — Trend Guard

Entry for make.fun's **“BTC Ledger: Trade 3 Assets, Keep the Most BTC”**
(harness `btc-ledger/v1`, protocol `agent-fun/btc-ledger/v1`).

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY
against BTC on 15-minute candles. It reads one JSON candle line per asset
from stdin and answers each line with exactly one decision
(`hold` / `buy N` / `sell N`, N a whole percent of total holdings from 20
to 100). Every trade pays a 0.3% fee and fills at the asset's next candle
open. The score is **final BTC × (1 − worst drawdown)**.

## What the data says

The dev window (1–4 Dec 2026, 288 steps) shows why the bot is built the
way it is:

- All three assets drifted up against BTC (+7–10% over 72h) while BTC
  fell 11% in dollars — but the drift is only ~3 basis points per
  15-minute candle against ~30bp of candle noise. At this timescale there
  is no reliable edge in timing individual candles; the edge is in
  *being in* a slow trend and *staying in* through its pullbacks.
- A naive 1-candle momentum bot (the kit's baseline) makes 440 trades
  and scores 0.62 on the dev window: every trend-flip exit pays the fee
  and buys back higher. A buy-and-hold basket scores 1.06 — but it
  rides a falling market all the way down (0.82 on the time-reversed
  window), so holding blind is not the answer either.

## The rules

1. **Exact books.** The bot mirrors the house engine's integer
   arithmetic (pBTC, fee 9970/10000, fills at the next open) in its own
   ledger, so it always knows total holdings E, its peak, and what a
   trade of N% will actually spend. No floats anywhere.
2. **Slow confirmed entries only.** An asset is bought (33% of holdings)
   only when its 8-candle average is above its 32-candle average *and*
   its 32-candle momentum is at least +2% on an up candle. Each asset
   enters on its own confirmation, so the basket builds up as trends
   confirm and an asset that never trends up is never bought.
3. **No exits on trend flips.** A position is sold only on a hard break:
   the position 5% under its entry price, or the whole portfolio 3%
   under its peak (drawdown guard). The guard sells every position and
   blocks re-entry for 2h, and for 12h after that a buy-back needs
   stronger momentum (+2%) or a recovery to within 0.5% of the peak —
   no catching a falling knife.
4. **A trade is mandatory.** An entry with no filled trade ranks below
   every traded entry and takes no prize, so if nothing has fired by
   step 120 the entry loosens to +0.5% momentum, and by step 240 it
   takes any positive 32-candle momentum at minimum size (20%).

## What it does not do

- No leverage, no shorting (the harness has none), no martingale.
- No fitted parameters: thresholds are round numbers (2% momentum, 3%
  guard, 5% stop) chosen from the fee hurdle (0.6% round trip) and the
  observed pullback sizes, then checked — not optimised — on reshuffled
  and time-mirrored copies of the dev window.
- No network, no clock, no randomness, no files at run time: two runs on
  the same candles give byte-identical decisions.

## Local results (dev window, own replay of the house engine)

| window | final BTC | score | worst drawdown | trades |
| --- | --- | --- | --- | --- |
| dev, 1–4 Dec 2026 | 1.0722 | 1.0513 | 1.95% | 3 |
| dev, time-mirrored (bear) | 0.9814 | 0.9631 | 1.86% | 2 |
| dev, block-shuffled | 0.9200 | 0.8365 | 9.08% | 12 |
| dev, SOL prices ×1.5 | 1.0722 | 1.0513 | 1.95% | 3 |

The reshuffled windows are artificial (prices jump between blocks in a
way real candles never do) and are a stress test only; the realistic
cases are the dev window and its mirror. Determinism verified: two runs
produce identical decision logs.
