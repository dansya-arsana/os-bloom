"""Yahoo refused (e.g. 429 from a datacenter): allowed symbols fall back to zapi.ink, once per TTL; others still fail."""
import asyncio
import json

import pytest

from collector.fetchers import yahoo

ZAPI_BODY = json.dumps({"ok": True, "data": {"candles": [
    {"timestamp": 1792987200, "date": "2026-10-26", "close": 101.96},
    {"timestamp": 1793073600, "date": "2026-10-27", "close": 102.32},
]}})


def make_get(calls):
    async def get_text(url, params=None, headers=None):
        calls.append((url, headers))
        if "yahoo.com" in url:
            raise RuntimeError("HTTP 429 for https://query1.finance.yahoo.com/v8/finance/chart/X")
        return ZAPI_BODY
    return get_text


def test_falls_back_to_zapi_with_key_and_memoizes(monkeypatch):
    monkeypatch.setenv("ZAPI_API_KEY", "k")
    yahoo._zapi_memo.clear()
    calls = []
    q = asyncio.run(yahoo.fetch_chart("DX-Y.NYB", make_get(calls)))
    assert q.last == 102.32 and q.closes[-1][1] == 102.32 and q.last_ts.endswith("Z")
    assert calls[1][0] == yahoo.ZAPI_URL and calls[1][1]["x-api-key"] == "k"
    asyncio.run(yahoo.fetch_chart("DX-Y.NYB", make_get(calls)))
    assert sum(1 for u, _ in calls if u == yahoo.ZAPI_URL) == 1  # second call served from the memo


def test_no_fallback_for_other_symbols_or_without_key(monkeypatch):
    monkeypatch.setenv("ZAPI_API_KEY", "k")
    with pytest.raises(RuntimeError):
        asyncio.run(yahoo.fetch_chart("^GSPC", make_get([])))
    monkeypatch.delenv("ZAPI_API_KEY")
    yahoo._zapi_memo.clear()
    with pytest.raises(RuntimeError):
        asyncio.run(yahoo.fetch_chart("DX-Y.NYB", make_get([])))
