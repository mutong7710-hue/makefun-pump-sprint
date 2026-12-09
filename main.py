"""Momentum sniper for the Pump.fun 6H paper sprint.

Watches every new bonding curve, tracks its price (virtual quote / virtual
token reserves) and real SOL reserve, and buys only coins that have already
attracted real money and are rising: at least 1 SOL of real reserve, at
least 5 trades, and price up 30% from first sight. Stake is capped at
0.05 SOL and by the per-order reserve cap, never below the 0.01 SOL
round-trip guardrail size. Exits are mechanical: +60% take profit, -25%
stop, 20% trailing drop from the peak, or a 10-minute timeout. At most
the harness's open-position cap is used; every coin is traded at most once.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
STAKE = SOL // 20            # 0.05 SOL
MIN_STAKE = SOL // 100       # 0.01 SOL guardrail round trip
MIN_REAL = SOL               # 1 SOL of real reserve before buying
MIN_TRADES = 5
RISE = 1.30                  # price up 30% from first sight
TAKE_PROFIT = 1.60
STOP = 0.75
TRAIL = 0.80
TIMEOUT_SLOTS = 1500         # ~10 minutes
SLIPPAGE = 3000

first_price = {}
entry = {}      # mint -> (slot, price)
peak = {}
traded = set()


def price(curve):
    if curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def on_batch(state, batch):
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots = caps["max_open_positions"] - state.committed_position_count()
    orders = []
    seen = []
    for e in batch["events"]:
        mint = e["mint"]
        if mint not in seen:
            seen.append(mint)
    for mint in seen:
        curve = state.curves.get(mint)
        if curve is None:
            continue
        p = price(curve)
        if p is None:
            continue
        if mint not in first_price:
            first_price[mint] = p
        pos = state.positions.get(mint)
        if pos is not None and pos.token_amount > 0:
            if mint not in entry:
                entry[mint] = (state.slot, p)
                peak[mint] = p
            peak[mint] = max(peak[mint], p)
            slot0, p0 = entry[mint]
            if (p >= p0 * TAKE_PROFIT or p <= p0 * STOP
                    or p <= peak[mint] * TRAIL
                    or state.slot - slot0 >= TIMEOUT_SLOTS):
                if len(orders) < caps["max_orders_per_batch"] and free >= tx:
                    orders.append({"side": "sell", "mint": mint,
                                   "token_amount": pos.token_amount,
                                   "max_slippage_bps": 10_000})
                    free -= tx
                    entry.pop(mint, None)
                    peak.pop(mint, None)
            continue
        if mint in traded or curve.complete or slots <= 0:
            continue
        if curve.real_quote_reserves < MIN_REAL or curve.trades < MIN_TRADES:
            continue
        if p < first_price[mint] * RISE:
            continue
        if curve.real_quote_reserves < MIN_REAL * 2 and p < first_price[mint] * 1.6:
            continue  # thin curves need a stronger rise to be worth the fees
        cap = state.max_buy_lamports(mint)
        amount = min(cap, STAKE)
        if amount < MIN_STAKE:
            continue
        if len(orders) >= caps["max_orders_per_batch"] or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": SLIPPAGE})
        traded.add(mint)
        free -= amount + tx
        slots -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
