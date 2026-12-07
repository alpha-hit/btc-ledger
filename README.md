# btc-ledger

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/alpha-hit/btc-ledger/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/alpha-hit/btc-ledger/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

**Trend Guard** — a deterministic trading bot for make.fun's “BTC Ledger:
Trade 3 Assets, Keep the Most BTC” bounty ($50 in USDC). It starts with
1 BTC of paper money, trades ETH, SOL and RAY against BTC on 15-minute
candles, and is scored on final BTC × (1 − worst drawdown). It buys only
on a confirmed slow trend (8-candle average above the 32-candle average
with 32-candle momentum over +2%), never exits on candle noise, and sells
only on a hard break — a position 5% under its entry or the portfolio 3%
under its peak. See [STRATEGY.md](STRATEGY.md) for the full write-up and
local results (dev window: final 1.0722 BTC, score 1.0513, 1.95% worst
drawdown, 3 trades).

## Run it

```sh
python3 main.py
```

The bot reads one JSON candle line per asset on stdin
(`{"asset":"ETH","t":...,"open":"...","high":"...","low":"...","close":"...","volume":"0"}`,
prices in pBTC) and writes exactly one decision per line on stdout
(`{"action":"hold"}` or `{"action":"buy","pct":N}` / `{"action":"sell","pct":N}`),
then exits at end of input. Standard library only; Python 3.13, no
network, no files, no randomness — two runs on the same candles give
byte-identical decisions.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
