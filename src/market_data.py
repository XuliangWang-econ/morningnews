from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional, Tuple
from urllib.parse import quote
import httpx
from src.models import MarketQuote

MARKET_TARGETS: List[Tuple[str, str, str]] = [
    ("S&P 500", "^GSPC", "price"),
    ("Nasdaq", "^IXIC", "price"),
    ("10Y 美债", "^TNX", "yield"),
    ("EUR/USD", "EURUSD=X", "fx"),
    ("Brent 原油", "BZ=F", "price"),
    ("OMX Helsinki 25", "^OMXH25", "price"),
]

def _format_price(price: float, kind: str) -> str:
    if kind == "yield":
        return f"{price:.2f}%"
    if kind == "fx":
        return f"{price:.4f}"
    return f"{price:,.2f}"

def _extract_closes(result: dict) -> Tuple[Optional[float], Optional[float]]:
    meta = result.get("meta") or {}
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")

    indicators = (result.get("indicators") or {}).get("quote") or []
    closes: List[float] = []
    if indicators and isinstance(indicators[0], dict):
        raw_closes = indicators[0].get("close") or []
        closes = [float(c) for c in raw_closes if c is not None]

    if price is None and closes:
        price = closes[-1]
    if len(closes) >= 2:
        prev = closes[-2]
    elif prev is None and len(closes) == 1:
        prev = closes[0]

    return (float(price) if price is not None else None, float(prev) if prev is not None else None)

def fetch_single_quote(name: str, symbol: str, kind: str, timeout_secs: float = 5.0) -> Optional[MarketQuote]:
    """Fetch a single market quote from Yahoo Finance chart API; returns None on any failure."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}?range=5d&interval=1d"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "application/json",
    }
    try:
        with httpx.Client(timeout=timeout_secs, follow_redirects=True, headers=headers) as client:
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()

        results = ((payload.get("chart") or {}).get("result")) or []
        if not results:
            return None

        price, prev = _extract_closes(results[0])
        if price is None:
            return None

        if prev is not None and prev != 0:
            change_pct = ((price - prev) / prev) * 100.0
        else:
            change_pct = 0.0

        return MarketQuote(
            name=name,
            symbol=symbol,
            price_str=_format_price(price, kind),
            change_pct=round(change_pct, 2),
            change_str=f"{change_pct:+.2f}%",
        )
    except Exception:
        return None

def fetch_market_snapshot(timeout_secs: float = 5.0) -> List[MarketQuote]:
    """Concurrently fetch overnight market quotes; weak dependency that never raises."""
    try:
        with ThreadPoolExecutor(max_workers=len(MARKET_TARGETS)) as executor:
            futures = [
                executor.submit(fetch_single_quote, name, symbol, kind, timeout_secs)
                for name, symbol, kind in MARKET_TARGETS
            ]
            quotes: List[MarketQuote] = []
            for fut in futures:
                try:
                    q = fut.result()
                    if q is not None:
                        quotes.append(q)
                except Exception:
                    continue
            return quotes
    except Exception:
        return []
