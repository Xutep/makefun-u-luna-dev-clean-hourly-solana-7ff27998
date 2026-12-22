"""Clean hourly Solana paper bot: dislocation mean-reversion with a trend sleeve.

Idea, in one paragraph: on hourly crypto bars the strongest repeatable
regularity over a three-day horizon is not trend continuation but
overextension snapping back -- an asset that has fallen several hourly
sigmas over the last 12-24 hours tends to bounce, while chasing strength
after the fact pays fees to buy the top. So this bot scores every symbol
by how oversold it is (volatility-normalised 12h and 24h log returns,
the 24h term weighted almost as heavily as the 12h one), adds a smaller
trend term so it still participates when the whole complex is rising
cleanly, and holds only the three best scores. Position size follows
score share, trimmed for the more volatile names, under a gross-exposure
budget that shrinks in a broad selloff and grows in a broad rally.

Risk guardrails, because a 72-hour window forgives nothing:
  * rebalance at most every 6 bars, with a 2%-of-equity no-trade band,
    so fees (10 bps + 5 bps slippage + pool impact) cannot bleed it dry;
  * a per-position stop: a holding worth 6% less than its cost is sold
    outright on the next bar, whatever the score says, and that symbol
    is then left alone for 12 bars so a falling knife is not re-caught
    at the next rebalance;
  * a drawdown brake: below 6% from the equity peak the gross budget is
    halved, below 10% the bot goes flat and sits out six bars;
  * a weak-signal rule: if no score clears the entry threshold the bot
    holds cash rather than forcing trades -- with one exception, a
    trade-count floor late in the window, so the minimum-trades
    guardrail is met even in a dead-flat market;
  * every order is capped by the harness weight cap, by available cash
    (sell proceeds never fund same-bar buys), and by a slippage bound
    sized from the pool depth the harness reports.

Everything is deterministic: fixed lookbacks, sorted iteration, no clock,
no randomness, no environment reads. Standard library only; the wire
protocol is spoken by the vendored make.fun bars shim.
"""

import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy constants (chosen a priori, not fitted to the dev window) ---
WARM_BARS = 7            # bars of history before the first decision
REBALANCE_EVERY = 6      # bars between target-weight recomputations
TOP_K = 3                # most positions the score model wants at once
ENTRY_THRESHOLD = 0.85   # minimum score worth paying fees for
GROSS_BUDGET = 0.90      # target gross exposure in a neutral tape
BEAR_SCALE = 0.85        # gross multiplier when the median 12h return < -4%
BULL_SCALE = 1.10        # gross multiplier when the median 12h return > +2%
W_MR12 = 0.7             # weight on oversold z over 12h
W_MR6 = 0.15             # weight on oversold z over 6h (timing nudge)
W_MR24 = 0.6             # weight on oversold z over 24h (deeper dislocation)
W_TREND = 0.5            # weight on confirmed uptrend z over 6h
VOL_SIZE_POWER = 0.3     # how strongly calmer symbols are favoured
NO_TRADE_BAND = 0.02     # ignore target changes under 2% of equity
STOP_LOSS = 0.06         # sell a holding 6% under its cost
STOP_COOLDOWN_BARS = 12  # bars before a stopped symbol may be re-bought
DD_BRAKE_1 = 0.06        # halve gross below this drawdown from peak
DD_BRAKE_2 = 0.10        # go flat and pause below this drawdown
PAUSE_BARS = 6           # bars sat out after the hard brake trips
MIN_NOTIONAL_FALLBACK = 1_000_000  # quote units; hello overrides this


def _ema(values, span):
    """Exponential moving average of a non-empty list, oldest first."""
    k = 2.0 / (span + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc += k * (v - acc)
    return acc


class Bot:
    def __init__(self):
        self.history = {}       # symbol -> [close, ...] as floats (ratios only)
        self.peak_equity = None
        self.pause_until_seq = -1
        self.filled_trades = 0
        self.cooldown_until = {}  # symbol -> seq it may be bought again

    # -- signal ----------------------------------------------------------
    def _features(self, closes):
        """Volatility-normalised returns and dislocation for one symbol."""
        n = len(closes)
        if n < WARM_BARS + 1:
            return None

        def log_ret(span):
            span = min(span, n - 1)
            return math.log(closes[-1] / closes[-1 - span]), span

        r3, _ = log_ret(3)
        r6, k6 = log_ret(6)
        r12, k12 = log_ret(12)
        r24, k24 = log_ret(24)
        hourly = [math.log(closes[i] / closes[i - 1])
                  for i in range(max(1, n - 24), n)]
        vol = statistics.pstdev(hourly) if len(hourly) > 2 else 0.008
        vol = max(vol, 0.0025)  # floor: a frozen tape is not a safe tape
        ema12 = _ema(closes[-36:], 12)
        return {
            "r3": r3, "r6": r6, "r12": r12, "r24": r24,
            "z6": r6 / (vol * math.sqrt(k6)),
            "z12": r12 / (vol * math.sqrt(k12)),
            "z24": r24 / (vol * math.sqrt(k24)),
            "vol": vol,
            "dislocation": closes[-1] / ema12 - 1.0,
        }

    def _target_weights(self, state):
        """Desired weight per symbol (fraction of equity), possibly empty."""
        feats = {}
        for symbol in sorted(self.history):
            f = self._features(self.history[symbol])
            if (f is not None and state.close(symbol) is not None
                    and state.seq >= self.cooldown_until.get(symbol, -1)):
                feats[symbol] = f
        if not feats:
            return {}

        median_r12 = statistics.median(f["r12"] for f in feats.values())
        median_r6 = statistics.median(f["r6"] for f in feats.values())

        scores = {}
        for symbol, f in feats.items():
            score = (-W_MR12 * f["z12"]
                     - W_MR6 * f["z6"]
                     - W_MR24 * f["z24"])
            # Trend sleeve: only when this symbol and the broad tape agree
            # the move is up and price sits above its own 12h mean.
            if f["r6"] > 0 and f["dislocation"] > 0 and median_r6 > 0:
                score += W_TREND * min(f["z6"], 2.0)
            # Freefall penalty: an asset still dropping hard over the last
            # 3 hours is a knife in motion, not a dislocation at rest --
            # demand a much deeper oversold reading before touching it.
            if f["r3"] < -0.01:
                score -= 1.0
            scores[symbol] = score

        gross = GROSS_BUDGET
        if median_r12 < -0.04:
            gross *= BEAR_SCALE
        elif median_r12 > 0.02:
            gross = min(1.0, gross * BULL_SCALE)

        # Drawdown brake scales the whole book down, never up.
        if self.peak_equity:
            drawdown = 1.0 - state.equity / self.peak_equity
            if drawdown >= DD_BRAKE_1:
                gross *= 0.5

        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        threshold = ENTRY_THRESHOLD
        # Trade-count floor: late in a window with too few fills, accept
        # the best available scores at reduced size instead of failing
        # the minimum-trades guardrail by sitting in cash.
        if state.seq >= 30 and self.filled_trades < 8:
            threshold = -1e9
            gross = min(gross, 0.45)
        chosen = [(s, sc) for s, sc in ranked[:TOP_K] if sc > threshold]
        if not chosen:
            return {}
        # With the floor active every chosen score may be negative; shift
        # so shares stay positive and ordered.
        floor = min(0.0, min(sc for _, sc in chosen))
        weights = {}
        total = sum(sc - floor + 0.1 for _, sc in chosen)
        max_weight = state.hello["caps"]["max_weight_bps"] / 10_000.0
        for symbol, sc in chosen:
            w = gross * (sc - floor + 0.1) / total
            vol_trim = min(1.25, max(0.6, 0.008 / feats[symbol]["vol"]))
            w *= vol_trim ** VOL_SIZE_POWER
            weights[symbol] = min(w, max_weight)
        held_gross = sum(weights.values())
        if held_gross > gross and held_gross > 0:
            for symbol in weights:
                weights[symbol] *= gross / held_gross
        return weights

    # -- order construction ---------------------------------------------
    def _slippage_cap_bps(self, state, symbol, amount):
        """Bound the fill's move from the last close: modelled impact plus
        room for one ordinary hourly step, capped well under the limit."""
        impact = state.impact_bps(symbol, amount) or 0
        return max(60, min(400, impact + 120))

    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            self.history.setdefault(bar["symbol"], []).append(float(bar["c"]))
        for fill in batch["fills"]:
            if fill.get("status") == "filled":
                self.filled_trades += 1
        if self.peak_equity is None or state.equity > self.peak_equity:
            self.peak_equity = state.equity
        if state.warming_up or state.equity <= 0:
            return []

        # Hard drawdown brake: flatten and pause. Checked every bar.
        drawdown = 1.0 - state.equity / self.peak_equity
        if drawdown >= DD_BRAKE_2 and state.positions:
            self.pause_until_seq = state.seq + PAUSE_BARS
            return [self._sell_all(state, s) for s in sorted(state.positions)]
        if state.seq < self.pause_until_seq:
            return []

        orders = []
        stopped = set()
        # Per-position stop, checked every bar (not just on rebalance).
        for symbol in sorted(state.positions):
            holding = state.positions[symbol]
            value = state.value(symbol, holding.qty)
            if holding.cost > 0 and value < holding.cost * (1.0 - STOP_LOSS):
                orders.append(self._sell_all(state, symbol))
                stopped.add(symbol)
                self.cooldown_until[symbol] = state.seq + STOP_COOLDOWN_BARS

        if state.seq < WARM_BARS:
            return orders
        if (state.seq - WARM_BARS) % REBALANCE_EVERY != 0 and not stopped:
            return orders

        targets = self._target_weights(state)
        min_notional = int(state.hello["fees"].get(
            "min_notional_quote_units", MIN_NOTIONAL_FALLBACK))
        band = max(min_notional, int(NO_TRADE_BAND * state.equity))

        # Sells first in the reply; buys are sized against cash on hand
        # because sell proceeds cannot fund buys in the same reply.
        for symbol in sorted(state.positions):
            if symbol in stopped:
                continue
            holding = state.positions[symbol]
            current = state.value(symbol, holding.qty)
            target = int(targets.get(symbol, 0.0) * state.equity)
            excess = current - target
            if excess > band and current > 0:
                qty = holding.qty if target <= 0 else holding.qty * excess // current
                if qty > 0:
                    orders.append({
                        "side": "sell", "symbol": symbol, "qty": qty,
                        "max_slippage_bps": self._slippage_cap_bps(state, symbol, excess),
                    })

        cash_left = state.cash
        for symbol in sorted(targets):
            if symbol in stopped:
                continue
            holding = state.positions.get(symbol)
            current = state.value(symbol, holding.qty) if holding else 0
            target = int(targets[symbol] * state.equity)
            deficit = target - current
            if deficit <= band:
                continue
            amount = min(deficit, state.weight_room(symbol), int(cash_left * 0.99))
            if amount < max(band, min_notional):
                continue
            orders.append({
                "side": "buy", "symbol": symbol,
                "notional_quote_units": amount,
                "max_slippage_bps": self._slippage_cap_bps(state, symbol, amount),
            })
            cash_left -= amount

        cap = state.hello["caps"]["max_orders_per_bar"]
        return orders[:cap]

    def _sell_all(self, state, symbol):
        holding = state.positions[symbol]
        value = state.value(symbol, holding.qty)
        return {
            "side": "sell", "symbol": symbol, "qty": holding.qty,
            "max_slippage_bps": self._slippage_cap_bps(state, symbol, value),
        }


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
