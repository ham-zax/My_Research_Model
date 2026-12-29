"""Build the ready-made markets from the local price caches. No downloads, no scoring.

Run: python experiments/agent_lab/markets.py us|india|crypto
"""
from datetime import date, timedelta
import json
from pathlib import Path
import sys

from mfsm_sim.agent_lab import LOCK, encode, parse, publish, validate
from mfsm_sim.all_weather_core import sanitize_yahoo_split_glitches
from mfsm_sim.rotation_audit import load_us
from mfsm_sim.spot_replay import fund_universe

HERE, CACHE = Path(__file__).parent, Path("data/real_spot")
FIELDS = ("open", "high", "low", "close", "volume")


def bars(path):
    return json.loads((CACHE/path).read_bytes())


def us():
    panel, radar, _ = load_us(CACHE/"extended_usa", "2007-05-30", LOCK)
    p = fund_universe(panel).panel
    return [dict(date=d, bars={s: [float(getattr(p, f)[t, j]) for f in FIELDS]
                               for j, s in enumerate(p.symbols)},
                 features=dict(vix=float(radar.vix[t]), vix3m=float(radar.vix3m[t])))
            for t, d in enumerate(p.dates)]


def india():
    """Reinvested fund units. Bars without volume are omitted: nobody traded."""
    names = ("NIFTYBEES", "JUNIORBEES", "BANKBEES", "PSUBNKBEES", "INFRABEES", "CPSEETF",
             "CONSUMBEES", "GOLDBEES", "MON100")
    funds = {}
    for name in names:
        rows, _ = sanitize_yahoo_split_glitches(bars(f"yahoo_india_nse/{name}.NS.json"), name)
        funds[name] = {}
        for r in rows:
            k = r["adj_close"]/r["close"]
            o, h, low, c = (r[f]*k for f in FIELDS[:4])
            if r["volume"] > 0:
                funds[name][r["date"]] = [o, max(o, h, low, c), min(o, h, low, c), c, r["volume"]/k]
    vix, rupee = ({r["date"]: r["close"] for r in bars(f"yahoo_india_nse/{f}.json")}
                  for f in ("INDIAVIX", "USDINR"))
    out, last = [], {}
    for d in sorted(funds["NIFTYBEES"]):
        # The rupee quote for a date is final after India closes, so use the previous one.
        last["india_vix"] = vix.get(d, last.get("india_vix"))
        if d <= LOCK and None not in last.values() and "usd_inr" in last:
            out.append(dict(date=d, bars={s: f[d] for s, f in funds.items() if d in f},
                            features=dict(last)))
        last["usd_inr"] = rupee.get(d, last.get("usd_inr"))
    return out


def crypto():
    """Survivors plus coins that collapsed. A gap over a week or a final bar ends a listing.

    Holders of an ended listing are paid its last close the next day. A relisting is a new
    symbol. The coins were still picked with hindsight, so treat coin selection with care.
    """
    files = sorted((CACHE/"binance_spot_daily").glob("*.json"))
    files += sorted((CACHE/"crypto_trauma/graveyard").glob("*.json"))
    files += sorted((CACHE/"crypto_trauma/hollow_book").glob("*.json"))
    days, payout, first = {}, {}, "2020-10-01"
    for path in files:
        name, part, previous = path.stem.removesuffix("USDT"), 1, None
        rows = [r for r in json.loads(path.read_bytes()) if first <= r["date"] <= LOCK]
        for r in rows+[None]:
            at = date.fromisoformat(r["date"]) if r else date.fromisoformat(LOCK)
            if previous and (at-previous).days > (7 if r else 0):
                payout.setdefault(str(previous+timedelta(1)), {})[symbol] = close
                part += 1
            if r:
                symbol, previous, close = name if part == 1 else f"{name}_{part}", at, r["close"]
                day = days.setdefault(r["date"], dict(bars={}, features={}))
                if r["volume"] > 0:
                    day["bars"][symbol] = [r[f] for f in FIELDS]
                    day["features"][f"taker_buy_share_{symbol}"] = r["taker_buy_volume"]/r["volume"]
    for path in (CACHE/"binance_funding").glob("*.json"):
        name = path.stem.removesuffix("USDT")
        for r in json.loads(path.read_bytes()):
            if name in days.get(r["date"], dict(bars={}))["bars"]:
                f = days[r["date"]]["features"]
                f[f"funding_{name}"] = f.get(f"funding_{name}", 0.)+r["funding_rate"]
    return [dict(date=d, **days[d], settlements=payout.get(d, {})) for d in sorted(days)]


if __name__ == "__main__":
    market = sys.argv[1]
    rows = {"us": us, "india": india, "crypto": crypto}[market]()
    config = parse((HERE/f"{market}.json").read_bytes())
    target = HERE/config.pop("data")
    found = sorted({s for r in rows for s in r["bars"]})
    if found != sorted(config["symbols"]):
        raise SystemExit(f"protocol symbols should be {json.dumps(found)}")
    validate(config, rows)
    publish(target, encode(rows))
    print(f"{market}: {len(rows)} bars, {len(found)} symbols, {rows[0]['date']} to {rows[-1]['date']}")
