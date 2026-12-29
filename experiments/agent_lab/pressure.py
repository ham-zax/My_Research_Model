"""Example agent using an external feature and actual portfolio balances."""
from statistics import median

SPEC = {
    "author": "demo-pressure", "name": "Pressure reversal",
    "hypothesis": "Buying after selling pressure eases helps recovery.",
    "reject_if": "The strategy loses money after costs or trails the benchmark.",
    "trials": [{"size": .4}, {"size": .6}],
}


def fit(history, params, seed):
    cutoff = median(day.features["pressure"] for day in history)

    def decide(days, account):
        a, b = (day.features["pressure"] for day in days[-2:])
        if a < cutoff <= b and not account.units["A"]:
            return {"A": params["size"]}
        if a >= cutoff > b:
            return {}
        return None

    return decide
