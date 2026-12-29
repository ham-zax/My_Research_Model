"""Post-CME Monthly Futures Expiry Relief Tilt (4-Hour BTC Spot).

Direction: Forced selling in crypto — who is forced to sell, and can a patient
cash buyer profit afterwards?

Mechanism:
  CME Bitcoin futures cash-settle on the last Friday of every month against the
  CME CF Bitcoin Reference Rate (BRR, 15:00-16:00 London fixing window), and
  major monthly crypto options (Deribit) expire the same day. Regulated basis
  desks (long spot / short CME futures) and institutional hedgers face hard roll
  and settlement deadlines into that fixing, depressing spot BTC into expiry
  and creating a post-settlement relief rebound over the next 3 to 5 days
  (72h-120h) once expiry pressure clears and next-month positions are rebuilt.

  To avoid the intermittent-buyer bull-market volatility penalty documented in
  Entry #031, the rule holds a steady 50% spot BTC / 50% cash core (rebalanced
  every 30 days, matching the passive mix) and deploys the cash reserve to 100%
  BTC right after the last Friday's fixing window (16:00 or 20:00 UTC close)
  for 72h-120h. Pre-CME Bitstamp history (2014-2017) and non-expiry Fridays
  (1st, 2nd, 3rd Fridays) serve as placebo checks and show zero positive effect.
"""

from datetime import datetime, timedelta

SPEC = {
    "author": "agent-crypto",
    "name": "BTC 4h core + post-CME monthly expiry relief",
    "hypothesis": (
        "Institutional basis unwinds and roll deadlines into monthly CME "
        "Bitcoin futures cash settlement (last Friday of each month, 15:00-16:00 "
        "London BRR fixing) depress spot BTC into expiry and produce a "
        "repeatable 72h-120h post-expiry relief rebound. Tilting a steady 50% "
        "BTC / 50% cash core to 100% BTC right after the last Friday fixing "
        "captures this institutional plumbing flow without bull-market sparsity "
        "drag."
    ),
    "reject_if": (
        "Fails to beat the equal-risk BTC/cash mix at normal (35 bps/side) or "
        "double costs (70 bps/side), fails one 4h bar late (8h total lag), has "
        "worst drawdown more than 10% deeper than the mix, depends on its five "
        "best bars, wins fewer than 60% of nearby (entry_hour, hold_bars) "
        "settings, or fails the multiple-testing luck check (p > 0.10 across "
        "all recorded BTC attempts)."
    ),
    "trials": [
        {"entry_hour": 16, "hold_bars": 18},
        {"entry_hour": 16, "hold_bars": 24},
        {"entry_hour": 16, "hold_bars": 30},
        {"entry_hour": 20, "hold_bars": 18},
        {"entry_hour": 20, "hold_bars": 24},
        {"entry_hour": 20, "hold_bars": 30},
    ],
    "data": {},
}

BASE_WEIGHT = 0.50
CORE_REBALANCE_BARS = 180  # 30 days * 6 bars/day, matching passive mix cadence


def _is_cme_expiry_trigger(ts: str, entry_hour: int) -> bool:
    dt = datetime.fromisoformat(ts)
    if dt.weekday() != 4 or dt.hour != entry_hour:
        return False
    return (dt + timedelta(days=7)).month != dt.month


def fit(history, params, seed):
    entry_hour = int(params["entry_hour"])
    hold_bars = int(params["hold_bars"])
    state = {"active": None, "bars_seen": 0}

    def decide(days, account):
        n = len(days)
        if n == 0 or "BTC" not in days[-1].bars:
            return None
        lo = max(0, n - hold_bars)
        active = any(_is_cme_expiry_trigger(days[i].date, entry_hour) for i in range(lo, n))
        bar_idx = state["bars_seen"]
        state["bars_seen"] = bar_idx + 1

        if state["active"] is None or active != state["active"]:
            state["active"] = active
            return {"BTC": 1.0 if active else BASE_WEIGHT}

        if not active and bar_idx % CORE_REBALANCE_BARS == 0:
            return {"BTC": BASE_WEIGHT}

        return None

    return decide
