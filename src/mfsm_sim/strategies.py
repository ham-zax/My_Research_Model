"""Public-tape strategies for MFSM-SIM-EDGE. None of them can see hidden state."""

from math import isfinite, sqrt
from statistics import fmean

from .harness import Strategy, TradeSpec
from .world import PublicRow


def tape_features(tape: tuple[PublicRow, ...], spec: TradeSpec, baseline: int = 40) -> dict:
    """Causal summaries at the final supplied decision row (no future rows).

    As for the original features, require positive marks and more rows than
    ``trigger_window``. Window returns include the move into its first row.
    ``last_bounce`` is the positive part of the last return; acceleration is
    mean volume in the final two rows divided by mean volume in the remaining
    window (zero for missing rest or zero denominator). ``sell_fraction``
    counts rows with negative signed volume, including zero-flow rows in its
    denominator.

    Pre-window features use up to 30 return observations ending strictly before
    the window; each return is paired with signed volume at its ending row.
    Volatility is sqrt(mean squared simple return), without annualization.
    Impact is an OLS slope with intercept. Missing return history or constant
    signed flow yields zero; any nonfinite new summary also falls back to zero.
    The legacy baseline argument affects only the original volume summaries.
    """
    w = spec.trigger_window
    recent = tape[-w:]
    before = tape[-(w + baseline):-w] or tape[:1]
    base_volume = fmean(row.volume for row in before) or 1e-12
    drop = tape[-1].mark / tape[-1 - w].mark - 1
    sell_flow = -sum(row.signed_volume for row in recent)
    features = {
        "drop": drop,
        "volume_ratio": sum(row.volume for row in recent) / (w * base_volume),
        "sell_flow": sell_flow,
        "sell_flow_ratio": sell_flow / (w * base_volume),
        # Units of net selling per 1% of decline: near zero for trade-less repricing.
        "flow_per_drop": sell_flow / max(1e-9, -100 * drop),
        "last_return": tape[-1].mark / tape[-2].mark - 1,
    }
    window_start = len(tape) - w
    window_returns = [
        tape[index].mark / tape[index - 1].mark - 1
        for index in range(window_start, len(tape))
    ]
    rest_volume = fmean(row.volume for row in recent[:-2]) if len(recent) > 2 else 0.0
    pre_indices = range(max(1, window_start - 30), window_start)
    pre_returns = [tape[index].mark / tape[index - 1].mark - 1 for index in pre_indices]
    pre_flow = [tape[index].signed_volume for index in pre_indices]
    impact_slope = 0.0
    if pre_returns:
        mean_return, mean_flow = fmean(pre_returns), fmean(pre_flow)
        flow_variance = sum((flow - mean_flow) ** 2 for flow in pre_flow)
        if flow_variance:
            impact_slope = sum(
                (flow - mean_flow) * (ret - mean_return)
                for flow, ret in zip(pre_flow, pre_returns)
            ) / flow_variance
    additions = {
        "worst_return": min(window_returns),
        "down_ticks": sum(ret < 0 for ret in window_returns),
        "last_bounce": max(0.0, features["last_return"]),
        "volume_acceleration": fmean(row.volume for row in recent[-2:]) / rest_volume
        if rest_volume else 0.0,
        "sell_fraction": sum(row.signed_volume < 0 for row in recent) / w,
        "pre_volatility": sqrt(fmean(ret * ret for ret in pre_returns))
        if pre_returns else 0.0,
        "pre_impact_slope": impact_slope,
    }
    features.update({key: value if isfinite(value) else 0.0 for key, value in additions.items()})
    return features


class Flat(Strategy):
    name = "S0_flat"

    def decide(self, tape, spec):
        return 0


class BuyDip(Strategy):
    name = "S1_buy_dip"

    def decide(self, tape, spec):
        return 1


class SellDip(Strategy):
    name = "S2_sell_dip"

    def decide(self, tape, spec):
        return -1


class FlowRule(Strategy):
    """Buy when the decline came with heavy net selling, sell when it came without.

    Heavy net selling suggests forced or exogenous flow (reverting); a decline
    with little net selling suggests repricing on information (persistent).
    Thresholds are tuned on development seeds only.
    """

    name = "S3_flow_rule"

    def __init__(self, buy_above: float = 3.0, sell_below: float | None = 0.5):
        self.buy_above = buy_above
        self.sell_below = sell_below

    def decide(self, tape, spec):
        features = tape_features(tape, spec)
        if features["flow_per_drop"] >= self.buy_above:
            return 1
        if self.sell_below is not None and features["flow_per_drop"] <= self.sell_below:
            return -1
        return 0


class FlexibleLearner(Strategy):
    """Predict both cash P&Ls from the same public features as the flow rule."""

    name = "S5_flexible"

    def __init__(self, fitted):
        self.fitted = fitted

    def decide(self, tape, spec):
        from .learning import select_action

        buy, sell = self.fitted.predict_pnls(tape_features(tape, spec))
        return select_action(buy, sell, self.fitted.margin)
