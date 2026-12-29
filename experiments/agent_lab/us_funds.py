"""Convert only the existing #014 cache to total-return units. No new dates or scoring."""
from pathlib import Path

from mfsm_sim.agent_lab import encode, parse, publish, validate
from mfsm_sim.rotation_audit import load_us
from mfsm_sim.spot_replay import fund_universe


if __name__ == "__main__":
    panel, radar, hashes = load_us(Path("data/real_spot/yahoo_etfs"), "2019-01-02", "2026-11-19")
    p = fund_universe(panel).panel
    fields = (p.open, p.high, p.low, p.close, p.volume)
    rows = [dict(date=d, bars={s: [float(a[t, j]) for a in fields]
                               for j, s in enumerate(p.symbols)},
                 features=dict(vix=float(radar.vix[t]), vix3m=float(radar.vix3m[t])))
            for t, d in enumerate(p.dates)]
    protocol = Path(__file__).with_name("us_funds.json")
    config = parse(protocol.read_bytes())
    dest = protocol.parent/config.pop("data")
    validate(config, rows)
    publish(dest, encode(rows))
    publish(dest.with_suffix(".sources.json"), encode(hashes))
    print(f"{len(rows)} sessions, {len(p.symbols)} funds")
