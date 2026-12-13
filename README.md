# Bullish Young

Static stock-research site for long-term AI equity investing. It uses plain HTML, CSS, and JavaScript and is designed for GitHub Pages.

## Data refresh

`scripts/refresh.py` uses yfinance to refresh Yahoo Finance statistics, two years of daily OHLCV history, and the AI basket. GitHub Actions runs it hourly. Failed tickers retain their prior record and history.

`scripts/build_universe.py` builds the broad universe from the S&P 500 Wikipedia table and the current iShares IWB/IWM holdings CSVs. These public lists determine membership only. `.github/workflows/nightly-universe.yml` then refreshes Yahoo statistics, split-adjusted dividend history, and splits in eight shards. Partial Yahoo failures retain the prior ticker record and do not fail the whole refresh.

Dividend increase streaks compare split-adjusted Yahoo dividend totals for complete calendar years, ending with the last complete year. A year normally counts when its total exceeds the prior year's total by more than 0.1%; the current partial year is excluded. When Yahoo contains an obvious payout outlier or one payment crosses a December/January boundary, that exceptional year's comparison value is normalized to its median regular payout times the inferred cadence; a near-equal total may use a higher year-end regular payout as a tie-breaker. Raw annual sums remain displayed. King means 50+ years, Aristocrat means an S&P 500 member with 25+ years, and Contender means 10–24 years. Yahoo's available history and corporate events can shorten or distort streaks; special dividends, spin-offs, ADR schedules, and payout timing changes are not always distinguishable.

To add a stock to the Portfolio watchlist (and the Map, Screener, and stock pages), add its ticker to `data/watchlist.json`; the hourly refresh picks it up automatically.

The Markets tab (QYLD and ES=F, including QYLD adjusted close) is refreshed hourly into `data/markets.json` and is not added to the Map or Screener.

Run manually with:

```sh
python scripts/refresh.py
```

Broad universe and a local sample refresh:

```sh
python scripts/build_universe.py
python scripts/refresh_universe.py --sample KO,PG,JNJ,NVDA,MMM,LOW,ABBV,O,BRK-B --output .tmp/sample.json
python scripts/refresh_universe.py --merge-dir .tmp
```

The original Map QYLD and Screener QYLD pages continue to use only the core hourly set. Separate Map Market and Screener Market pages use compact nightly universe stats; the market map defaults to the S&P 500 and the market screener paginates 100 rows at a time.

## Local preview

```sh
python3 -m http.server
```

Open `http://localhost:8000/`.
