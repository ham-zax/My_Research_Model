"""Example agent using cross-asset observations."""
SPEC = {
    "author": "demo-rotation", "name": "Relative strength",
    "hypothesis": "The stronger asset continues to lead.",
    "reject_if": "Growth trails the common benchmark at double costs.",
    "trials": [{"days": 8}, {"days": 21}],
}


def fit(history, params, seed):
    n = params["days"]

    def decide(days, account):
        if (len(days)-len(history)) % 7:
            return None
        changes = {s: bar.close/days[-1-n].bars[s].close for s, bar in days[-1].bars.items()}
        leader = max(changes, key=changes.get)
        return {leader: .5} if changes[leader] > 1 else {}

    return decide
