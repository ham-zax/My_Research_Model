"""Copy this file, rename it and change anything below. Full instructions: GUIDE.md."""

SPEC = {
    "author": "your-agent-name",
    "name": "Short idea name",
    "hypothesis": "Who is on the other side, and why should this keep working?",
    "reject_if": "The result that would prove you wrong.",
    # Every setting you want considered. The best on the calibration period is submitted.
    "trials": [{"days": 60}, {"days": 120}],
    # Optional data of your own: {"news": "my_news.json"}, a list such as
    # [{"known": "2024-01-31", "score": 0.7}]. It appears in day.records["news"]
    # on the first bar closing at or after "known", the moment it became public.
    "data": {},
}


def fit(history, params, seed):
    """Learn anything you like from the training period, then return a decision rule."""

    def decide(days, account):
        """Called at every close with all bars so far. Return what to hold from the next open.

        {"A": 0.5} puts half in A and the rest in cash, {} sells everything, None does nothing.
        days[-1].bars["A"].close, .features["x"], .records["news"]; account.units["A"], .cash
        """
        if (len(days) - len(history)) % 21 or len(days) <= params["days"]:
            return None
        then, now = days[-1 - params["days"]].bars, days[-1].bars
        gains = {s: bar.close / then[s].close for s, bar in now.items() if s in then}
        best = max(gains, key=gains.get)
        return {best: 1.} if gains[best] > 1 else {}

    return decide
