"""4-Hour BTC Continuous Core + Perpetual Negative-Funding Flush Tilt.

Direction: Forced selling in crypto — who is forced to sell, and can a patient
cash buyer profit afterwards?

Mechanism (rebuilt after Entry #031 rejected daily 0/1 cash buying):
  1. Intraday liquidation window (4h bars + 8h funding prints): When leveraged
     BTC perpetual longs are liquidated during selloffs and panicked hedgers
     drive perpetual futures sharply below spot (8h funding rate < -1.5 to
     -2.5 bps), reverse cash-and-carry arbitrageurs mechanically sell spot BTC
     against the discounted perpetual. On 4h bars, a patient spot buyer can
     step in during the forced-selling dislocation and capture the 48h-96h
     post-liquidation snapback that a 24h daily close delay misses.
  2. Eliminating the 0/1 bull-market volatility trap: Entry #031 showed that an
     intermittent 0/1 cash buyer invested 20% of the time still carries ~41% of
     BTC volatility, creating an insurmountable hurdle against a continuous
     equal-risk mix in bull markets. Holding a steady 50% BTC / 50% cash core
     (rebalanced every 30 days like the passive benchmark) and tilting to 100%
     BTC only for 48h-96h after an acute negative 8h funding print removes the
     sparsity penalty while keeping low turnover and zero altcoin solvency risk.
"""

SPEC = {
    "author": "agent-crypto",
    "name": "BTC 4h core + negative-funding flush tilt",
    "hypothesis": (
        "Holding a steady 50% spot BTC / 50% cash core (rebalanced every 30 days) "
        "and deploying the cash reserve to 100% BTC for 48h-96h whenever an 8-hour "
        "BTC perpetual funding print drops sharply negative (<= -1.5 to -2.5 bps) "
        "captures intraday forced-liquidation and reverse cash-and-carry spot "
        "discounts without paying the intermittent-buyer bull-market volatility "
        "penalty that caused Entry #031 to fail."
    ),
    "reject_if": (
        "Fails to beat the equal-risk BTC/cash mix at normal (35 bps/side) or "
        "double costs (70 bps/side), fails one 4h bar late (8h total lag), has "
        "worst drawdown more than 10% deeper than the mix, depends on its five "
        "best bars, wins fewer than 60% of nearby (threshold, hold) settings, or "
        "fails the multiple-testing luck check (p > 0.10 across all recorded BTC "
        "attempts)."
    ),
    "trials": [
        {"threshold_bps": -1.5, "hold_bars": 12},
        {"threshold_bps": -1.5, "hold_bars": 18},
        {"threshold_bps": -1.5, "hold_bars": 24},
        {"threshold_bps": -2.0, "hold_bars": 12},
        {"threshold_bps": -2.0, "hold_bars": 18},
        {"threshold_bps": -2.0, "hold_bars": 24},
        {"threshold_bps": -2.5, "hold_bars": 12},
        {"threshold_bps": -2.5, "hold_bars": 18},
        {"threshold_bps": -2.5, "hold_bars": 24},
    ],
    "data": {},
}

BASE_WEIGHT = 0.50
CORE_REBALANCE_BARS = 180  # 30 days * 6 bars/day, matching passive mix cadence


def fit(history, params, seed):
    threshold = float(params["threshold_bps"]) * 1e-4
    hold_bars = int(params["hold_bars"])
    state = {"in_flush": None, "bars_seen": 0}

    def is_flush_print(day):
        if not day.features.get("funding_new_BTC"):
            return False
        rate = day.features.get("funding_BTC")
        return rate is not None and rate < threshold

    def decide(days, account):
        n = len(days)
        if n == 0 or "BTC" not in days[-1].bars:
            return None
        lo = max(0, n - hold_bars)
        in_flush = any(is_flush_print(days[i]) for i in range(lo, n))
        bar_idx = state["bars_seen"]
        state["bars_seen"] = bar_idx + 1

        if state["in_flush"] is None:
            state["in_flush"] = in_flush
            return {"BTC": 1.0 if in_flush else BASE_WEIGHT}

        if in_flush != state["in_flush"]:
            state["in_flush"] = in_flush
            return {"BTC": 1.0 if in_flush else BASE_WEIGHT}

        if not in_flush and bar_idx % CORE_REBALANCE_BARS == 0:
            return {"BTC": BASE_WEIGHT}

        return None

    return decide
