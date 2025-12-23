#!/usr/bin/env python3
"""
Find best EFT flips using https://api.tarkov.dev/graphql:
1) Vendor -> Flea (buyFor -> avg24hPrice)
2) Flea -> Vendor (avg24hPrice -> sellFor)

Notes:
- Uses priceRUB for apples-to-apples comparisons.
- Does NOT account for flea fees, trader limits, loyalty levels, barters, or quest locks.
"""

from __future__ import annotations

import argparse
import json
import os
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests


API_URL = "https://api.tarkov.dev/graphql"


ITEMS_QUERY = """
query ItemsForArb {
  items {
    id
    name
    shortName

    basePrice
    avg24hPrice
    lastLowPrice
    low24hPrice
    high24hPrice
    lastOfferCount
    minLevelForFlea

    historicalPrices {
      price
      priceMin
      offerCount
      offerCountMin
      timestamp
    }

    buyFor {
      price
      currency
      priceRUB
      currencyItem { id name shortName }
      vendor { name normalizedName }
    }

    sellFor {
      price
      currency
      priceRUB
      vendor { name normalizedName }
    }
  }
}
"""

@dataclass(frozen=True)
class PricePoint:
    vendor_name: str
    vendor_norm: str
    price_rub: int
    currency: str
    price: int
    is_barter: bool  # True if currencyItem present

@dataclass(frozen=True)
class FlipRow:
    item_id: str
    item_name: str
    item_short: str
    flea_level: int
    buy_from: str
    buy_price_rub: int
    sell_to: str
    sell_price_rub: int
    profit_rub: int
    profit_pct: float

FLEA_VENDOR_NORMALIZED = {
    "flea-market", "flea_market", "flea"
}

def is_flea_vendor(vendor_name: str, vendor_norm: str) -> bool:
    vn = (vendor_name or "").strip().lower()
    vnorm = (vendor_norm or "").strip().lower()
    if vnorm in FLEA_VENDOR_NORMALIZED:
        return True
    return "flea" in vn  # catches "Flea Market" even if normalizedName differs

def flea_conservative_price(it: dict) -> int:
    for k in ("lastLowPrice", "low24hPrice", "avg24hPrice"):
        v = it.get(k)
        if isinstance(v, int) and v > 0:
            return v
    return 0

def flea_fee_rub(base_price: int, listing_price: int, quantity: int = 1, intel_center_discount: float = 0.0) -> int:
    # intel_center_discount: 0.30 means 30% reduced fee (optional)
    if base_price <= 0 or listing_price <= 0 or quantity <= 0:
        return 0

    VO = base_price  # base price per wiki
    VR = listing_price
    Ti = 0.03
    Tr = 0.03
    Q = quantity

    # PO = log10(VO/VR), PR = log10(VR/VO), with the 1.08 exponent depending on direction
    if VR < VO:
        PO = math.log10(VO / VR) ** 1.08
        PR = math.log10(VR / VO)
    elif VR > VO:
        PO = math.log10(VO / VR)
        PR = math.log10(VR / VO) ** 1.08
    else:
        PO = 0.0
        PR = 0.0

    fee = (VO * Ti * (4 ** PO) * Q) + (VR * Tr * (4 ** PR) * Q)
    fee *= (1.0 - max(0.0, min(0.95, intel_center_discount)))  # clamp for sanity
    return int(round(fee))

def post_graphql(query: str, timeout_s: int = 45) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    r = requests.post(API_URL, headers=headers, json={"query": query}, timeout=timeout_s)
    r.raise_for_status()
    payload = r.json()
    if "errors" in payload:
        raise RuntimeError(f"GraphQL errors: {payload['errors']}")
    return payload


def load_cache(path: str) -> Optional[Dict[str, Any]]:
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_cache(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def fetch_items(refresh: bool, cache_path: str) -> Tuple[List[Dict[str, Any]], str]:
    """
    Returns (items, source_string).
    """
    if not refresh:
        cached = load_cache(cache_path)
        if cached and "data" in cached and "items" in cached["data"]:
            fetched_at = cached.get("fetched_at", "unknown time")
            return cached["data"]["items"], f"cache ({cache_path}, fetched_at={fetched_at})"

    payload = post_graphql(ITEMS_QUERY)
    wrapped = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "data": payload["data"],
    }
    save_cache(cache_path, wrapped)
    return payload["data"]["items"], f"api ({API_URL})"


def to_pricepoints(raw_prices: Any) -> List[PricePoint]:
    out: List[PricePoint] = []
    if not isinstance(raw_prices, list):
        return out
    for p in raw_prices:
        if not isinstance(p, dict):
            continue
        vendor = p.get("vendor") or {}
        vname = vendor.get("name") or "UNKNOWN"
        vnorm = vendor.get("normalizedName") or ""
        price_rub = p.get("priceRUB")
        price = p.get("price")
        currency = p.get("currency") or ""
        is_barter = p.get("currencyItem") is not None

        if isinstance(price_rub, int) and price_rub > 0 and isinstance(price, int):
            out.append(
                PricePoint(
                    vendor_name=vname,
                    vendor_norm=vnorm,
                    price_rub=price_rub,
                    currency=currency,
                    price=price,
                    is_barter=is_barter,
                )
            )
    return out


def best_vendor_buy(buy_for: Any, *, cash_only: bool = True) -> Optional[PricePoint]:
    pts = to_pricepoints(buy_for)
    if not pts:
        return None

    pts = [
        p for p in pts
        if not is_flea_vendor(p.vendor_name, p.vendor_norm)
        and (not cash_only or not p.is_barter)
    ]
    if not pts:
        return None

    return min(pts, key=lambda x: x.price_rub)

def best_vendor_sell(sell_for: Any) -> Optional[PricePoint]:
    pts = to_pricepoints(sell_for)
    if not pts:
        return None

    pts = [p for p in pts if not is_flea_vendor(p.vendor_name, p.vendor_norm)]
    if not pts:
        return None

    return max(pts, key=lambda x: x.price_rub)


def safe_int(x: Any, default: int = 0) -> int:
    return x if isinstance(x, int) else default

def compute_vendor_to_flea(items, max_flea_level: int,
                          min_offers: int = 20,
                          max_spread: float = 2.5,
                          max_avg_to_low: float = 1.5) -> list[FlipRow]:
    rows = []
    for it in items:
        flea_level = safe_int(it.get("minLevelForFlea"), default=10**9)
        if flea_level > max_flea_level:
            continue

        # liquidity gate
        loc = safe_int(it.get("lastOfferCount"), default=0)
        if loc < min_offers:
            continue

        low24 = safe_int(it.get("low24hPrice"), default=0)
        high24 = safe_int(it.get("high24hPrice"), default=0)
        last_low = safe_int(it.get("lastLowPrice"), default=0)
        avg24 = safe_int(it.get("avg24hPrice"), default=0)

        # spread gate
        if low24 > 0 and high24 > 0:
            if (high24 / low24) > max_spread:
                continue

        # skew gate
        if last_low > 0 and avg24 > 0:
            if (avg24 / last_low) > max_avg_to_low:
                continue

        sell_price = flea_conservative_price(it)
        if sell_price <= 0:
            continue

        buy = best_vendor_buy(it.get("buyFor"))
        if not buy:
            continue

        # OPTIONAL: cash-only vendor buys (skip barter)
        # if the chosen buy has a currencyItem, it's barter-like. You can exclude it.
        # (requires you to tweak best_vendor_buy to carry currencyItem info)

        fee = flea_fee_rub(safe_int(it.get("basePrice"), 0), sell_price)
        profit = sell_price - fee - buy.price_rub
        if profit <= 0:
            continue

        pct = (profit / buy.price_rub) * 100.0 if buy.price_rub > 0 else 0.0
        rows.append(FlipRow(
            item_id=str(it.get("id", "")),
            item_name=str(it.get("name", "")),
            item_short=str(it.get("shortName", "")),
            flea_level=flea_level,
            buy_from=buy.vendor_name,
            buy_price_rub=buy.price_rub,
            sell_to="Flea (conservative)",
            sell_price_rub=sell_price,
            profit_rub=profit,
            profit_pct=pct,
        ))

    rows.sort(key=lambda r: r.profit_rub, reverse=True)
    return rows


def compute_flea_to_vendor(items: List[Dict[str, Any]], max_flea_level: int,
                          min_offers: int = 20,
                          max_spread: float = 2.5,
                          max_avg_to_low: float = 1.5) -> List[FlipRow]:
    rows: List[FlipRow] = []
    for it in items:
        flea_level = safe_int(it.get("minLevelForFlea"), default=10**9)
        if flea_level > max_flea_level:
            continue

        loc = safe_int(it.get("lastOfferCount"), default=0)
        if loc < min_offers:
            continue

        low24 = safe_int(it.get("low24hPrice"), default=0)
        high24 = safe_int(it.get("high24hPrice"), default=0)
        last_low = safe_int(it.get("lastLowPrice"), default=0)
        avg24 = safe_int(it.get("avg24hPrice"), default=0)

        if low24 > 0 and high24 > 0 and (high24 / low24) > max_spread:
            continue

        if last_low > 0 and avg24 > 0 and (avg24 / last_low) > max_avg_to_low:
            continue

        flea_buy = flea_conservative_price(it)
        if flea_buy <= 0:
            continue

        sell = best_vendor_sell(it.get("sellFor"))
        if not sell:
            continue

        profit = sell.price_rub - flea_buy
        if profit <= 0:
            continue

        pct = (profit / flea_buy) * 100.0 if flea_buy > 0 else 0.0
        rows.append(
            FlipRow(
                item_id=str(it.get("id", "")),
                item_name=str(it.get("name", "")),
                item_short=str(it.get("shortName", "")),
                flea_level=flea_level,
                buy_from="Flea (conservative)",
                buy_price_rub=flea_buy,
                sell_to=sell.vendor_name,
                sell_price_rub=sell.price_rub,
                profit_rub=profit,
                profit_pct=pct,
            )
        )

    rows.sort(key=lambda r: r.profit_rub, reverse=True)
    return rows


def fmt_rub(x: int) -> str:
    return f"{x:,} ₽"


def clean_text(s: str) -> str:
    return " ".join((s or "").split())


def print_table(title: str, rows: List[FlipRow], top_n: int) -> None:
    print("\n" + title)
    print("=" * len(title))
    if not rows:
        print("No profitable results found with the current filters.")
        return

    head = f"{'Profit':>12}  {'Profit%':>8}  {'Buy':>14}  {'Sell':>14}  {'FleaLv':>6}  Item"
    print(head)
    print("-" * len(head))

    for r in rows[:top_n]:
        item_label = f"{clean_text(r.item_name)} ({clean_text(r.item_short)})"
        print(
            f"{fmt_rub(r.profit_rub):>12}  {r.profit_pct:>7.1f}%  "
            f"{fmt_rub(r.buy_price_rub):>14}  {fmt_rub(r.sell_price_rub):>14}  "
            f"{r.flea_level:>6}  {item_label} | buy:{r.buy_from} -> sell:{r.sell_to}"
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache-file", default="data/tarkov_items_cache.json", help="Where to store cached API response")
    ap.add_argument("--refresh", action="store_true", help="Fetch fresh data from API (ignore cache)")
    ap.add_argument("--max-flea-level", type=int, default=35, help="Keep items with minLevelForFlea <= this")
    ap.add_argument("--top", type=int, default=25, help="How many results to show per section")
    args = ap.parse_args()

    items, source = fetch_items(refresh=args.refresh, cache_path=args.cache_file)
    print(f"Loaded {len(items)} items from {source}")

    v2f = compute_vendor_to_flea(items, max_flea_level=args.max_flea_level)
    f2v = compute_flea_to_vendor(items, max_flea_level=args.max_flea_level)

    print_table("Best Vendor -> Flea flips", v2f, top_n=args.top)
    print_table("Best Flea -> Vendor flips", f2v, top_n=args.top)


if __name__ == "__main__":
    main()
