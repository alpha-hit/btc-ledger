# Trend Guard: a deterministic trend-following BTC-ledger bot.
#
# Entry for make.fun's "BTC Ledger: Trade 3 Assets, Keep the Most BTC"
# (harness btc-ledger/v1, protocol agent-fun/btc-ledger/v1).
#
# The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY
# against BTC on 15-minute candles. It reads one JSON candle line per asset
# from stdin and answers each line with exactly one decision before the
# next line arrives: {"action":"hold"} | {"action":"buy","pct":N} |
# {"action":"sell","pct":N}, N a whole number from 20 to 100 (percent of
# total holdings). Every trade pays a 0.3% fee and fills at the asset's
# next candle open.
#
# How it decides (see STRATEGY.md for the full write-up):
#   * It keeps an exact integer ledger of its own BTC balance, positions
#     and pending orders, replicating the house engine's arithmetic, so it
#     always knows its total holdings E and what a trade of N% will cost.
#   * It buys an asset it does not hold only once that asset's slow trend
#     is confirmed: the 8-candle average sits above the 32-candle average
#     and the 32-candle momentum clears +2%. One third of holdings per
#     asset, so a confirmed basket can reach near-full exposure.
#   * It does NOT exit on trend flips: at 15-minute scale the trend signal
#     flips on noise, and each flip pays the 0.3% fee and buys back higher.
#     It exits only on a hard break: a single position 5% under its entry,
#     or the whole portfolio 3% under its peak (drawdown guard). The score
#     is final BTC times (1 - worst drawdown), so the guard caps how much
#     of a reversal the bot rides down, while the wide threshold keeps it
#     from selling ordinary pullbacks and missing the recovery.
#   * Everything is integer arithmetic on the exact pBTC prices the harness
#     sends. No floats, no randomness, no clock, no network, no files: two
#     runs on the same candles give byte-identical answers.
#
# Standard library only. Run as: python3 -P -s main.py

import json
import sys

STEP_MS = 15 * 60_000            # one candle step, in ms
START_PBTC = 1_000_000_000_000   # 1 BTC in pBTC
FEE_NUM = 9970                   # 0.3% fee: keep 9970 of every 10000
FEE_DEN = 10000
SCALE = 10 ** 12                 # pBTC per BTC; qty is counted in 10^-12 units

# --- Strategy parameters (all in basis points unless noted) -----------------
FAST_N = 8                       # fast average: last 8 closes (2h)
SLOW_N = 32                      # slow average: last 32 closes (8h)
MOM_N = 32                       # momentum lookback, in candles (8h)
BUY_MOM_MIN = 200                # buy only if 32-candle momentum >= +2.00%
BUY_TREND_MIN = 0                # buy only if fast avg >= slow avg
BUY_PCT = 33                     # buy size: a third of holdings per asset
STOP_LOSS_BPS = 500              # exit if close is 5.00% under the entry price
MAX_ALT_PCT = 99                 # never let alt positions exceed 99% of holdings
GUARD_DD_BPS = 300               # portfolio drawdown guard: 3.00% under the peak
GUARD_COOLDOWN_STEPS = 8         # no new buys for 8 steps (2h) after the guard fires
REENTRY_BPS = 50                 # after the guard fires, no buys until holdings
                                 # recover to within 0.50% of the peak ...
REENTRY_STEPS = 48               # ... or 48 steps (12h) have passed since it fired
REENTRY_MOM_MIN = 200            # ... and a buy back in needs stronger momentum
EARLY_STEP = 120                 # if no trade filled by this step, loosen entry a little
EARLY_MOM_MIN = 50
EARLY_SIZE = 30
LAST_STEP = 240                  # last resort: still no trade by this step, take
LAST_MOM_MIN = 0                 # any positive 32-candle momentum at minimum size
LAST_SIZE = 20                   # (a no-trade entry ranks below every traded one)

HOLD = {"action": "hold"}
ASSETS = ("ETH", "SOL", "RAY")


def value_pbtc(qty, price_pbtc):
    """BTC value of qty (in 1e-12 units) at price_pbtc (pBTC per whole unit)."""
    return qty * price_pbtc // SCALE


class AssetState:
    """Per-asset view: close history, position, entry price, pending order."""

    __slots__ = ("closes", "qty", "entry", "pending")

    def __init__(self):
        self.closes = []     # closes, oldest first, pBTC ints
        self.qty = 0         # position in 1e-12 units (0 when flat)
        self.entry = 0       # open (pBTC) the current position filled at, else 0
        self.pending = None  # None or ("buy", spend_pbtc, t) / ("sell", qty, t)


class Ledger:
    """The bot's own books, mirroring the house engine's integer arithmetic."""

    def __init__(self):
        self.balance = START_PBTC
        self.assets = {a: AssetState() for a in ASSETS}
        self.latest = {a: 0 for a in ASSETS}   # latest close seen per asset
        self.peak = START_PBTC                 # peak total holdings so far
        self.step = 0                          # steps seen (distinct t values)
        self.last_t = None
        self.trades_filled = 0
        self.guard_until_step = -1             # buys blocked while step < this
        self.guard_fired_step = -1             # step the drawdown guard last fired

    def total_holdings(self):
        """E: BTC balance plus every position valued at its latest close."""
        total = self.balance
        for a in ASSETS:
            st = self.assets[a]
            if st.qty and self.latest[a]:
                total += value_pbtc(st.qty, self.latest[a])
        return total

    def alt_value(self):
        """Current value of all alt positions, in pBTC."""
        total = 0
        for a in ASSETS:
            st = self.assets[a]
            if st.qty and self.latest[a]:
                total += value_pbtc(st.qty, self.latest[a])
        return total

    def pending_buy_spend(self):
        """BTC already spoken for by buys waiting to fill."""
        return sum(st.pending[1] for st in self.assets.values()
                   if st.pending is not None and st.pending[0] == "buy")

    def note_step(self, t):
        """Count steps; a new t means a new 15-minute step began."""
        if self.last_t is None or t != self.last_t:
            self.step += 1
            self.last_t = t

    def apply_fill(self, asset, line):
        """Settle this asset's pending order, if its next candle has arrived.

        An order decided on the previous line fills at this candle's open
        when this line is exactly one step later; when the line is later
        (the asset had no candle at the next step) the order was rejected
        and nothing changes. Returns True when a fill happened.
        """
        st = self.assets[asset]
        if st.pending is None:
            return False
        side, amount, t_decided = st.pending
        st.pending = None
        if line["t"] != t_decided + STEP_MS:
            return False  # rejected: no candle at the next step
        open_p = line["open"]
        if side == "buy":
            qty = amount * FEE_NUM // FEE_DEN * SCALE // open_p if open_p else 0
            if qty <= 0:
                return False  # rejected at the fill: quantity floored to 0
            self.balance -= amount
            st.qty += qty
            st.entry = open_p
        else:
            proceeds = value_pbtc(amount, open_p) * FEE_NUM // FEE_DEN
            self.balance += proceeds
            st.qty -= amount
            if st.qty <= 0:
                st.qty = 0
                st.entry = 0
        self.trades_filled += 1
        return True


def bps_change(new, old):
    """(new - old) / old in basis points, integer math (old > 0)."""
    return (new - old) * 10000 // old


class Signals:
    """Trend and momentum readings for one asset's candle, all integer bps."""

    __slots__ = ("mom", "trend", "candle_up", "ready")

    def __init__(self, closes, open_p, close_p):
        self.ready = len(closes) >= max(SLOW_N, MOM_N + 1)
        self.candle_up = close_p > open_p
        if not self.ready:
            self.mom = 0
            self.trend = 0
            return
        # 32-candle momentum: close vs the close 32 candles ago.
        old = closes[-MOM_N - 1]
        if old <= 0 or close_p <= 0:
            self.mom = 0
            self.trend = 0
            return
        self.mom = bps_change(close_p, old)
        # Trend: fast average (last 8 closes) vs slow average (last 32).
        fast = sum(closes[-FAST_N:])
        slow = sum(closes[-SLOW_N:])
        if slow <= 0:
            self.trend = 0
            return
        # (fast/8 - slow/32) / (slow/32) in bps == (4*fast - slow)*10000/(4*slow)
        self.trend = (4 * fast - slow) * 10000 // (4 * slow)


def decide(ledger, asset, line):
    """The decision for one candle line. Returns a {"action": ...} dict."""
    st = ledger.assets[asset]
    open_p, close_p = line["open"], line["close"]
    ledger.latest[asset] = close_p
    ledger.apply_fill(asset, line)
    st.closes.append(close_p)

    sig = Signals(st.closes, open_p, close_p)
    if not sig.ready or st.pending is not None:
        return HOLD

    total = ledger.total_holdings()
    # Peak tracking and the drawdown guard: the score is final BTC times
    # (1 - worst drawdown), so a 1% slide from the peak costs as much as a
    # 1% gain earns. When it trips, liquidate everything and sit out the
    # cooldown; the guard re-arms only after the portfolio has recovered.
    if total > ledger.peak:
        ledger.peak = total
    guard_tripped = (
        ledger.peak > 0
        and total * 10000 <= ledger.peak * (10000 - GUARD_DD_BPS)
        and ledger.alt_value() > 0
    )
    if guard_tripped:
        ledger.guard_until_step = ledger.step + GUARD_COOLDOWN_STEPS
        ledger.guard_fired_step = ledger.step
    in_cooldown = ledger.step < ledger.guard_until_step

    if st.qty > 0:
        # --- Holding: exit only on a real break, never on candle noise. ---
        # A wide stop-loss catches a single asset collapsing while the
        # others hold up; the portfolio guard below catches a broad
        # reversal. There is no trend exit: at 15-minute scale the trend
        # signal flips on noise, and selling each flip pays the 0.3% fee
        # and buys back higher. The position rides the trend until one of
        # the two hard exits fires.
        under_entry = (
            st.entry > 0 and close_p * 10000 <= st.entry * (10000 - STOP_LOSS_BPS)
        )
        if guard_tripped or under_entry:
            return {"action": "sell", "pct": 100}
        return HOLD

    # --- Flat: look for a reason to buy. ---
    if in_cooldown:
        return HOLD
    # After the guard fires, do not buy back into a market still sitting
    # below the peak: wait for a recovery to within REENTRY_BPS of it, or
    # for REENTRY_STEPS steps to pass (a new trend from lower levels).
    if (
        ledger.guard_fired_step >= 0
        and ledger.step < ledger.guard_fired_step + REENTRY_STEPS
        and total * 10000 < ledger.peak * (10000 - REENTRY_BPS)
    ):
        return HOLD
    if ledger.alt_value() * 100 >= total * MAX_ALT_PCT:
        return HOLD
    mom_min, size = BUY_MOM_MIN, BUY_PCT
    if ledger.trades_filled == 0 and ledger.step >= EARLY_STEP:
        # The entry needs at least one filled trade to rank at all; if the
        # strict thresholds have fired nothing by mid-window, take the best
        # mild uptrend at a smaller size rather than finish with no trade.
        mom_min, size = EARLY_MOM_MIN, EARLY_SIZE
    if ledger.trades_filled == 0 and ledger.step >= LAST_STEP:
        # Last resort: any positive 32-candle momentum at minimum size, so
        # a flat or falling window still leaves the entry with a trade.
        mom_min, size = LAST_MOM_MIN, LAST_SIZE
    if (
        ledger.guard_fired_step >= 0
        and ledger.step < ledger.guard_fired_step + REENTRY_STEPS
    ):
        # Buying back in right after the guard sold the dip needs a much
        # stronger trend than a first entry: no catching a falling knife.
        mom_min = max(mom_min, REENTRY_MOM_MIN)
    if sig.mom >= mom_min and sig.trend >= BUY_TREND_MIN and sig.candle_up:
        # A buy is rejected when its spend tops the BTC balance less the
        # spend of buys still waiting to fill, so size inside what is free.
        free = ledger.balance - ledger.pending_buy_spend()
        affordable = free * 100 // total if total > 0 else 0
        pct = min(size, affordable)
        if pct >= 20:
            return {"action": "buy", "pct": pct}
    return HOLD


def parse_line(raw):
    """Parse one harness line into (asset, t, open, close), or None."""
    try:
        c = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(c, dict):
        return None
    asset, t = c.get("asset"), c.get("t")
    open_s, close_s = c.get("open"), c.get("close")
    if asset not in ASSETS or type(t) is not int:
        return None
    if not (
        isinstance(open_s, str) and open_s.isascii() and open_s.isdigit()
        and isinstance(close_s, str) and close_s.isascii() and close_s.isdigit()
    ):
        return None
    if len(open_s) > 20 or len(close_s) > 20:
        return None
    return asset, t, int(open_s), int(close_s)


def main():
    """Answer every line on stdin with one decision line on stdout, then exit."""
    ledger = Ledger()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        parsed = parse_line(line)
        if parsed is None:
            out.write('{"action":"hold"}\n')
            out.flush()
            continue
        asset, t, open_p, close_p = parsed
        ledger.note_step(t)
        decision = decide(ledger, asset,
                          {"t": t, "open": open_p, "close": close_p})
        if decision["action"] in ("buy", "sell"):
            st = ledger.assets[asset]
            if decision["action"] == "buy":
                total = ledger.total_holdings()
                st.pending = ("buy", total * decision["pct"] // 100, t)
            else:
                total = ledger.total_holdings()
                qty = total * decision["pct"] // 100 * SCALE // close_p if close_p else 0
                if qty >= st.qty:
                    qty = st.qty
                st.pending = ("sell", qty, t) if qty > 0 else None
                if st.pending is None:
                    decision = HOLD
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


main()
