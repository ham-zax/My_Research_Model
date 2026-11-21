"""Additional free real-market structural data loaders (VIX radar, TLT/BIL, 4h crypto sessions, funding rates).

All data comes from free public endpoints (Yahoo Finance & Binance public APIs)
and is cached locally under ``data/real_spot/`` for fast offline repeatability.
Derivatives data (VIX, VIX3M, Binance perpetual funding rates) is strictly
READ-ONLY market-structure telemetry—execution remains 100% spot-only cash.
"""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import json
from pathlib import Path
import urllib.request

import numpy as np

from .real_data import (
    DEFAULT_ETF_UNIVERSE,
    SpotMarketPanel,
    _fetch_yahoo_symbol,
    load_yahoo_etf_panel,
)


EXTENDED_ETF_UNIVERSE = DEFAULT_ETF_UNIVERSE + ("TLT", "BIL")
CRYPTO_SESSION_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT")


@dataclass(frozen=True)
class VolatilityRadarPanel:
    """Aligned daily read-only options-market weather radar (VIX & VIX3M)."""

    dates: tuple[str, ...]
    vix: np.ndarray
    vix3m: np.ndarray

    @property
    def term_ratio(self) -> np.ndarray:
        """VIX / VIX3M: > 1.0 indicates backwardation / dealer stress."""
        return self.vix / np.maximum(1e-6, self.vix3m)


@dataclass(frozen=True)
class CryptoSessionPanel:
    """Aligned daily 3-continent session decomposition from 4h Binance Spot candles.

    Sessions (UTC):
      - Asia:   00:00 -> 08:00 UTC (bars starting at 00:00 and 04:00)
      - Europe: 08:00 -> 16:00 UTC (bars starting at 08:00 and 12:00)
      - US:     16:00 -> 24:00 UTC (bars starting at 16:00 and 20:00)
    """

    symbols: tuple[str, ...]
    dates: tuple[str, ...]
    close: np.ndarray              # Daily close (T, N)
    asia_ret: np.ndarray           # Asia session compound return (T, N)
    europe_ret: np.ndarray         # Europe session compound return (T, N)
    us_ret: np.ndarray             # US session compound return (T, N)
    asia_net_buy: np.ndarray       # Asia net taker-buy ratio in [-1, 1] (T, N)
    europe_net_buy: np.ndarray     # Europe net taker-buy ratio in [-1, 1] (T, N)
    us_net_buy: np.ndarray         # US net taker-buy ratio in [-1, 1] (T, N)


def load_extended_etf_and_vix_radar(
    cache_dir: Path | str = "data/real_spot/yahoo_etfs",
    years: int = 12,
    refresh: bool = False,
) -> tuple[SpotMarketPanel, VolatilityRadarPanel]:
    """Load extended ETF panel (including TLT & BIL) aligned with ^VIX and ^VIX3M."""
    panel = load_yahoo_etf_panel(
        symbols=EXTENDED_ETF_UNIVERSE, cache_dir=cache_dir, years=years, refresh=refresh
    )
    cache = Path(cache_dir)
    radar_map: dict[str, dict[str, float]] = {}
    for sym, fname in (("%5EVIX", "VIX"), ("%5EVIX3M", "VIX3M")):
        path = cache / f"{fname}.json"
        if path.exists() and not refresh:
            rows = json.loads(path.read_text(encoding="utf-8"))
        else:
            rows = _fetch_yahoo_symbol(sym, years=years)
            path.write_text(json.dumps(rows), encoding="utf-8")
        radar_map[fname] = {r["date"]: r["close"] for r in rows}

    # Forward-fill any rare single-day index quote holiday gap strictly causally.
    vix = np.empty(panel.n_days, dtype=float)
    vix3m = np.empty(panel.n_days, dtype=float)
    last_v, last_v3 = 18.0, 20.0
    for i, day in enumerate(panel.dates):
        if day in radar_map["VIX"]:
            last_v = float(radar_map["VIX"][day])
        if day in radar_map["VIX3M"]:
            last_v3 = float(radar_map["VIX3M"][day])
        vix[i] = last_v
        vix3m[i] = last_v3

    return panel, VolatilityRadarPanel(dates=panel.dates, vix=vix, vix3m=vix3m)


def _fetch_binance_funding_history(symbol: str, start_date: str = "2020-10-01") -> list[dict]:
    start_ms = int(
        datetime.datetime.strptime(start_date, "%Y-%m-%d")
        .replace(tzinfo=datetime.timezone.utc)
        .timestamp()
        * 1000
    )
    rows: list[dict] = []
    seen = set()
    cursor = start_ms
    while True:
        url = (
            f"https://fapi.binance.com/fapi/v1/fundingRate?symbol={symbol}"
            f"&startTime={cursor}&limit=1000"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            batch = json.loads(resp.read().decode("utf-8"))
        if not batch:
            break
        for item in batch:
            ft = int(item["fundingTime"])
            if ft in seen:
                continue
            seen.add(ft)
            day = datetime.datetime.fromtimestamp(
                ft / 1000.0, datetime.timezone.utc
            ).strftime("%Y-%m-%d")
            rows.append({
                "time_ms": ft,
                "date": day,
                "funding_rate": float(item["fundingRate"]),
            })
        last_ms = int(batch[-1]["fundingTime"])
        if len(batch) < 1000 or last_ms <= cursor:
            break
        cursor = last_ms + 1
    return rows


def load_daily_funding_radar(
    symbols: tuple[str, ...],
    dates: tuple[str, ...],
    cache_dir: Path | str = "data/real_spot/binance_funding",
    start_date: str = "2020-10-01",
    refresh: bool = False,
) -> np.ndarray:
    """Load daily summed 8h perpetual funding rates (T, N) aligned to spot dates (read-only radar)."""
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    out = np.zeros((len(dates), len(symbols)), dtype=float)
    for j, sym in enumerate(symbols):
        path = cache / f"{sym}.json"
        if path.exists() and not refresh:
            rows = json.loads(path.read_text(encoding="utf-8"))
        else:
            rows = _fetch_binance_funding_history(sym, start_date=start_date)
            path.write_text(json.dumps(rows), encoding="utf-8")
        by_day: dict[str, list[float]] = {}
        for r in rows:
            by_day.setdefault(r["date"], []).append(r["funding_rate"])
        for i, d in enumerate(dates):
            vals = by_day.get(d)
            if vals:
                out[i, j] = float(sum(vals))
    return out


def _fetch_binance_4h_sessions(symbol: str, start_date: str = "2022-01-01") -> list[dict]:
    """Fetch 4h Binance spot candles and aggregate into strict daily Asia/Europe/US sessions."""
    start_ms = int(
        datetime.datetime.strptime(start_date, "%Y-%m-%d")
        .replace(tzinfo=datetime.timezone.utc)
        .timestamp()
        * 1000
    )
    by_day: dict[str, dict] = {}
    cursor = start_ms
    while True:
        url = (
            f"https://api.binance.com/api/v3/klines?symbol={symbol}"
            f"&interval=4h&startTime={cursor}&limit=1000"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            batch = json.loads(resp.read().decode("utf-8"))
        if not batch:
            break
        for k in batch:
            open_ms = int(k[0])
            dt = datetime.datetime.fromtimestamp(open_ms / 1000.0, datetime.timezone.utc)
            day = dt.strftime("%Y-%m-%d")
            hour = dt.hour
            o, c, v, tbv = float(k[1]), float(k[4]), float(k[5]), float(k[9])
            if o <= 0 or c <= 0:
                continue
            rec = by_day.setdefault(day, {
                "date": day,
                "bars": 0,
                "close": c,
                "asia": [1.0, 0.0, 0.0],    # [gross_factor, gross_vol, signed_vol]
                "europe": [1.0, 0.0, 0.0],
                "us": [1.0, 0.0, 0.0],
            })
            sess = "asia" if hour < 8 else ("europe" if hour < 16 else "us")
            rec[sess][0] *= (c / o)
            rec[sess][1] += v
            rec[sess][2] += (2.0 * tbv - v)
            rec["bars"] += 1
            if hour == 20:
                rec["close"] = c
        last_ms = int(batch[-1][0])
        if len(batch) < 1000 or last_ms <= cursor:
            break
        cursor = last_ms + 4 * 3_600_000

    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    out = []
    for day in sorted(by_day):
        if day >= today:
            continue
        r = by_day[day]
        if r["bars"] < 6:
            continue
        out.append({
            "date": day,
            "close": r["close"],
            "asia_ret": r["asia"][0] - 1.0,
            "europe_ret": r["europe"][0] - 1.0,
            "us_ret": r["us"][0] - 1.0,
            "asia_net_buy": r["asia"][2] / max(1e-9, r["asia"][1]),
            "europe_net_buy": r["europe"][2] / max(1e-9, r["europe"][1]),
            "us_net_buy": r["us"][2] / max(1e-9, r["us"][1]),
        })
    return out


def load_crypto_session_panel(
    symbols: tuple[str, ...] = CRYPTO_SESSION_SYMBOLS,
    cache_dir: Path | str = "data/real_spot/binance_4h_sessions",
    start_date: str = "2022-01-01",
    refresh: bool = False,
) -> CryptoSessionPanel:
    """Download/cache 4h spot candles compressed into daily Asia/Europe/US sessions."""
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    series: dict[str, dict[str, dict]] = {}
    for sym in symbols:
        path = cache / f"{sym}.json"
        if path.exists() and not refresh:
            rows = json.loads(path.read_text(encoding="utf-8"))
        else:
            rows = _fetch_binance_4h_sessions(sym, start_date=start_date)
            path.write_text(json.dumps(rows), encoding="utf-8")
        series[sym] = {r["date"]: r for r in rows}

    common_dates = sorted(set.intersection(*(set(m.keys()) for m in series.values())))
    t_len, n = len(common_dates), len(symbols)
    close = np.empty((t_len, n))
    a_r, e_r, u_r = np.empty((t_len, n)), np.empty((t_len, n)), np.empty((t_len, n))
    a_b, e_b, u_b = np.empty((t_len, n)), np.empty((t_len, n)), np.empty((t_len, n))
    for j, sym in enumerate(symbols):
        m = series[sym]
        for i, d in enumerate(common_dates):
            r = m[d]
            close[i, j] = r["close"]
            a_r[i, j] = r["asia_ret"]
            e_r[i, j] = r["europe_ret"]
            u_r[i, j] = r["us_ret"]
            a_b[i, j] = r["asia_net_buy"]
            e_b[i, j] = r["europe_net_buy"]
            u_b[i, j] = r["us_net_buy"]
    return CryptoSessionPanel(
        symbols=tuple(symbols),
        dates=tuple(common_dates),
        close=close,
        asia_ret=a_r,
        europe_ret=e_r,
        us_ret=u_r,
        asia_net_buy=a_b,
        europe_net_buy=e_b,
        us_net_buy=u_b,
    )
