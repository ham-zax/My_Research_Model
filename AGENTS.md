# AGENTS.md — Evolving Trading Research Lab Rules

This repository is an **actively evolving, live research workspace** dedicated to discovering a genuine, real-world trading edge. Legacy simulator lock-ins and backward-compatibility constraints are **lifted**: upgrade, refactor, or replace old simulation code whenever a stronger research hypothesis or real-market data pipeline demands it.

## 1. Core Trading Constraints (Locked Until Owner Changes Them)
- **Spot-only, long-only cash execution:** No derivatives trading, no short selling, no margin leverage on our trading account. Decisions are strictly **deploy spot cash in `[0.0, 1.0]`** or **stay in cash (`0.0`)**.
- **Liquidity & market-structure data are welcome:** We may use liquidity, order-flow, volume, cross-asset stress, and public market-structure signals to inform decisions—we just never trade derivatives or short.
- **Reality over synthetic flattery:** A simulator is only a fast hypothesis filter. Never mistake simulated profits for a live market edge; always push winning ideas toward real continuous historical data and out-of-sample verification with realistic fees, spread, and slippage.

## 2. Mandatory Research Log (`RESEARCH_LOG.md`)
Instead of sprawling, duplicated documentation files, maintain **one living chronological log** in `RESEARCH_LOG.md` at the repository root.

Every meaningful change, paper synthesis, or experiment MUST append a concise, structured entry to `RESEARCH_LOG.md` containing:
1. **Entry ID, Date, and Git Commit SHA** (update or record commit message so any experiment can be reverted cleanly with `git revert` or `git checkout`).
2. **Goal / Hypothesis:** Why we are making this change and what would disprove it.
3. **Papers & Literature Used:** Exact title, authors, year, arXiv/DOI/URL, **why we chose it**, and an honest **Deep-Dive Status**:
   - `DEEP-DIVED` (verified full equations, methodology, and out-of-sample caveats before building)
   - `ABSTRACT / PARTIAL` (built an initial proxy from abstract/summary — explicitly list gaps to verify or upgrade before trusting)
4. **What Changed:** High-level summary of modules/config/knobs added, changed, or removed.
5. **Measured Results (Honest):** Out-of-sample numbers, tail risk, negative results, and what failed—never cherry-pick or hide bad runs.
6. **Next Step / Revert Note:** Clear next move and confirmation that the commit is self-contained and revertible.

## 3. Git Commit Discipline (Revertible Milestones)
- **Commit cleanly after every coherent milestone** (new engine upgrade, paper implementation, or verified experiment log update) once tests pass.
- Keep commits atomic and descriptive (`feat(spot): ...`, `exp(spot): ...`, `refactor: ...`) so the owner can undo or branch off any idea in one command.
- Never commit large generated data dumps under `data/` (keep `data/` git-ignored); commit code, configs, tests, and the distilled findings in `RESEARCH_LOG.md`.

## 4. Communication Style With the Owner
- Explain ideas, research findings, and experiment outcomes in **clear, plain English**—like a sharp research partner or blog post.
- **Avoid raw code jargon and internal codenames** (no `S2`, `S4`, `MFSM-RE-1`, variable names, or file-line dumps unless asked). Translate everything into concrete market behavior: cash, dips, panic vs. real bad news, win rate, worst losses, and real-world next steps.

## 5. Technical Hygiene
- Use `uv run --locked --extra eval --extra test ...` for Python execution and tests; never bare `pip install`.
- Respect shared host RAM (~7 GB): run one heavy experiment/test job at a time with `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1`.
- Enforce strict causal boundaries (zero lookahead) and disjoint fit / calibration / evaluation splits in every experiment.

## Shared experiment lab

Test new spot trading ideas in the shared lab. Read [the guide](experiments/agent_lab/GUIDE.md) first.
The idea is yours: any signal, model, data or holding period. The measurement is shared: do not edit
`agent_lab.py` or a market protocol to help an idea. Run `board` to see what was tried, use `explore`
freely, `submit` rarely, then use `log` to write up the outcome and commit it with `history.jsonl` even when
the idea fails. Use `drop` to note a dead end found while practising.
Studies that do not fit the lab may use the spot ledger directly and must say why.
