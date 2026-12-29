"""Make a deterministic synthetic fixture. Never use it as market evidence."""
from datetime import date, timedelta
from math import exp, sin
from pathlib import Path

from mfsm_sim.agent_lab import encode, publish


def fixture():
    rows = []
    last = {"A": 100., "B": 80.}
    for i in range(366):
        bars = {}
        for j, s in enumerate(last):
            o = last[s]*exp(.01*sin(i*2.3+j))
            c = o*exp(.015*sin(i/11+3*j)+.025*sin(i*1.7+j))
            bars[s] = [o, max(o, c)*1.01, min(o, c)*.99, c, 500 if i % 17 == 0 else 50000]
            last[s] = c
        rows.append(dict(date=str(date(2024, 1, 1)+timedelta(i)), bars=bars,
                         features={"pressure": sin(i/5)}))
    return rows


if __name__ == "__main__":
    publish(Path("data/agent_lab/demo.json"), encode(fixture()))
