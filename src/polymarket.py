import json
from typing import Any, List, Optional, Tuple
import httpx
from src.models import PredictionMarketItem

GAMMA_EVENTS_URL = "https://gamma-api.polymarket.com/events"

INCLUDE_TAGS = {
    "politics", "geopolitics", "economy", "economics", "fed", "fomc",
    "finance", "elections", "world", "macro", "tariffs", "trade",
    "central-banks", "war", "middle-east", "europe", "china",
    "us-politics", "global-elections",
}

EXCLUDE_TAGS = {
    "sports", "esports", "games", "nba", "nfl", "nhl", "mlb",
    "soccer", "football", "tennis", "mma", "ufc",
    "counter-strike-2", "league-of-legends", "dota-2",
    "pop-culture", "entertainment", "music", "movies", "awards",
    "crypto-prices",
}

def _parse_json_list(val: Any) -> list:
    if isinstance(val, list):
        return val
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []
    return []

def _format_volume_24h(vol: float) -> str:
    if vol >= 1_000_000:
        return f"${vol / 1_000_000:.1f}M"
    return f"${vol / 1_000:.0f}K"

def is_macro_or_politics_event(event: dict) -> bool:
    """Filter Polymarket events to liquid politics/geopolitics/macro-economy markets."""
    try:
        vol = float(event.get("volume24hr") or 0.0)
    except Exception:
        return False
    if vol < 50_000:
        return False

    tag_tokens = set()
    for tag in event.get("tags") or []:
        if not isinstance(tag, dict):
            continue
        slug = str(tag.get("slug") or "").strip().lower()
        label = str(tag.get("label") or "").strip().lower()
        if slug:
            tag_tokens.add(slug)
        if label:
            tag_tokens.add(label)

    if tag_tokens & EXCLUDE_TAGS:
        return False
    return bool(tag_tokens & INCLUDE_TAGS)

def _extract_market_tuple(market: dict) -> Optional[Tuple[str, float, float]]:
    outcomes = _parse_json_list(market.get("outcomes"))
    prices = _parse_json_list(market.get("outcomePrices"))
    if not prices:
        return None

    yes_idx = 0
    for idx, outcome in enumerate(outcomes):
        if str(outcome).strip().lower() == "yes":
            yes_idx = idx
            break

    if yes_idx >= len(prices):
        return None

    try:
        prob_pct = float(prices[yes_idx]) * 100.0
    except Exception:
        return None

    raw_chg = market.get("oneDayPriceChange")
    try:
        chg_pct = round(float(raw_chg) * 100.0, 1) if raw_chg is not None else 0.0
    except Exception:
        chg_pct = 0.0

    label = str(market.get("groupItemTitle") or "").strip()
    if not label:
        label = str(outcomes[yes_idx]) if yes_idx < len(outcomes) else "Yes"

    return label, prob_pct, chg_pct

def parse_polymarket_event(event: dict) -> Optional[PredictionMarketItem]:
    """Parse a Polymarket Gamma event dict into a PredictionMarketItem."""
    title = str(event.get("title") or "").strip()
    slug = str(event.get("slug") or "").strip()
    if not title or not slug:
        return None

    raw_markets = event.get("markets") or []
    active_markets = [
        m for m in raw_markets
        if isinstance(m, dict) and m.get("active", True) and not m.get("closed", False)
    ]
    if not active_markets:
        return None

    parsed_submarkets: List[Tuple[str, float, float]] = []
    for m in active_markets:
        extracted = _extract_market_tuple(m)
        if extracted is not None:
            parsed_submarkets.append(extracted)

    if not parsed_submarkets:
        return None

    if len(active_markets) == 1:
        _, prob_pct, lead_chg = parsed_submarkets[0]
        outcome_summary = f"Yes {prob_pct:.0f}%"
    else:
        parsed_submarkets.sort(key=lambda x: x[1], reverse=True)
        top1_label, top1_prob, lead_chg = parsed_submarkets[0]
        if len(parsed_submarkets) >= 2 and parsed_submarkets[1][1] >= 5.0:
            top2_label, top2_prob, _ = parsed_submarkets[1]
            outcome_summary = f"{top1_label} {top1_prob:.0f}% · {top2_label} {top2_prob:.0f}%"
        else:
            outcome_summary = f"{top1_label} {top1_prob:.0f}%"

    change_24h_str = f"{lead_chg:+.1f}%" if abs(lead_chg) >= 0.5 else ""

    try:
        vol = float(event.get("volume24hr") or 0.0)
    except Exception:
        vol = 0.0

    return PredictionMarketItem(
        title=title,
        original_title=title,
        outcome_summary=outcome_summary,
        change_24h_str=change_24h_str,
        change_24h_pct=lead_chg,
        volume_24h_str=_format_volume_24h(vol),
        url=f"https://polymarket.com/event/{slug}",
    )

def fetch_polymarket_highlights(limit: int = 4, timeout_secs: float = 6.0) -> List[PredictionMarketItem]:
    """Fetch top politics/macro Polymarket highlights; weak dependency returning [] on failure."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "application/json",
    }
    params = {
        "active": "true",
        "closed": "false",
        "order": "volume24hr",
        "ascending": "false",
        "limit": 50,
    }
    try:
        with httpx.Client(timeout=timeout_secs, follow_redirects=True, headers=headers) as client:
            resp = client.get(GAMMA_EVENTS_URL, params=params)
            resp.raise_for_status()
            events = resp.json()

        if not isinstance(events, list):
            return []

        items: List[PredictionMarketItem] = []
        for event in events:
            if not isinstance(event, dict):
                continue
            if not is_macro_or_politics_event(event):
                continue
            parsed = parse_polymarket_event(event)
            if parsed is not None:
                items.append(parsed)
            if len(items) >= limit:
                break
        return items
    except Exception:
        return []
