"""Pump.fun paper-sprint bot: organic-momentum entries, fast disciplined exits.

Strategy summary (designed and backtested on the kit's dev dataset):
  * Most pump.fun launches are bundled spikes that dump within slots; chasing a
    raw reserve threshold buys the top.  This bot only enters coins that look
    organic: real reserves >= 10 SOL, at least ~200 slots old, >= 15 distinct
    buyers, and no single wallet holding more than 30% of net bought volume.
    A secondary "revival" signal (a coin that pumped, dipped below 4 SOL of
    real reserves, then recovered with fresh buy pressure) fills quiet periods.
  * Stake is small (<= 0.12 SOL, never above the per-order cap) and each coin
    is traded at most once, so the book rotates through many coins -- which
    also satisfies the >= 20 round-trip guardrail with room to spare.
  * Exits are the edge: sell half of the position into strength at +45%,
    keep a runner under a trailing stop, cut losers at -5%, and abandon
    positions that stall.  Dev data shows winners that are not sold quickly
    usually round-trip back to a loss.
  * Near the end of the six-hour window (tracked from event timestamps) new
    entries stop and open positions are flattened, so round trips complete.
    If round trips are behind schedule late in the window, entry thresholds
    relax so the guardrail is still met.

Deterministic: no clock, no randomness, sorted iteration wherever order could
matter.  Standard library only.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL

# --- entry parameters -------------------------------------------------------
MIN_REAL_SOL = 10.0            # real reserves needed for a primary entry
MAX_REAL_SOL = 45.0           # beyond this the move is mostly over
MIN_AGE_SLOTS = 200            # skip same-slot bundled launches
MIN_BUYERS = 15               # distinct buyers: organic demand
MAX_TOP_SHARE = 0.30          # largest wallet's share of net bought SOL
STAKE_LAMPORTS = int(0.12 * LAMPORTS)
MIN_STAKE_LAMPORTS = int(0.02 * LAMPORTS)   # safely above the 0.01 round-trip bar
CANDIDATE_TTL_SLOTS = 150     # how long an eligible coin stays in the pool
BUY_SLIPPAGE_BPS = 800

# --- exit parameters --------------------------------------------------------
TAKE_PROFIT_RATIO = 1.45      # sell PARTIAL_FRACTION here
PARTIAL_FRACTION = 0.5
RUNNER_TRAIL = 0.82           # runner exits 18% below its peak value ratio
RUNNER_FLOOR = 1.02           # ... or if it falls back near breakeven
RUNNER_TAKE_PROFIT = 3.0
STOP_RATIO = 0.95             # cut losers at -5% of cost
STALL_SLOTS = 100             # abandon if not up after this long
STALL_RATIO = 1.05
MAX_HOLD_SLOTS = 4000
STALE_SLOTS = 600             # no trades for this long: exit at last reserves
SELL_SLIPPAGE_BPS = 10_000    # exits must fill

# --- window management ------------------------------------------------------
NO_BUY_AFTER_H = 5.3
FLATTEN_AFTER_H = 5.75
RELAX_AFTER_H = 4.0           # if round trips are behind, loosen entries
RELAX_HARD_AFTER_H = 5.0
ROUND_TRIP_TARGET = 20


class Coin:
    __slots__ = (
        "created_slot", "buyers", "net_by_wallet", "buy_vol", "sell_vol",
        "recent", "peak_real", "crossed", "dipped", "last_trade_slot",
        "eligible_since", "attempts", "last_attempt_slot",
    )

    def __init__(self, created_slot):
        self.created_slot = created_slot
        self.buyers = set()
        self.net_by_wallet = {}
        self.buy_vol = 0.0
        self.sell_vol = 0.0
        self.recent = deque()          # (slot, signed SOL) last 300 slots
        self.peak_real = 0.0
        self.crossed = False           # real reserves reached 8 SOL once
        self.dipped = False            # ... then fell back to <= 4 SOL
        self.last_trade_slot = created_slot
        self.eligible_since = None
        self.attempts = 0
        self.last_attempt_slot = -10**9

    def top_share(self):
        if not self.net_by_wallet or self.buy_vol <= 0:
            return 1.0
        return max(self.net_by_wallet.values()) / self.buy_vol

    def recent_vols(self, slot):
        while self.recent and self.recent[0][0] <= slot - 300:
            self.recent.popleft()
        buy = sum(v for _, v in self.recent if v > 0)
        sell = -sum(v for _, v in self.recent if v < 0)
        return buy, sell


class Position:
    __slots__ = ("entry_slot", "cost", "peak_ratio", "partial_done")

    def __init__(self, entry_slot, cost):
        self.entry_slot = entry_slot
        self.cost = cost               # lamports still at risk (buy + tx fees)
        self.peak_ratio = 1.0
        self.partial_done = False


coins = {}
positions = {}          # mint -> Position (mirrors state.positions)
bought_mints = set()    # filled buys >= 0.01 SOL
round_trip_mints = set()
first_timestamp = None
first_slot = None


def elapsed_hours(state, batch):
    """Hours since the window opened, from event timestamps when available."""
    global first_timestamp, first_slot
    ts = None
    for e in batch["events"]:
        raw = e.get("timestamp")
        if raw is not None:
            try:
                ts = int(raw)
                break
            except (TypeError, ValueError):
                pass
    if first_slot is None:
        first_slot = state.slot
    if ts is not None:
        if first_timestamp is None:
            first_timestamp = ts
        return max(0.0, (ts - first_timestamp) / 3600.0)
    # Fallback: dev data runs ~16.8k slots per hour.
    return max(0.0, (state.slot - first_slot) / 16800.0)


def observe(state, batch):
    """Fold this batch's fills and events into the strategy's own books."""
    for f in batch["fills"]:
        if f["status"] != "filled":
            continue
        mint = f["mint"]
        if f["side"] == "buy":
            quote = int(f["quote_lamports"])
            if quote >= LAMPORTS // 100:
                bought_mints.add(mint)
            if mint not in positions:
                positions[mint] = Position(state.slot, quote + int(f["tx_fee_lamports"]))
            else:
                positions[mint].cost += quote + int(f["tx_fee_lamports"])
        else:
            if mint in bought_mints:
                round_trip_mints.add(mint)
    # Drop bookkeeping for positions the account no longer holds.
    for mint in sorted(positions):
        if mint not in state.positions:
            del positions[mint]

    for e in batch["events"]:
        mint = e["mint"]
        coin = coins.get(mint)
        if e["event"] == "CreateEvent":
            if coin is None:
                coins[mint] = Coin(state.slot)
            continue
        if e["event"] != "TradeEvent":
            continue
        if coin is None:
            coin = coins[mint] = Coin(state.slot)
        sol = int(e["sol_amount"]) / LAMPORTS
        user = e["user"]
        coin.last_trade_slot = state.slot
        coin.recent.append((state.slot, sol if e["is_buy"] else -sol))
        if e["is_buy"]:
            coin.buyers.add(user)
            coin.buy_vol += sol
            coin.net_by_wallet[user] = coin.net_by_wallet.get(user, 0.0) + sol
        else:
            coin.sell_vol += sol
            coin.net_by_wallet[user] = coin.net_by_wallet.get(user, 0.0) - sol
        real = int(e["real_quote_reserves"]) / LAMPORTS
        coin.peak_real = max(coin.peak_real, real)
        if real >= MIN_REAL_SOL:
            coin.crossed = True
        elif coin.crossed and real <= 4.0:
            coin.dipped = True


def position_value_ratio(state, mint):
    """Estimated net sale proceeds / remaining cost for a held position."""
    pos = positions.get(mint)
    holding = state.positions.get(mint)
    curve = state.curves.get(mint)
    if pos is None or holding is None or curve is None or pos.cost <= 0:
        return None
    vq, vt = curve.virtual_quote_reserves, curve.virtual_token_reserves
    if vq <= 0 or vt <= 0:
        return None
    gross = vq - (vq * vt) // (vt + holding.token_amount)
    gross = min(gross, curve.real_quote_reserves)
    net = gross * 0.9875  # protocol + creator fees, approximately
    return net / pos.cost


def exit_orders(state, hours):
    orders = []
    pending_sells = {p.order["mint"] for p in state.pending.values() if p.order["side"] == "sell"}
    for mint in sorted(positions):
        if mint in pending_sells or mint not in state.positions:
            continue
        pos = positions[mint]
        coin = coins.get(mint)
        ratio = position_value_ratio(state, mint)
        if ratio is not None:
            pos.peak_ratio = max(pos.peak_ratio, ratio)
        held = state.slot - pos.entry_slot
        tokens = state.positions[mint].token_amount
        sell_all = False
        sell_partial = False
        if hours >= FLATTEN_AFTER_H or held >= MAX_HOLD_SLOTS:
            sell_all = True
        elif coin is not None and state.slot - coin.last_trade_slot >= STALE_SLOTS and held >= 50:
            sell_all = True
        elif ratio is not None:
            if not pos.partial_done:
                if ratio >= TAKE_PROFIT_RATIO:
                    sell_partial = True
                elif ratio <= STOP_RATIO:
                    sell_all = True
                elif held >= STALL_SLOTS and ratio < STALL_RATIO:
                    sell_all = True
            else:
                if ratio >= RUNNER_TAKE_PROFIT or ratio <= RUNNER_FLOOR:
                    sell_all = True
                elif pos.peak_ratio >= TAKE_PROFIT_RATIO and ratio <= pos.peak_ratio * RUNNER_TRAIL:
                    sell_all = True
                elif held >= MAX_HOLD_SLOTS // 2 and ratio < STALL_RATIO:
                    sell_all = True
        if sell_partial:
            amount = int(tokens * PARTIAL_FRACTION)
            if 0 < amount < tokens:
                orders.append({"side": "sell", "mint": mint, "token_amount": amount,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
                pos.partial_done = True
                pos.cost = int(pos.cost * (1.0 - PARTIAL_FRACTION))
                pos.peak_ratio = ratio
                continue
            sell_all = True
        if sell_all:
            orders.append({"side": "sell", "mint": mint, "token_amount": tokens,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
    return orders


def entry_signal(state, mint, coin, hours):
    """Return a score if the coin is enterable now, else None."""
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return None
    real = curve.real_quote_reserves / LAMPORTS
    age = state.slot - coin.created_slot
    behind = len(round_trip_mints) + len(positions) < ROUND_TRIP_TARGET
    min_real, min_buyers, max_top = MIN_REAL_SOL, MIN_BUYERS, MAX_TOP_SHARE
    if behind and hours >= RELAX_HARD_AFTER_H:
        min_real, min_buyers, max_top = 3.0, 8, 0.45
    elif behind and hours >= RELAX_AFTER_H:
        min_real, min_buyers, max_top = 5.0, 10, 0.40
    primary = (
        min_real <= real <= MAX_REAL_SOL
        and age >= MIN_AGE_SLOTS
        and len(coin.buyers) >= min_buyers
        and coin.top_share() <= max_top
    )
    revival = False
    # A revival must still look organic: a single wallet dominating net bought
    # volume is a bundled relaunch, not fresh demand, however strong the tape.
    if (not primary and coin.dipped and real >= 6.0 and len(coin.buyers) >= 20
            and coin.top_share() <= 0.40):
        buy_vol, sell_vol = coin.recent_vols(state.slot)
        revival = buy_vol >= 2.0 and buy_vol > 2.0 * sell_vol
    if not (primary or revival):
        return None
    # Prefer broad, unconcentrated demand with fresh buy pressure.
    buy_vol, sell_vol = coin.recent_vols(state.slot)
    score = (
        min(len(coin.buyers), 60)
        + 20.0 * (1.0 - coin.top_share())
        + min(buy_vol, 10.0)
        - min(sell_vol, 10.0)
        + (5.0 if revival else 0.0)
    )
    return score


def entry_orders(state, batch, hours, already_ordered):
    if hours >= NO_BUY_AFTER_H:
        return []
    caps = state.hello["caps"]
    free_slots = caps["max_open_positions"] - state.committed_position_count()
    room = caps["max_orders_per_batch"] - already_ordered
    if free_slots <= 0 or room <= 0:
        return []
    # Refresh eligibility for coins touched by this batch; keep a small pool
    # of recently eligible coins so a freed slot can be refilled at once.
    touched = []
    seen = set()
    for e in batch["events"]:
        if e["mint"] not in seen:
            seen.add(e["mint"])
            touched.append(e["mint"])
    for mint in touched:
        coin = coins.get(mint)
        if coin is None or mint in bought_mints or mint in positions:
            continue
        if entry_signal(state, mint, coin, hours) is not None and coin.eligible_since is None:
            coin.eligible_since = state.slot
    candidates = []
    for mint in sorted(coins):
        coin = coins[mint]
        if coin.eligible_since is None:
            continue
        if state.slot - coin.eligible_since > CANDIDATE_TTL_SLOTS:
            coin.eligible_since = None
            continue
        if mint in bought_mints or mint in positions:
            coin.eligible_since = None
            continue
        if coin.attempts >= 3 or state.slot - coin.last_attempt_slot < 10:
            continue
        score = entry_signal(state, mint, coin, hours)
        if score is None:
            continue
        candidates.append((-score, mint))
    candidates.sort()
    orders = []
    free_cash = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    for _, mint in candidates:
        if len(orders) >= min(free_slots, room):
            break
        cap = state.max_buy_lamports(mint)
        amount = min(cap, STAKE_LAMPORTS)
        if amount < MIN_STAKE_LAMPORTS or free_cash < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        coin = coins[mint]
        coin.attempts += 1
        coin.last_attempt_slot = state.slot
        coin.eligible_since = None
        free_cash -= amount + tx
    return orders


def prune(state):
    """Bound memory: forget old coins we neither hold nor might enter."""
    if len(coins) <= 600:
        return
    for mint in sorted(coins):
        coin = coins[mint]
        if mint in positions or coin.eligible_since is not None:
            continue
        if state.slot - coin.last_trade_slot > 20000:
            del coins[mint]


def on_batch(state, batch):
    hours = elapsed_hours(state, batch)
    observe(state, batch)
    orders = exit_orders(state, hours)
    orders.extend(entry_orders(state, batch, hours, len(orders)))
    prune(state)
    return orders[: state.hello["caps"]["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
