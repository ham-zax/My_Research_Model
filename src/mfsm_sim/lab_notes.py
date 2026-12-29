"""Write-ups for the shared lab. The lab supplies the numbers, the agent supplies the lesson.

Kept apart from agent_lab.py so wording changes never alter the measuring engine's fingerprint."""
from datetime import date
import fcntl
import json
import os
from pathlib import Path
import re

LOG = Path(__file__).parents[2]/"RESEARCH_LOG.md"
READING = ("none", "DEEP-DIVED", "ABSTRACT")


def ideas(history):
    """One row per distinct idea, in order, with its latest outcome. Reruns share a row."""
    table, attempt = {}, {}
    for r in map(json.loads, history.read_bytes().splitlines() if history.exists() else []):
        if r["event"] == "dropped":
            table[json.dumps(r)] = dict(outcome="DROPPED before the final period", ids=[], **{
                k: r[k] for k in ("name", "author", "hypothesis", "why", "after", "end")})
            continue
        if r["event"] == "declared":
            attempt[r["id"]] = r["attempt"]
            row = table.setdefault(r["attempt"], dict(outcome="not run", ids=[], attempt=r["attempt"], **{
                k: r[k] for k in ("name", "author", "hypothesis", "reject_if", "trials", "symbols",
                                  "after", "end")}))
            row["ids"] = [i for i in row["ids"] if i != r["id"]]+[r["id"]]
            continue
        row = table[attempt[r["id"]]]
        row["scored"] = r["id"]
        if r["event"] == "failed":
            row.update(outcome="CRASHED", error=r["error"])
        elif r["event"] == "finished":
            row.update(outcome="FINISHED", gain=r["gain_normal"], gain_double_cost=r["gain_double_cost"])
        else:
            row.update(outcome=r["verdict"], **{
                k: r[k] for k in ("failed", "chance_of_luck", "attempts_on_this_market")})
    return list(table.values())


def stamp(key, outcome):
    return f"Lab id `{key}` ({outcome})"


def written(row, text):
    """The log itself is the only record of a write-up, so reverting an entry reopens the debt."""
    return any(stamp(key, row["outcome"]) in text for key in row["ids"])


def owed(history, log):
    text = log.read_text() if log.exists() else ""
    return [r for r in ideas(history) if "scored" in r and not written(r, text)]


def refuse_debtors(history, log, author, attempt):
    """An idea that failed may be resubmitted, a new idea may not jump the queue."""
    debts = [r for r in owed(history, log) if r["author"] == author and r["attempt"] != attempt]
    if debts:
        raise ValueError("write up your earlier result first with `log`: "
                         + ", ".join(f"{r['name']} ({r['scored']})" for r in debts))


def board(history, log):
    text = log.read_text() if log.exists() else ""
    table = []
    for r in ideas(history):
        row = {k: v for k, v in r.items() if k not in ("ids", "attempt", "scored", "reject_if", "trials")}
        if r["ids"]:
            row["id"] = r.get("scored", r["ids"][-1])
        if "scored" in r:
            row["written_up"] = written(r, text)
        table.append(row)
    return table


def line(text):
    """One paragraph, so free text cannot start a heading and disturb the numbering."""
    return " ".join(str(text).split())


def pct(x):
    return f"{100*x:+.1f}%"


def results(row, report):
    if row["outcome"] == "CRASHED":
        return f"CRASHED: `{line(row['error']).replace('`', '')}`. It still counts as an attempt."
    text = (f"{row['outcome']}. Yearly gain over a market and cash mix of equal risk {pct(row['gain'])}, "
            f"at double costs {pct(row['gain_double_cost'])}. ")
    if report:
        e = report["evaluation"]
        base, near = e["normal"], report["nearby"]
        text += (f"One bar late {pct(e['one_bar_late']['excess_growth'])}, five bars late "
                 f"{pct(e['five_bars_late']['excess_growth'])}, without its best five bars "
                 f"{pct(base['without_best_5_bars'])}. The strategy itself grew "
                 f"{pct(base['strategy']['metrics']['cagr'])} a year. Worst loss at equal risk "
                 f"{pct(base['scored_drawdown'])} against {pct(base['benchmark_drawdown'])}. Halves "
                 f"{' and '.join(map(pct, base['halves']))}. By year "
                 f"{', '.join(f'{y} {pct(v)}' for y, v in base['years'].items())}. "
                 f"{near['won']} of {near['tested']} other settings also won. ")
    else:
        text += "The full report was not on this machine when this was written. "
    return text+(f"Chance of luck {pct(row['chance_of_luck'])[1:]} after {row['attempts_on_this_market']} "
                 f"recorded attempts. Failed checks: {', '.join(row['failed']) or 'none'}.")


def write_up(history, log, key, report, why, papers, following, commit, today=None):
    """Append one numbered entry. The file lock stops two agents taking the same number."""
    row = next((r for r in ideas(history) if key in r["ids"]), None)
    if row is None:
        raise ValueError("not a recorded real-data submission. Demo runs need no write-up")
    if "scored" not in row or row["outcome"] == "FINISHED":
        raise ValueError("no verdict yet, submit the idea first")
    if key != row["scored"]:
        raise ValueError(f"this idea was rerun, write up {row['scored']}")
    why, papers, following = map(line, (why, papers, following))
    if not (why and following):
        raise ValueError("say why it ended this way and what comes next")
    if not (papers.lower().startswith("none") or any(tag in papers for tag in READING[1:])):
        raise ValueError("papers: say none, or mark each DEEP-DIVED or ABSTRACT")
    with log.open("a+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        text = f.read()
        if written(row, text):
            raise ValueError("already written up")
        number = 1+max(map(int, re.findall(r"^## Entry #(\d+)", text, re.M)), default=-1)
        title = f"Entry #{number:03d} — {line(row['name'])}: {row['outcome']}"
        entry = f"""## {title} ({today or date.today()})

- **Git / goal** — Base `{commit}`. By {line(row['author'])}. {line(row['hypothesis'])} Rejected if: {line(row['reject_if'])}
- **Papers** — {papers}
- **Tested** — {', '.join(row['symbols'])}. Final period after {row['after']} to {row['end']}. {row['trials']} settings declared.
- **Result, filled in by the lab** — {results(row, report)}
- **Why** — {why}
- **Next / revert** — {following} Revert this commit alone.
- {stamp(key, row['outcome'])}
"""
        f.write(("" if not text or text.endswith("\n\n") else "\n" if text.endswith("\n") else "\n\n")+entry)
        f.flush()
        os.fsync(f.fileno())
    return title
