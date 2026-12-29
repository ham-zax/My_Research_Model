"""Free real-market spot data loader and local cache (Yahoo Finance & Binance Spot).

Strictly uses public daily spot market data (adjusted total-return close for
ETFs/stocks so dividends are accurately reflected; spot OHLCV + taker-buy volume
for Binance spot crypto). Caches downloaded series under ``data/real_spot/`` so
experiments are fast, offline-reproducible, and hash-verifiable.
"""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import json
from pathlib import Path
import urllib.request

import numpy as np


DEFAULT_ETF_UNIVERSE = (
    # Offensive equity & sector ETFs + Gold
    "SPY", "QQQ", "IWM", "XLK", "XLF", "XLE", "XLV", "XLI", "EFA", "EEM", "GLD",
    # Canaries & defensive bonds / T-bill cash proxy
    "TIP", "BND", "IEF", "SHY",
)

DEFAULT_CRYPTO_SPOT_UNIVERSE = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "ADAUSDT", "LINKUSDT", "AVAXUSDT",
)


@dataclass(frozen=True)
class SpotMarketPanel:
    """Aligned daily real-market spot panel: shape (T, N) with zero NaNs."""

    name: str
    symbols: tuple[str, ...]
    dates: tuple[str, ...]
    close: np.ndarray        # Adjusted total-return close (T, N)
    raw_close: np.ndarray    # Unadjusted close (T, N)
    open: np.ndarray         # Open (T, N)
    high: np.ndarray         # High (T, N)
    low: np.ndarray          # Low (T, N)
    volume: np.ndarray       # Share/coin volume (T, N)
    taker_buy_volume: np.ndarray | None = None  # Exact spot buy volume (Binance Spot)
    observed: np.ndarray | None = None  # False for placeholders and frozen marks

    @property
    def n_days(self) -> int:
        return len(self.dates)

    @property
    def n_assets(self) -> int:
        return len(self.symbols)

    def idx(self, symbol: str) -> int:
        return self.symbols.index(symbol)

    def returns(self) -> np.ndarray:
        """Daily simple total returns (T, N), with row 0 = 0.0."""
        if (self.close.shape != (self.n_days, self.n_assets)
                or not np.isfinite(self.close).all() or np.any(self.close <= 0)):
            raise ValueError("close prices must be aligned, finite and positive")
        rets = np.zeros_like(self.close, dtype=float)
        rets[1:] = self.close[1:] / self.close[:-1] - 1.0
        return rets


def _fetch_yahoo_symbol(symbol: str, years: int = 12) -> list[dict]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={years}y&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    result = payload["chart"]["result"][0]
    timestamps = result["timestamp"]
    quote = result["indicators"]["quote"][0]
    adj_list = result["indicators"].get("adjclose", [{}])[0].get("adjclose")
    rows = []
    seen_dates = set()
    for i, ts in enumerate(timestamps):
        c = quote["close"][i]
        o = quote["open"][i]
        h = quote["high"][i]
        lo = quote["low"][i]
        v = quote["volume"][i]
        adj = adj_list[i] if adj_list is not None else c
        if any(x is None for x in (c, o, h, lo, v, adj)):
            continue
        if c <= 0 or adj <= 0 or v < 0:
            continue
        day = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%d")
        if day in seen_dates:
            # Keep the latest valid record if Yahoo emits a duplicate intraday tail bar.
            rows[-1] = {
                "date": day,
                "adj_close": float(adj),
                "close": float(c),
                "open": float(o),
                "high": float(h),
                "low": float(lo),
                "volume": float(v),
            }
            continue
        seen_dates.add(day)
        rows.append({
            "date": day,
            "adj_close": float(adj),
            "close": float(c),
            "open": float(o),
            "high": float(h),
            "low": float(lo),
            "volume": float(v),
        })
    return rows


def load_yahoo_etf_panel(
    symbols: tuple[str, ...] = DEFAULT_ETF_UNIVERSE,
    cache_dir: Path | str = "data/real_spot/yahoo_etfs",
    years: int = 12,
    refresh: bool = False,
) -> SpotMarketPanel:
    """Download/cache daily adjusted ETF data and intersect on common trading dates."""
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    series: dict[str, dict[str, dict]] = {}
    for sym in symbols:
        path = cache / f"{sym}.json"
        if path.exists() and not refresh:
            rows = json.loads(path.read_text(encoding="utf-8"))
        else:
            rows = _fetch_yahoo_symbol(sym, years=years)
            path.write_text(json.dumps(rows), encoding="utf-8")
        series[sym] = {r["date"]: r for r in rows}

    common_dates = sorted(set.intersection(*(set(m.keys()) for m in series.values())))
    if len(common_dates) < 252:
        raise ValueError(f"insufficient aligned trading days: {len(common_dates)}")

    t_len, n_assets = len(common_dates), len(symbols)
    close = np.empty((t_len, n_assets), dtype=float)
    raw_close = np.empty((t_len, n_assets), dtype=float)
    op = np.empty((t_len, n_assets), dtype=float)
    hi = np.empty((t_len, n_assets), dtype=float)
    lo = np.empty((t_len, n_assets), dtype=float)
    vol = np.empty((t_len, n_assets), dtype=float)

    for j, sym in enumerate(symbols):
        by_date = series[sym]
        for i, day in enumerate(common_dates):
            r = by_date[day]
            close[i, j] = r["adj_close"]
            raw_close[i, j] = r["close"]
            op[i, j] = r["open"]
            hi[i, j] = r["high"]
            lo[i, j] = r["low"]
            vol[i, j] = r["volume"]

    return SpotMarketPanel(
        name="yahoo_us_etfs_daily",
        symbols=tuple(symbols),
        dates=tuple(common_dates),
        close=close,
        raw_close=raw_close,
        open=op,
        high=hi,
        low=lo,
        volume=vol,
        taker_buy_volume=None,
    )


def _fetch_binance_spot_daily(symbol: str, start_date: str = "2020-01-01") -> list[dict]:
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
            f"https://api.binance.com/api/v3/klines?symbol={symbol}"
            f"&interval=1d&startTime={cursor}&limit=1000"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            batch = json.loads(resp.read().decode("utf-8"))
        if not batch:
            break
        for k in batch:
            open_ms = int(k[0])
            day = datetime.datetime.fromtimestamp(
                open_ms / 1000.0, datetime.timezone.utc
            ).strftime("%Y-%m-%d")
            if day in seen:
                continue
            seen.add(day)
            rows.append({
                "date": day,
                "open": float(k[1]),
                "high": float(k[2]),
                "low": float(k[3]),
                "close": float(k[4]),
                "volume": float(k[5]),
                "taker_buy_volume": float(k[9]),
            })
        last_open_ms = int(batch[-1][0])
        if len(batch) < 1000 or last_open_ms <= cursor:
            break
        cursor = last_open_ms + 86_400_000
    # Drop the latest bar if it is today's incomplete candle.
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    if rows and rows[-1]["date"] >= today:
        rows.pop()
    return rows


def load_binance_spot_panel(
    symbols: tuple[str, ...] = DEFAULT_CRYPTO_SPOT_UNIVERSE,
    cache_dir: Path | str = "data/real_spot/binance_spot_daily",
    start_date: str = "2020-10-01",
    refresh: bool = False,
) -> SpotMarketPanel:
    """Download/cache Binance spot daily OHLCV + exact spot taker-buy volume."""
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    series: dict[str, dict[str, dict]] = {}
    for sym in symbols:
        path = cache / f"{sym}.json"
        if path.exists() and not refresh:
            rows = json.loads(path.read_text(encoding="utf-8"))
        else:
            rows = _fetch_binance_spot_daily(sym, start_date=start_date)
            path.write_text(json.dumps(rows), encoding="utf-8")
        series[sym] = {r["date"]: r for r in rows}

    common_dates = sorted(set.intersection(*(set(m.keys()) for m in series.values())))
    if len(common_dates) < 365:
        raise ValueError(f"insufficient aligned crypto spot days: {len(common_dates)}")

    t_len, n_assets = len(common_dates), len(symbols)
    close = np.empty((t_len, n_assets), dtype=float)
    op = np.empty((t_len, n_assets), dtype=float)
    hi = np.empty((t_len, n_assets), dtype=float)
    lo = np.empty((t_len, n_assets), dtype=float)
    vol = np.empty((t_len, n_assets), dtype=float)
    tbv = np.empty((t_len, n_assets), dtype=float)

    for j, sym in enumerate(symbols):
        by_date = series[sym]
        for i, day in enumerate(common_dates):
            r = by_date[day]
            close[i, j] = r["close"]
            op[i, j] = r["open"]
            hi[i, j] = r["high"]
            lo[i, j] = r["low"]
            vol[i, j] = r["volume"]
            tbv[i, j] = r["taker_buy_volume"]

    return SpotMarketPanel(
        name="binance_spot_daily",
        symbols=tuple(symbols),
        dates=tuple(common_dates),
        close=close,
        raw_close=close.copy(),
        open=op,
        high=hi,
        low=lo,
        volume=vol,
        taker_buy_volume=tbv,
    )
