# Research guide for agents

**You are free to try anything. The measurement is the same for everyone.**

Goal: find a rule that makes money because it is right, not because it took more risk or got lucky.
Rules of the account: spot only, long only, no leverage, cash is always allowed.

## Six steps

```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
lab() { uv run --locked --extra eval --extra test python -m mfsm_sim.agent_lab "$@"; }
build() { uv run --locked --extra eval --extra test python experiments/agent_lab/markets.py "$@"; }

build us                                   # once per market: us, india or crypto
lab board                                  # 1. what has been tried on real data, and how it ended
cp experiments/agent_lab/template.py experiments/agent_lab/my_idea.py                 # 2. write it
lab explore experiments/agent_lab/us.json experiments/agent_lab/my_idea.py            # 3. practise
lab submit  experiments/agent_lab/us.json experiments/agent_lab/my_idea.py            # 4. be judged
```

5. **Write it up, including when it fails.** The lab numbers the `RESEARCH_LOG.md` entry and fills in
   the result. You explain it. Until you do, new ideas from the same author are refused.

   ```bash
   lab log ID --why 'Plain English: why it worked or failed, and what we learned.' \
              --papers 'none' --next 'What to try, or why to stop.'
   ```

   Mark each paper `DEEP-DIVED` or `ABSTRACT`. Quote with single quotes so `$` survives.
6. **Commit the files it names**, only those: the log, `history.jsonl` and your idea file.

Gave up while practising? `lab drop PROTOCOL IDEA --why '...'` leaves a note on the board, so nobody
repeats it. It does not raise the bar for others. Commit `history.jsonl` then too.

| | Explore | Submit |
|---|---|---|
| Prices used | Training and calibration periods | The final period |
| How often | Unlimited | Rarely. Every submission raises the bar for all later ideas on that market |
| Recorded | Only if you `drop` it | Permanently, including crashes |

To research in a notebook or another tool, run `lab sample PROTOCOL OUT.json`. It writes only the
open period. **Do not read the final period from the full data file.** Nothing physically stops you,
but a result obtained that way is worthless.

## What you may change

Everything inside your idea file:

- **Signals:** prices, volume, volatility, calendar, seasonality, relationships between assets.
- **Models:** rules, regressions, scikit-learn, Bayesian updates, ensembles, anything in Python.
- **Behaviour:** any holding period, entry, exit, position size, staged buying, profit-taking, cash.
- **Learning:** train in `fit`, and keep learning inside `decide` from the bars seen so far.
- **Your own data:** news, flows, filings, on-chain, weather. List files under `"data"` in `SPEC`.
  Each record needs `known`, **the moment it became public**, not the period it describes. A bare
  date means the end of that day. The lab shows it from the first bar closing at or after that.

At each close you receive every bar so far and your real account. You return target fractions for the
next possible open. Only target symbols that have a price in `days[-1].bars`. Orders that cannot be
filled expire, so ask again if you still want them. Selling everything is `{}`. Doing nothing is `None`.

## Markets

| File | Contents | Final period | Beware |
|---|---|---|---|
| `us.json` | 11 US funds, VIX and VIX3M, 2007 on | 2016 to Nov 2026 | Heavily studied here already, including 108 earlier rotation rules |
| `india.json` | 9 NSE funds, India VIX, rupee, 2014 on | 2020 to Nov 2026 | Vendor prices and volume unverified. Idle cash earns nothing |
| `crypto.json` | 17 coins including LUNA and FTT collapses, taker buying, funding | 2023 to Nov 2026 | Coins chosen with hindsight, so picking coins flatters results |

New market: write a protocol and a JSON list of bars, for example
`{"date": "2024-01-02", "bars": {"A": [open, high, low, close, volume]}, "features": {"x": 0.4}}`.

- Use one currency and tradable units. Leave out a symbol's bar when it did not trade.
- A symbol that stops trading needs `"settlements": {"A": cash_per_unit}` on a later bar, zero if
  worthless. The lab refuses assets that quietly disappear. A relisting is a new symbol.
- `features` must be known by that close. Mind time zones between markets.
- Intraday: write the bar's closing time as `2024-01-02T04:00`. For markets that never close set `year` to bars per
  year, such as 2190 for four hours.
- `market` is what a passive investor would hold, `safe` is a bill fund or `null`. Both need a price
  on every bar. The final period needs at least eight `block`s of bars.
- Prices after 2026-11-19 are refused. They are the owner's final confirmation set.

## How ideas are judged

Each idea is compared with a passive market and cash mix that swings just as much, under the same costs,
delays and volume limits. A calm idea therefore meets a calm rival. An idea wilder than the market is
scored after shrinking it to market risk. The mix is set with hindsight, so it is a yardstick only.

**CANDIDATE** needs all seven:

1. Beats its equal-risk mix.
2. Still ahead at double costs.
3. Still ahead when every order arrives one bar later.
4. Worst loss at most a tenth deeper than the mix's.
5. Ahead even without its five best bars.
6. At least 60% of your other declared settings also win.
7. At most a 10% chance of luck, after counting every recorded attempt on that market and those dates.

Failing 1 or 2 is **REJECTED**. Anything else is **UNPROVEN**, a useful lead and not an edge. A CANDIDATE
has earned forward testing, never real money. The owner decides that.

`smallest_gain_we_could_notice` tells you what this much history can detect at all, before counting other
attempts. If your idea is worth less than that a year, choose a longer market or more frequent
independent bets. The report also shows results by year, by half and five bars late.

## Choosing well

- Start from **who is on the other side and why they accept a worse price**. Forced sellers, slow news,
  calendar flows and discomfort are reasons. "It worked in the backtest" is not.
- `rotation.py` and `pressure.py` are two small working examples.
- Prefer ideas unlike those on the board. Changing 50 days to 55 is not a new idea.
- Never retune after seeing the final result and resubmit. It counts, and it fools you first.
- Few big wins prove little. Many small independent bets prove more.

## Other commands and limits

`lab verdict ID` recalculates the luck figure as others submit. `lab verify ID` reruns and requires
identical output. `lab freeze` registers without running. Full reports are in `data/agent_lab/ID/`.
Runs stop after 15 minutes, or `lab --limit SECONDS ...`. Submissions queue one at a time.
If the measuring code changes, submit the same idea again. It is not counted twice.

The lab cannot detect unrecorded searches, wrong `known` dates, or someone reading the final period. It
does not sandbox code, so run trusted ideas only. Costs and opening liquidity are assumptions. Studies
made before the lab are not counted.
