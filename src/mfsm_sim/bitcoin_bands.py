"""Research log #024. Separate drift control from staged Bitcoin re-entry."""
import json
from pathlib import Path

import numpy as np

from .bitcoin_test import plan
from .bitcoin_transitions import read_archive, study


def staged(close, observed, start, quarter):
    """Each order uses only information available two opens earlier."""
    out = quarter.copy()
    streak = 0
    for i in range(1, len(quarter)):
        t = start+i-2
        previous = out[i-1]
        if not observed[t]:
            streak = 0
            out[i] = previous
            continue
        out[i] = min(previous, quarter[i])
        if quarter[i] > previous and observed[t-7] and close[t] > close[t-7]:
            streak += 1
            if streak == 3:
                out[i] = min(quarter[i], previous+1/12)
                streak = 0
        else:
            streak = 0
    return out


def band_paths(u, start):
    close = u.panel.close[:, 0]
    quarter = plan(close, start)/4
    gradual = staged(close, u.observed[:, 0], start, quarter)
    band = (.40, .30)
    return dict(quarter=(quarter, None, None), daily_quarter=(quarter, 1, None),
                fixed_quarter=(np.full_like(quarter, .25), 30, None),
                trim=(quarter, None, band), staged=(gradual, None, None),
                combined=(gradual, None, band))


if __name__ == "__main__":
    root = Path("data/bitcoin")
    result = study(read_archive(root), band_paths)
    prior = json.loads((root/"transitions.json").read_bytes())
    for section in result:
        for name in ("quarter", "daily_quarter"):
            if result[section][name] != prior[section][name]:
                raise ValueError(f"changed baseline: {section} {name}")
    print(json.dumps(result, indent=2, allow_nan=False))
