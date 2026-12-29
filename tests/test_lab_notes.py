from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from mfsm_sim import lab_notes
from mfsm_sim.agent_lab import attempts_like, drop, freeze, log_result, manifest_at, attempt_record, run, submit
from test_lab_truth import FOLLOW, make_market

CRASH = "        return {'A': 2.}"
NOTE = dict(why="Costs ate it.\n\n## Entry #999 — fake", papers="none", following="Stop.")


@pytest.fixture
def lab(tmp_path):
    file, _ = make_market(tmp_path, kind="historical")
    log = tmp_path/"LOG.md"
    log.write_text("# Log\n\n## Entry #041 — Old (2026-01-01)\n\n- x\n")
    paths = dict(history=tmp_path/"history.jsonl", log=log)
    return tmp_path/"store", file, paths


def idea(file, name, body=FOLLOW, author="ann"):
    path = file.with_name(name+".py")
    path.write_text(f"""SPEC = {{"author": "{author}", "name": "{name}", "hypothesis": "Slow news.",
        "reject_if": "No gain.", "trials": [{{}}]}}
def fit(history, params, seed):
    state = [None]
    def decide(days, account):
{body}
    return decide
""")
    return path


def board(paths):
    return {r["name"]: r for r in lab_notes.board(**paths)}


def test_result_is_written_from_the_record_and_debt_blocks_only_its_author(lab):
    root, file, paths = lab
    first = idea(file, "first")
    result = submit(root, file, first, **paths)
    assert board(paths)["first"]["written_up"] is False
    with pytest.raises(ValueError, match="write up your earlier result"):
        submit(root, file, idea(file, "second"), **paths)
    assert "second" not in board(paths)  # refused before it is recorded or sees anything
    assert submit(root, file, first, **paths)["id"] == result["id"]
    for missing in ({"papers": "Smith 2020"}, {"why": " "}, {"following": ""}):
        with pytest.raises(ValueError):
            log_result(root, result["id"], **{**NOTE, **missing}, **paths)
    out = log_result(root, result["id"], **NOTE, **paths)
    assert out["entry"] == f"Entry #042 — first: {result['verdict']}"
    assert str(first) in out["commit"] and "warning" not in out
    text = paths["log"].read_text()
    for number in (result["gain"]["normal"], result["gain"]["one_bar_late"], *result["gain_by_year"].values()):
        assert f"{100*number:+.1f}%" in text
    assert "\n## Entry #999" not in text and all(gate in text for gate in result["failed"])
    assert board(paths)["first"]["written_up"] is True
    with pytest.raises(ValueError, match="already"):
        log_result(root, result["id"], **NOTE, **paths)
    submit(root, file, idea(file, "second"), **paths)


def test_crash_needs_a_note_but_never_blocks_other_authors(lab):
    root, file, paths = lab
    with pytest.raises(ValueError):
        submit(root, file, idea(file, "bad", CRASH), **paths)
    submit(root, file, idea(file, "other", author="bob"), **paths)
    key = board(paths)["bad"]["id"]
    # Edited after submission and store partly lost: the note must still be possible and say so.
    idea(file, "bad", FOLLOW)
    assert "no file beside" in log_result(root, key, **NOTE, **paths)["warning"]
    assert "CRASHED" in paths["log"].read_text()
    submit(root, file, idea(file, "fixed"), **paths)
    key = board(paths)["fixed"]["id"]
    log_result(file.parent/"lost", key, **NOTE, **paths)
    assert "not on this machine" in paths["log"].read_text()


def test_reverted_entry_reopens_the_debt_and_unjudged_runs_owe(lab):
    root, file, paths = lab
    before = paths["log"].read_text()
    path = idea(file, "one")
    key = freeze(root, file, path, paths["history"])
    assert not lab_notes.owed(**paths)
    run(root, key, history=paths["history"])
    assert len(lab_notes.owed(**paths)) == 1  # it has seen the final period
    with pytest.raises(ValueError, match="submit"):
        log_result(root, key, **NOTE, **paths)
    submit(root, file, path, **paths)
    log_result(root, key, **NOTE, **paths)
    assert not lab_notes.owed(**paths)
    paths["log"].write_text(before)
    assert len(lab_notes.owed(**paths)) == 1


def test_agents_writing_together_get_different_numbers(lab):
    root, file, paths = lab
    keys = []
    for i in range(6):
        with pytest.raises(ValueError):
            submit(root, file, idea(file, f"i{i}", CRASH, f"agent{i}"), **paths)
        keys.append(board(paths)[f"i{i}"]["id"])
    with ThreadPoolExecutor(6) as pool:
        titles = list(pool.map(lambda k: log_result(root, k, **NOTE, **paths)["entry"], keys))
    assert sorted(t[7:10] for t in titles) == [f"{n:03d}" for n in range(42, 48)]
    assert paths["log"].read_text().count("Lab id") == 6


def test_dropped_idea_is_on_the_board_but_is_not_an_attempt(lab):
    root, file, paths = lab
    drop(file, idea(file, "dead"), "Too few trades.", paths["history"])
    row = board(paths)["dead"]
    assert row["outcome"].startswith("DROPPED") and row["why"] == "Too few trades."
    key = submit(root, file, idea(file, "live"), **paths)["id"]
    record = attempt_record(manifest_at(root, key), key)
    assert len(attempts_like(root, paths["history"], record)) == 1
    assert len(paths["history"].read_bytes().splitlines()) == len(
        {json.dumps(json.loads(x)) for x in paths["history"].read_bytes().splitlines()})
