# Tarkov Arbitrage (Vendor ↔ Flea)

A small Python CLI that pulls item pricing data from the community Escape From Tarkov API (`https://api.tarkov.dev/graphql`), caches it locally, and prints the best “flips”:

- Vendor → Flea: buy from a trader (`buyFor`) and sell on Flea using a conservative Flea price, minus an estimated listing fee.
- Flea → Vendor: buy from Flea using a conservative Flea price and sell to the best-paying trader (`sellFor`).

It also includes basic denoising filters to reduce junk results caused by thin markets, price spikes, or “money move” listings.

![Screenshot](image.png)

## What it does

- Fetches all items + pricing fields via GraphQL
- Saves API responses to a local JSON cache
- Reuses cached data by default (faster, avoids hammering the API)
- Filters to items where `minLevelForFlea <= 35` (configurable)
- Excludes Flea Market from `buyFor`/`sellFor` “vendor” choices (important: Flea is modeled as a Vendor in this API)
- Uses conservative Flea pricing (`lastLowPrice`, then `low24hPrice`, then `avg24hPrice`)
- Estimates Flea listing fee using `basePrice` vs listing price (Vendor → Flea)
- Prints the top results for each direction

## Requirements

- Python 3.10+ recommended
- `requests`

Install dependencies:

```bash
pip install requests
```

## Files

- `tarkov_arbitrage.py` — main script
- `data/tarkov_items_cache.json` — default cache location (created on first run)

## Usage

Run using cached data if available:

```bash
python tarkov_arbitrage.py
```

Force refresh from the API:

```bash
python tarkov_arbitrage.py --refresh
```

Show more results:

```bash
python tarkov_arbitrage.py --top 50
```

Change Flea level filter (default is 35):

```bash
python tarkov_arbitrage.py --max-flea-level 35
```

Use a different cache file:

```bash
python tarkov_arbitrage.py --cache-file ./tarkov_cache.json
```

## Denoising / “this looks like RMT” protection

The script suppresses nonsense results with a few gates (tunable in code):

- Liquidity gate: requires `lastOfferCount >= min_offers`
- Spread gate: rejects items where `high24hPrice / low24hPrice` is too large
- Skew gate: rejects items where `avg24hPrice / lastLowPrice` is too large
- Conservative Flea price: uses `lastLowPrice` first so outliers don’t dominate
- Flea fee subtraction (Vendor → Flea): estimated listing fee often wipes out extreme over-base listings

Suggested tuning if you still see junk:
- Increase `min_offers` (try 30–80)
- Lower `max_spread` (try ~2.0)
- Lower `max_avg_to_low` (try 1.2–1.4)

## Notes and limitations

This is a market scanner, not a perfect profit calculator.

It does NOT account for:
- Trader loyalty requirements
- Per-reset buy limits / stock shortages
- Barter prerequisites (unless you filter barter offers out)
- Time-to-sell, undercutting, or rapid price movement
- Intel Center / hideout discounts unless you wire the discount into the fee function
- Quantity/stack size effects beyond 1 unit (fee function supports quantity, script typically assumes 1)

Some items (keys, cosmetics, event items) can still behave weirdly even with filters.

## Caching behavior

- By default, the script loads the last cached API response.
- Use `--refresh` to pull new data and overwrite the cache file.
- Cache metadata includes a UTC timestamp (`fetched_at`) so you can see how fresh it is.

## Troubleshooting

### “Flea Market” shows up as a vendor in results
The API represents Flea as a Vendor type, so you must filter it out when choosing best `buyFor`/`sellFor` vendor prices.

### Table output breaks mid-line
Some item names may contain newline characters. Sanitize strings in the printing function (replace newlines with spaces).

### No results
- Loosen denoise gates (`min_offers`, spread, skew)
- Increase `--max-flea-level`
- Try `--refresh` if your cache is old

## Data source

Powered by the community Tarkov GraphQL API:

- https://api.tarkov.dev/