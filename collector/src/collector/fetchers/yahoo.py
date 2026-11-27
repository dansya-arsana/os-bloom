"""Yahoo Finance chart API: keyless daily closes + a fresher last quote.

The keyless equity source. Uses http.USER_AGENT like every other fetcher --
verified 2026-09-06 that Yahoo serves this endpoint to an honest UA; only the
bare `curl/x.y` default is throttled.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
from datetime import date, datetime, timezone

from collector.http import USER_AGENT, GetText


class Quote:  # simple carrier: closes + a possibly-fresher last
    def __init__(self, closes: list[tuple[date, float]], last: float | None, last_ts: str | None):
        self.closes = closes
        self.last = last
        self.last_ts = last_ts


def parse_chart(text: str) -> Quote:
    chart = json.loads(text)["chart"]
    results = chart.get("result")
    if not results:
        # unknown/delisted symbol: {"chart": {"result": null, "error": {...}}}
        err = (chart.get("error") or {}).get("description", "no result")
        raise ValueError(f"yahoo chart error: {err}")
    result = results[0]
    timestamps = result.get("timestamp") or []
    closes_raw = (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    closes = [
        (datetime.fromtimestamp(ts, tz=timezone.utc).date(), float(c))
        for ts, c in zip(timestamps, closes_raw)
        if c is not None
    ]
    if not closes:
        raise ValueError("yahoo chart contained no usable points")
    closes.sort(key=lambda p: p[0])  # callers rely on closes[-1] being latest
    meta = result.get("meta") or {}
    last = meta.get("regularMarketPrice")
    market_time = meta.get("regularMarketTime")
    last_ts = (
        datetime.fromtimestamp(market_time, tz=timezone.utc).isoformat().replace("+00:00", "Z")
        if market_time
        else None
    )
    return Quote(closes, float(last) if last is not None else None, last_ts)


# Fallback through zapi.ink (Radar's scraper API) when Yahoo refuses this address, e.g. HTTP 429 from a datacenter.
# Only for the symbols in ZAPI_YAHOO_SYMBOLS (default: the ones Radar's gold terminal shows) and at most once per
# ZAPI_YAHOO_TTL seconds per symbol and range, so the shared zapi quota is not spent on panels nobody looks at.
ZAPI_URL = "https://api.zapi.ink/v1/yahoo-finance/historical"
_zapi_memo: dict[tuple[str, str], tuple[float, Quote]] = {}


def _zapi_symbols() -> set[str]:
    raw = os.environ.get("ZAPI_YAHOO_SYMBOLS", "DX-Y.NYB,GC=F,SI=F")
    return {x.strip() for x in raw.split(",") if x.strip()}


def parse_zapi(text: str) -> Quote:
    body = json.loads(text)
    data = body.get("data") if isinstance(body, dict) and "data" in body else body
    candles = (data or {}).get("candles") or []
    closes = sorted(
        (date.fromisoformat(c["date"][:10]), float(c["close"])) for c in candles if c.get("close") is not None and c.get("date")
    )
    if not closes:
        raise ValueError("zapi yahoo history contained no usable points")
    last_c = max((c for c in candles if c.get("close") is not None), key=lambda c: c.get("timestamp") or 0)
    ts = last_c.get("timestamp")
    last_ts = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z") if ts else None
    return Quote(closes, float(last_c["close"]), last_ts)


async def fetch_chart(symbol: str, get_text: GetText, range_: str = "1y") -> Quote:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}"
    try:
        return parse_chart(await get_text(url, params={"range": range_, "interval": "1d"}))
    except Exception:
        key = os.environ.get("ZAPI_API_KEY", "").strip()
        if not key or symbol not in _zapi_symbols():
            raise
        memo = _zapi_memo.get((symbol, range_))
        if memo and time.time() - memo[0] < float(os.environ.get("ZAPI_YAHOO_TTL", "900")):
            return memo[1]
        q = parse_zapi(await get_text(ZAPI_URL, params={"symbol": symbol, "range": range_, "interval": "1d"},
                                      headers={"User-Agent": USER_AGENT, "x-api-key": key}))
        _zapi_memo[(symbol, range_)] = (time.time(), q)
        return q


def ratio_points(
    closes_a: list[tuple[date, float]], closes_b: list[tuple[date, float]]
) -> list[tuple[date, float]]:
    """Numerator/denominator closes aligned on common dates (cycle ratio series)."""
    b_by_date = dict(closes_b)
    out = []
    for d, a in closes_a:
        b = b_by_date.get(d)
        if b:  # skip missing dates and zero denominators
            out.append((d, round(a / b, 4)))
    return out
