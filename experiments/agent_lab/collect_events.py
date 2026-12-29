"""Collect dated corporate events from public sources into data/events (never committed).

Downloads are cached and resumable, spaced out, and sent under a generic client name.
Usage: collect_events.py india-download | india-text | india-build | sp500-build | us-index | us-offers [SHARE SHARES SECONDS]
Reading PDFs needs: uv run --no-project --with pypdf --with fonttools --with cryptography
US commands need: uv run --no-project --with duckdb --with pyarrow --with fsspec --with aiohttp --with requests"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import gzip
import hashlib
import html
import http.client
import http.cookiejar
import json
import multiprocessing
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).parents[2]/"data/events"
AGENT = "research-client/1.0"
SEBI = "https://www.sebi.gov.in"
LISTING = SEBI+"/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=22&smid=17"
SPACING = .4  # seconds between requests, across all workers

gate, last = threading.Lock(), [0.]


def get(url, opener=None, data=None, headers=None):
    for attempt in range(4):
        with gate:
            wait = last[0]+SPACING-time.monotonic()
            if wait > 0:
                time.sleep(wait)
            last[0] = time.monotonic()
        try:
            request = urllib.request.Request(url, data, {"User-Agent": AGENT, **(headers or {})})
            with (opener.open if opener else urllib.request.urlopen)(request, timeout=90) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404, 530):  # refused or absent, do not hammer
                raise
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(5*2**attempt)
    raise OSError(f"gave up on {url}")


def cached(path, fetch):
    if not path.exists():
        body = fetch()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix+".part")
        temp.write_bytes(body)
        temp.rename(path)
    return path.read_bytes()


def plain(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def india_list():
    """Every row of the regulator's buyback listing, newest first."""
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    first = get(LISTING, opener).decode("utf-8", "replace")
    total = int(re.search(r"1 to \d+ of (\d+) records", first)[1])
    pages = [first]
    for n in range(1, -(-total//25)):
        form = dict(nextValue=n, next="n", search="", fromDate="", toDate="", fromYear="", toYear="",
                    deptId="", sid=3, ssid=22, smid=17, ssidhidden=22, intmid=-1, sText="Filings",
                    ssText="Buybacks", smText="", doDirect=n)
        pages.append(get(SEBI+"/sebiweb/ajax/home/getnewslistinfo.jsp", opener,
                         urllib.parse.urlencode(form).encode(),
                         {"Referer": LISTING, "X-Requested-With": "XMLHttpRequest"}).decode("utf-8", "replace"))
    rows = {}
    for page in pages:
        for day, url, name in re.findall(
                r"<td>(\w{3} \d\d, \d{4})</td>\s*<td><a href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", page, re.S):
            rows[url] = dict(date=str(datetime.strptime(day, "%b %d, %Y").date()), url=url, name=plain(name))
    print(f"{len(rows)} of {total} listed filings")
    return list(rows.values())


def paper_date(year, month, day, fallback):
    """The site sometimes swaps day and month. An impossible date falls back to the filing's own."""
    for m, d in ((month, day), (day, month)):
        try:
            return str(datetime(int(year), int(m), int(d)).date())
        except ValueError:
            pass
    return fallback


def documents(page, row):
    """The dated papers attached to one filing, and whether it is a tender offer.
    Until about 2021 every paper was a separate filing with the PDF embedded."""
    page = re.sub(r"<!--.*?-->", "", page, flags=re.S)
    kind = re.search(r"Buybacks\s*:\s*</span>\s*<span>(.*?)</span>", page, re.S)
    links = re.findall(r"<td[^>]*>(?:<[^>]+>|\s)*(\d\d)-(\d\d)-(\d{4})(?:(?!</tr>).)*?"
                       r"href=[\"']([^\"']+\.pdf)[\"'][^>]*>(.*?)</a>", page, re.S | re.I)
    papers = [dict(date=paper_date(y, m, d, row["date"]), url=html.unescape(url), title=plain(title))
              for d, m, y, url, title in links]
    for paper in papers:
        paper["url"] = re.sub(r"^h+ttps", "https", paper["url"])  # the site has a few typos
    if not papers:
        embedded = re.search(r"<iframe[^>]*src=[\"'][^\"']*?(/sebi_data/[^\"']+)[\"']", page)
        papers = [dict(date=row["date"], url=html.unescape(embedded[1]), title=row["name"])] if embedded else []
    return plain(kind[1]) if kind else "", papers


def pdf_path(url):
    return ROOT/"india/pdf"/(hashlib.sha256(url.encode()).hexdigest()[:20]+".pdf")


def india_download():
    rows = json.loads(cached(ROOT/"india/list.json",
                             lambda: json.dumps(india_list(), indent=1).encode()))

    def fetch(row):
        try:
            page = cached(ROOT/"india/pages"/row["url"].rsplit("/", 1)[-1], lambda: get(row["url"]))
            kind, papers = documents(page.decode("utf-8", "replace"), row)
            for paper in papers if "open market" not in kind.lower() else []:
                if (ROOT/"india/text"/(pdf_path(paper["url"]).stem+".txt")).exists():
                    continue  # already read, perhaps on another machine
                url = urllib.parse.quote(urllib.parse.urljoin(SEBI, paper["url"]), safe=":/%?=&")
                try:
                    cached(pdf_path(paper["url"]), lambda: get(url))
                except Exception as e:
                    print("missing", url, repr(e)[:80], flush=True)
        except Exception as e:
            print("missing", row["url"], repr(e)[:80], flush=True)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(fetch, rows))


def text_of(path):
    """Text of one PDF, stored beside it. Empty when the paper is a scan or uses a scrambled font."""
    target = path.parents[1]/"text"/(path.stem+".txt")
    if not target.exists():
        import logging
        import pypdf
        logging.disable(logging.CRITICAL)
        try:
            text = " ".join(page.extract_text() or "" for page in pypdf.PdfReader(path).pages)
        except Exception as e:
            text = ""
            print("unreadable", path.name, repr(e)[:80], flush=True)
        text = re.sub(r"\s+", " ", text)
        if len(re.findall(r"(?i)\b(?:the|of|shares?|company)\b", text)) < 20:
            text = ""
        cached(target, lambda: text.encode("utf-8", "replace"))
    return target.read_text()


def india_text():
    from concurrent.futures import ProcessPoolExecutor
    files = sorted((ROOT/"india/pdf").glob("*.pdf"))
    (ROOT/"india/text").mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(4) as pool:
        texts = list(pool.map(text_of, files, chunksize=4))
    print(f"{sum(map(bool, texts))} of {len(texts)} papers readable")


LOCK = "2026-11-19"  # same as the lab: anything published later is the owner's final check
KINDS = (("result", r"post|completion"), ("change", r"corrig|addend|errat|amend|revis"), ("draft", r"draft"),
         ("notice", r"dispatch|opening|pre[- ]"), ("letter", r"letter of offer|\blof\b"),
         ("announcement", r"announcement|\bpa\b"))
MONTHS = {m: i+1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def kind_of(title):
    return next((k for k, pattern in KINDS if re.search(pattern, title, re.I)), "other")


def company_of(name):
    name = re.split(r"(?i)\s*[-–:]*\s*\(?(?:post|pre|draft|corrig|addend|further|letter of|public ann|buy ?-? ?back)", name)[0]
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"(?i)\b(limited|ltd|the)\b\.?", "", name).lower()).strip()


def day_in(text):
    """First full date in a stretch of text, as ISO, or None."""
    found = re.search(r"(?i)\b([a-z]{3})[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?,? ?(\d{4})", text)
    if found and found[1].lower() in MONTHS:
        month, day, year = found.groups()
    else:
        found = re.search(r"(?i)\b(\d{1,2})(?:st|nd|rd|th)?,? ([a-z]{3})[a-z]*,? ?(\d{4})", text)
        if not found or found[2].lower() not in MONTHS:
            return None
        day, month, year = found.groups()
    try:
        return str(datetime(int(year), MONTHS[month.lower()], int(day)).date())
    except ValueError:
        return None


def number(text):
    return float(text.replace(",", ""))


def after(pattern, text, width=70):
    """The first date that follows any mention of the pattern."""
    return next((d for m in re.finditer(pattern, text, re.I)
                 if (d := day_in(text[m.end():m.end()+width]))), None)


def terms(text):
    """What a letter of offer or announcement states. Missing beats guessed."""
    price = re.search(r"(?i)at (?:a|the) (?:buy ?-? ?back )?(?:offer )?price of[^\d]{0,25}([\d,]+(?:\.\d+)?)", text)
    ratios = {}
    for who, pattern in (("small", r"small shareholders?"), ("general", r"general category")):
        m = re.search(pattern+r"(?:(?!general category|for every).){0,110}?(\d[\d,.]*)\s*(?:\([a-z -]+\))?\s*(?:fully paid[- ]up )?"
                      r"(?:equity )?shares?(?:\(s\))? (?:out of|for)(?: every)? (\d[\d,]*)", text, re.I)
        if m and 0 < number(m[1]) <= number(m[2]):
            ratios[who] = number(m[1])/number(m[2])
    size = re.search(r"(?i)up ?to ([\d,]{5,})\s*(?:/-)?\s*\([a-z ,-]+\)\s*(?:fully|equity)", text)
    isins = re.findall(r"\bINE\w{4}01\w{3}\b", text)
    symbol = re.search(r"(?i:nse)[^.]{0,40}?(?i:symbol|code)\W{1,4}([A-Z][A-Z0-9&-]{2,})\b", text)
    code = re.search(r"(?i)(?:scrip|bse|security)[^.]{0,25}?code\W{0,12}(\d{6})\b", text)
    return dict(price=number(price[1]) if price else None, shares=int(number(size[1])) if size else None,
                record_date=after(r"record date", text), opens=after(r"opens on|opening date", text),
                closes=after(r"closes on|closing date", text), small_ratio=ratios.get("small"),
                general_ratio=ratios.get("general"), isin=max(isins, key=isins.count) if isins else None,
                nse=symbol[1] if symbol else None, bse=code[1] if code else None)


def outcome(text):
    """Small-holder demand from the closing notice, kept only if the printed response rate agrees."""
    for m in re.finditer(r"(?i)small shareholders?", text):
        row = re.split(r"(?i)general|other", text[m.end():m.end()+160])[0]
        n = [number(x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", row)]
        for reserved, offered, rate in ((n[0], n[i], n[i+1]) for i in range(1, len(n)-1) if n[0] > 0):
            if offered > 0 and any(abs(offered/reserved*k-rate) <= .011*max(1, rate/100) for k in (1, 100)):
                return dict(small_reserved=int(reserved), small_offered=int(offered),
                            small_accepted_at_least=min(1., reserved/offered))
    return {}


def india_build():
    rows = json.loads((ROOT/"india/list.json").read_text())
    papers, lost = [], 0
    for row in rows:
        page = ROOT/"india/pages"/row["url"].rsplit("/", 1)[-1]
        if not page.exists():
            lost += 1
            continue
        route, found = documents(page.read_text(errors="replace"), row)
        for paper in found:
            text = ROOT/"india/text"/(pdf_path(paper["url"]).stem+".txt")
            papers.append(dict(paper, company=company_of(row["name"]), name=row["name"], route=route,
                               kind=kind_of(paper["title"]), text=text.read_text() if text.exists() else ""))
    deals = []
    for paper in sorted({p["url"]: p for p in papers}.values(), key=lambda p: (p["company"], p["date"])):
        deal = deals[-1] if deals else None
        gap = (datetime.fromisoformat(paper["date"])-datetime.fromisoformat(deal[-1]["date"])).days if deal else 0
        whole = (datetime.fromisoformat(paper["date"])-datetime.fromisoformat(deal[0]["date"])).days if deal else 0
        fresh = paper["kind"] == "announcement" and whole > 60
        if not deal or deal[0]["company"] != paper["company"] or gap > 240 or fresh:
            deals.append([])
        deals[-1].append(paper)
    events = []
    for deal in deals:
        if not deal[0]["route"].lower().startswith("tender") or deal[0]["date"] > LOCK:
            continue
        deal = [p for p in deal if p["date"] <= LOCK]
        first = {k: next((p for p in deal if p["kind"] == k and p["text"]), None)
                 for k in ("announcement", "letter", "draft", "result")}
        early = terms(first["announcement"]["text"]) if first["announcement"] else {}
        late = terms(first["letter"]["text"]) if first["letter"] else {}
        final = outcome(first["result"]["text"]) if first["result"] else {}
        dated = {k: min((p["date"] for p in deal if p["kind"] == k), default=None)
                 for k in ("announcement", "draft", "letter", "result")}
        merged = {k: late.get(k) if late.get(k) is not None else early.get(k) for k in terms("")}
        problems = [f"no {k}" for k in ("price", "record_date", "opens", "closes", "small_ratio") if not merged[k]]
        if early.get("price") and late.get("price") and early["price"] != late["price"]:
            problems.append("price differs between announcement and letter")
        order = [merged[k] for k in ("record_date", "opens", "closes") if merged[k]]
        if order != sorted(order) or (order and abs((datetime.fromisoformat(order[-1])
                                                     - datetime.fromisoformat(deal[0]["date"])).days) > 400):
            problems.append("dates out of order")
        events.append(dict(company=re.split(r"\s+[-–]\s*", deal[0]["name"])[0], first_known=deal[0]["date"],
                           known=dated, at_announcement=early or None, terms=merged, outcome=final or None,
                           problems=problems, papers=[{k: p[k] for k in ("date", "kind", "title", "url")} for p in deal]))
    events.sort(key=lambda e: e["first_known"])
    (ROOT/"india_buybacks.json").write_text(json.dumps(events, indent=1, ensure_ascii=False))
    count = lambda test: sum(map(bool, map(test, events)))
    print(dict(tender_offers=len(events), first=events[0]["first_known"], last=events[-1]["first_known"],
               pages_missing=lost, unread_papers=sum(not p["text"] for p in papers),
               has_announcement=count(lambda e: e["known"]["announcement"]), has_letter=count(lambda e: e["known"]["letter"]),
               has_result=count(lambda e: e["outcome"]), clean=count(lambda e: not e["problems"]),
               identified=count(lambda e: e["terms"]["isin"] or e["terms"]["nse"] or e["terms"]["bse"])))


def sp500_build():
    """Index changes from Wikipedia's table. Effective dates only: announcements come days earlier."""
    raw = cached(ROOT/"us/sp500_changes.wiki", lambda: get(
        "https://en.wikipedia.org/w/index.php?title=Historical_components_of_the_S%26P_500&action=raw")).decode()
    table = raw[raw.index('id="changes"'):]
    table = table[:table.index("\n|}")]
    events, odd = [], 0
    for row in table.split("\n|-")[1:]:
        row = re.sub(r"<!--.*?-->", "", row, flags=re.S)
        source = re.search(r"\|\s*date\s*=\s*([^|}]+)", row)
        row = re.sub(r"<ref[^>]*/>|<ref.*?</ref>", "", row, flags=re.S)
        row = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", row)
        cells = [plain(c) for c in re.split(r"\n\s*\|\|?|\|\|", row)[1:]]
        day = day_in(cells[0]) if cells else None
        if not day or len(cells) < 6:
            odd += bool(day)
            continue
        reason = cells[5]
        events.append(dict(effective=day, source_dated=day_in(source[1]) or source[1].strip() if source else None,
                           added=cells[1] or None, added_name=cells[2] or None, removed=cells[3] or None,
                           removed_name=cells[4] or None, reason=reason,
                           forced_exit=bool(re.search(r"(?i)acqui|merg|bankrup|bought|private|taken over|purchas", reason))))
    events = sorted((e for e in events if e["effective"] <= LOCK), key=lambda e: e["effective"])
    (ROOT/"us_sp500_changes.json").write_text(json.dumps(events, indent=1, ensure_ascii=False))
    print(dict(changes=len(events), first=events[0]["effective"], last=events[-1]["effective"], odd_rows=odd,
               removals=sum(bool(e["removed"]) for e in events),
               removals_still_trading=sum(bool(e["removed"]) and not e["forced_exit"] for e in events)))


FEED = "https://huggingface.co/datasets/lfqian/sec-edgar-feed/resolve/main/data"
INDEX = "https://huggingface.co/datasets/alea-institute/kl3m-index-edgar-filings/resolve/main/data"
INDEX_END = "2025-02-14"  # the index stops here, later days are scanned in the full-text copy
PART = re.compile(r"SC TO-I|EX-99\.?\(?A\)?\.?\(?[15]", re.I)


def us_index():
    """Filing lists of the kinds that mark events, from a public copy of the regulator's index."""
    import duckdb
    for n in range(16):
        cached(ROOT/f"us/raw/{n:05d}.parquet", lambda: get(f"{INDEX}/train-{n:05d}-of-00016.parquet"))
    db = duckdb.connect()
    db.execute("set threads=4; set memory_limit='1200MB'")
    db.execute(f"""copy (select cik, name, formerNames, filingDate, form, accessionNumber, tickers, sic, items,
        acceptanceDateTime, entityType from '{ROOT}/us/raw/*.parquet'
        where form like 'SC TO%' or form like 'SC 13E4%' or form in ('25', '25-NSE', '10-12B')
        or (form in ('8-K', '424B4', 'S-1', '425', 'DEFM14A') and (sic='6770'
            or regexp_matches(name || ' ' || coalesce(formerNames::varchar, ''),
                '(?i)(acquisition|merger|spac)[a-z ]* (corp|co|inc|ltd|holdings)'))))
        to '{ROOT}/us/index.parquet' (format parquet)""")
    print(db.execute(f"select form, count(*) from '{ROOT}/us/index.parquet' group by 1 order by 2 desc").fetchall())


def us_offer_days():
    """Issuer offers by operating companies, plus funds that are or were exchange listed."""
    import duckdb
    rows = duckdb.connect().execute(f"""with i as (select * from '{ROOT}/us/index.parquet'),
        listed as (select cik from i where form in ('25', '25-NSE') or tickers <> '')
        select filingDate::varchar, accessionNumber from i where form = 'SC TO-I'
        and ((sic not in ('', '0000', '6770') and sic is not null) or cik in (select cik from listed))""").fetchall()
    days = {}
    for day, key in rows:
        days.setdefault(day[:10], set()).add(key)
    day = datetime.fromisoformat(INDEX_END)
    while (day := day+timedelta(1)) <= datetime.fromisoformat(LOCK):
        if day.weekday() < 5:
            days[str(day.date())] = None  # not indexed, take every operating-looking offer
    return days


def fetch_offers(day, wanted):
    """Read only the needed blocks of one day's file. A marker file records a finished day."""
    import fsspec
    import pyarrow.parquet as pq
    done = ROOT/"us/days"/day
    if done.exists():
        return
    y, m, d = day.split("-")
    url = f"{FEED}/year={y}/quarter={(int(m)-1)//3+1}/{y}{m}{d}.parquet"
    found = 0
    try:
        with fsspec.filesystem("https").open(url, block_size=2**20, cache_type="readahead") as f:
            table = pq.ParquetFile(f, buffer_size=2**20, pre_buffer=False)  # stream, never load a whole block
            for g in range(table.num_row_groups):
                head = table.read_row_group(g, columns=["accession", "form_type", "company_name", "cik"]).to_pylist()
                hits = [i for i, r in enumerate(head) if (r["accession"] in wanted if wanted else
                        r["form_type"] == "SC TO-I" and not re.search(
                            r"(?i)\b(fund|funds|llc|l\.l\.c\.|partners)\b", r["company_name"] or ""))]
                if not hits:
                    continue
                wanted_rows, start = set(hits), 0
                # Small batches keep memory low, a block can hold hundreds of long filings.
                for batch in table.iter_batches(batch_size=1, row_groups=[g], columns=["documents"]):
                    for i in sorted(wanted_rows & set(range(start, start+len(batch)))):
                        filing = batch.slice(i-start, 1).to_pylist()[0]["documents"]
                        parts = [dict(type=p["type"], text=plain(p["text"] or "")[:400000])
                                 for p in filing if PART.match(p["type"] or "")]
                        body = json.dumps(dict(head[i], filed=day, parts=parts)).encode()
                        cached(ROOT/"us/offers"/(head[i]["accession"]+".json.gz"), lambda: gzip.compress(body))
                        found += 1
                    start += len(batch)
    except FileNotFoundError:
        found = -1
    except Exception as e:
        print("retry later", day, repr(e)[:100], flush=True)
        return
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(f"{found} of {len(wanted) if wanted else 'scan'}")


def us_offers():
    """Slow part. SHARE of SHARES lets several machines split it, SECONDS stops early to save progress."""
    share, shares, seconds = map(int, (sys.argv[2:5] or (0, 1, 10**9)))
    plan = ROOT/"us/days.json"  # written once, so a helper machine needs no index
    days = json.loads(cached(plan, lambda: json.dumps(
        {d: sorted(w) if w else None for d, w in us_offer_days().items()}).encode()))
    start = time.monotonic()
    for n, (day, wanted) in enumerate(sorted(days.items(), reverse=True)):
        if n % shares == share and time.monotonic()-start < seconds:
            # A fresh process per day returns all memory, and one oversized day cannot stop the rest.
            worker = multiprocessing.get_context("fork").Process(target=fetch_offers, args=(day, wanted))
            worker.start()
            worker.join(900)
            if worker.is_alive():
                worker.kill()
            if worker.exitcode != 0:
                print("failed", day, worker.exitcode, flush=True)


COMMANDS = {"india-download": india_download, "india-text": india_text, "india-build": india_build,
            "sp500-build": sp500_build, "us-index": us_index, "us-offers": us_offers}

if __name__ == "__main__":
    COMMANDS[sys.argv[1]]()
