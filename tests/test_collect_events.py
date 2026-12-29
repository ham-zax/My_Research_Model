"""The event reader must quote what a paper says, or say nothing."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

spec = spec_from_file_location("collect_events", Path(__file__).parents[1]/"experiments/agent_lab/collect_events.py")
events = module_from_spec(spec)
spec.loader.exec_module(events)

LETTER = """OFFER TO BUYBACK UP TO 6,125,000 (SIXTY-ONE LAKHS) FULLY PAID-UP EQUITY SHARES AS ON THE RECORD DATE
I.E., WEDNESDAY, NOVEMBER 11, 2026 AT A PRICE OF ₹1,240.50/- (RUPEES) PER EQUITY SHARE. BUYBACK OPENS ON
TUESDAY, NOVEMBER 17, 2026 BUYBACK CLOSES ON 23 November 2026 RESERVED CATEGORY FOR SMALL SHAREHOLDERS
43 Equity Shares for every 957 Equity Shares held GENERAL CATEGORY FOR ALL OTHER ELIGIBLE SHAREHOLDERS
4 Equity Shares for every 89 Equity Shares held. NSE Symbol: JYOTHYLAB, BSE scrip code: 532926, INE668F01031""".replace("\n", " ")  # stored text never has line breaks


def test_letter_terms_and_silence_when_absent():
    t = events.terms(LETTER)
    assert (t["price"], t["shares"], t["record_date"], t["opens"], t["closes"]) == (
        1240.5, 6125000, "2026-11-11", "2026-11-17", "2026-11-23")
    assert t["small_ratio"] == pytest.approx(43/957) and t["general_ratio"] == pytest.approx(4/89)
    assert (t["isin"], t["nse"], t["bse"]) == ("INE668F01031", "JYOTHYLAB", "532926")
    assert not any(events.terms("The board met and approved the accounts.").values())


@pytest.mark.parametrize("row, accepted", [
    ("Small Shareholders 3,22,500 45,315 7,91,351 245.38 General", 322500/791351),
    ("Small Shareholders 1,30,215 235 16,520 12.69% General", 1.),
    ("Small Shareholders 21,60,000 19,967 54,63,037 2.53 21,60,000 General", 2160000/5463037)])
def test_outcome_needs_the_printed_rate_to_agree(row, accepted):
    assert events.outcome(row)["small_accepted_at_least"] == pytest.approx(accepted)
    assert events.outcome(row.replace("245.38", "9").replace("12.69", "9").replace("2.53", "9")) == {}


def test_papers_keep_their_own_dates_in_both_page_styles():
    row = dict(date="2021-10-14", name="A Limited - Letter of Offer")
    new = ("<span>Buybacks : </span><span>Tender Offers</span><tr><td>13-11-2026</td><td>"
           "<a href='hhttps://x/lof.pdf'>Letter of Offer</a></td></tr><tr><td>06-26-2026</td><td>"
           "<a href='https://x/pa.pdf'>Public Announcement</a></td></tr>")
    kind, papers = events.documents(new, row)
    assert kind == "Tender Offers"
    assert [(p["date"], p["url"]) for p in papers] == [("2026-11-13", "https://x/lof.pdf"), ("2026-06-26", "https://x/pa.pdf")]
    old = "<iframe src='../web/?file=/sebi_data/attachdocs/oct-2021/1.pdf'></iframe>"
    assert events.documents(old, row)[1] == [dict(date="2021-10-14", url="/sebi_data/attachdocs/oct-2021/1.pdf", title=row["name"])]


def test_paper_kinds():
    kinds = ["Post Buyback Public Announcement", "Corrigendum to Letter of Offer", "Draft Letter of Offer",
             "Letter of Offer", "Public Announcement"]
    assert [events.kind_of(k) for k in kinds] == ["result", "change", "draft", "letter", "announcement"]
