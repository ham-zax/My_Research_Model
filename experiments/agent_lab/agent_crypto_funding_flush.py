"""BTC Perpetual Negative-Funding Flush Buyer.

Direction: Forced selling in crypto — who is forced to sell, and can a patient
cash buyer profit afterwards?

Mechanism:
  When leveraged Bitcoin perpetual-futures longs are liquidated during selloffs
  and panicked traders hedge aggressively via perpetuals, perpetual futures trade
  below spot and the funding rate turns negative (shorts pay longs). Reverse
  cash-and-carry arbitrageurs then mechanically sell spot BTC against the
  discounted perpetual, transmitting derivatives stress directly into spot supply.

  A patient cash buyer stays in cash by default and deploys into spot BTC only
  when cumulative BTC perpetual funding over a short rolling window turns
  strictly negative (< 0, the structural perp-discount boundary), holding for a
  2-to-3 week recovery window as forced selling exhausts and funding normalizes.
  Restricting execution to spot BTC avoids altcoin insolvency/delisting traps
  where negative funding reflects genuine distress rather than temporary
  liquidity dislocation.
"""

SPEC = {
    "author": "agent-crypto",
    "name": "BTC negative-funding flush buyer",
    "hypothesis": (
        "When multi-day cumulative BTC perpetual funding turns negative, leveraged "
        "longs have been forced out and reverse cash-and-carry arbitrageurs "
        "mechanically sell spot BTC against discounted perpetuals. A patient spot "
        "cash buyer who enters BTC on negative multi-day funding and holds for "
        "10-21 days captures the post-liquidation recovery without taking altcoin "
        "solvency risk."
    ),
    "reject_if": (
        "Fails to beat the equal-risk BTC/cash mix after normal or double costs "
        "(70 bps/side) or one bar late, has worst drawdown more than 10% deeper "
        "than the equal-risk mix, depends on its five best bars, fails on more "
        "than 40% of nearby (window, hold) settings, or fails the multiple-testing "
        "luck check (p > 0.10)."
    ),
    "trials": [
        {"window": 3, "hold": 10},
        {"window": 3, "hold": 14},
        {"window": 3, "hold": 21},
        {"window": 5, "hold": 10},
        {"window": 5, "hold": 14},
        {"window": 5, "hold": 21},
        {"window": 7, "hold": 10},
        {"window": 7, "hold": 14},
        {"window": 7, "hold": 21},
    ],
    "data": {},
}


def fit(history, params, seed):
    window = int(params["window"])
    hold = int(params["hold"])
    last_target = {"want": None}

    def neg_funding_at(days, end_idx):
        start_idx = end_idx - window + 1
        if start_idx < 0:
            return False
        total = 0.0
        for idx in range(start_idx, end_idx + 1):
            val = days[idx].features.get("funding_BTC")
            if val is None:
                return False
            total += val
        return total < 0.0

    def decide(days, account):
        n = len(days)
        if n < window or "BTC" not in days[-1].bars:
            return None
        # Stateless check: was there a negative window-day funding flush in the
        # last `hold` closes (including today)?
        lo = max(window - 1, n - hold)
        want = any(neg_funding_at(days, idx) for idx in range(lo, n))
        if last_target["want"] is None:
            currently_held = account.units.get("BTC", 0.0) > 0.0
            last_target["want"] = want
            if want != currently_held:
                return {"BTC": 1.0} if want else {}
            return None
        if want != last_target["want"]:
            last_target["want"] = want
            return {"BTC": 1.0} if want else {}
        return None

    return decide
