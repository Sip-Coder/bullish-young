#!/usr/bin/env python3
"""Refresh compact Yahoo stats and split-adjusted dividend history by shard."""
import argparse
import datetime as dt
import glob
import json
import math
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import yfinance as yf
except ImportError:
    yf = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
NOW = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
FIELDS = {"marketCap":"market_cap","enterpriseValue":"enterprise_value","trailingPE":"pe",
 "forwardPE":"forward_pe","trailingPegRatio":"peg","priceToSalesTrailing12Months":"ps",
 "priceToBook":"pb","enterpriseToRevenue":"ev_revenue","enterpriseToEbitda":"ev_ebitda",
 "profitMargins":"profit_margin","returnOnAssets":"roa","returnOnEquity":"roe",
 "totalRevenue":"revenue","netIncomeToCommon":"net_income","trailingEps":"eps",
 "totalCash":"total_cash","debtToEquity":"debt_equity_pct","freeCashflow":"levered_fcf",
 "currentPrice":"price","fiftyTwoWeekHigh":"high_52w","fiftyTwoWeekLow":"low_52w",
 "regularMarketVolume":"volume","averageVolume":"average_volume",
 "sector":"sector","industry":"industry","shortName":"name","regularMarketChangePercent":"chg_pct",
 "regularMarketPreviousClose":"prev_close","regularMarketChange":"change"}
FREQUENCIES = [(10, "weekly", 52), (45, "monthly", 12), (120, "quarterly", 4),
               (220, "semiannual", 2), (430, "annual", 1)]


def load(path, default):
    try:
        with open(path, encoding="utf-8") as handle: return json.load(handle)
    except (OSError, ValueError): return default


def finite(value):
    if isinstance(value, float) and not math.isfinite(value): return None
    if isinstance(value, dict): return {key: finite(item) for key, item in value.items()}
    if isinstance(value, list): return [finite(item) for item in value]
    return value


def rounded(value, digits=4):
    try:
        number = float(value)
        return round(number, digits) if math.isfinite(number) else None
    except (TypeError, ValueError): return None


def close_before(closes, when):
    """Last close on/before a UTC date, tolerant of yfinance's timezone index."""
    dates = [stamp.date() if hasattr(stamp, "date") else dt.date.fromisoformat(str(stamp)[:10])
             for stamp in closes.index]
    found = [float(value) for date, value in zip(dates, closes.values) if date <= when]
    return found[-1] if found else (float(closes.iloc[0]) if len(closes) else None)


def derived_market_metrics(closes, info):
    latest = float(closes.iloc[-1]); end = closes.index[-1].date()
    starts = {"perf_1w": end - dt.timedelta(days=7), "perf_1m": end - dt.timedelta(days=30),
              "perf_3m": end - dt.timedelta(days=91), "perf_6m": end - dt.timedelta(days=182),
              "perf_ytd": dt.date(end.year - 1, 12, 31), "perf_1y": end - dt.timedelta(days=365)}
    result = {}
    for key, day in starts.items():
        base = close_before(closes, day)
        result[key] = rounded((latest / base - 1) * 100, 2) if base else None
    avg = rounded(info.get("averageVolume"), 0)
    volume = rounded(info.get("regularMarketVolume"), 0)
    ma50 = rounded(info.get("fiftyDayAverage") or closes.tail(50).mean(), 2)
    ma200 = rounded(info.get("twoHundredDayAverage") or closes.tail(200).mean(), 2)
    result.update({"volume": volume, "average_volume": avg,
                   "relative_volume": rounded(volume / avg, 2) if volume and avg else None,
                   "ma50": ma50, "ma200": ma200,
                   "vs_ma50": rounded((latest / ma50 - 1) * 100, 2) if ma50 else None,
                   "vs_ma200": rounded((latest / ma200 - 1) * 100, 2) if ma200 else None,
                   "cross_status": "golden" if ma50 and ma200 and ma50 >= ma200 else
                                   ("death" if ma50 and ma200 else None)})
    return result


def prior_data():
    stats = {row["ticker"]: row for row in load(os.path.join(DATA, "universe_stats.json"), {}).get("stocks", [])}
    dividends = {}
    for path in glob.glob(os.path.join(DATA, "universe_dividends", "*.json")):
        dividends.update(load(path, {}))
    return stats, dividends


def normalize_series(series):
    rows = []
    if series is None: return rows
    for stamp, amount in series.items():
        value = rounded(amount, 6)
        day = stamp.date().isoformat() if hasattr(stamp, "date") else str(stamp)[:10]
        if day and value is not None and value > 0: rows.append([day, value])
    return sorted(rows)


def frequency(rows):
    recent = rows[-8:]
    if len(recent) < 2: return ("irregular", None)
    dates = [dt.date.fromisoformat(row[0]) for row in recent]
    median = statistics.median((b - a).days for a, b in zip(dates, dates[1:]))
    for maximum, label, count in FREQUENCIES:
        if median <= maximum: return label, count
    return "irregular", None


def increase_streak(rows):
    totals, grouped = {}, {}
    for day, amount in rows:
        year = int(day[:4]); totals[year] = totals.get(year, 0) + amount
        grouped.setdefault(year, []).append(amount)
    expected = frequency(rows)[1]
    comparable = dict(totals)
    # Yahoo occasionally includes a special/duplicate event or shifts one regular
    # payment across Dec/Jan. Keep raw annual sums for display, but normalize that
    # exceptional year to median regular payout × cadence for streak comparison.
    if expected:
        for year, amounts in grouped.items():
            median = statistics.median(amounts)
            outlier = any(value > median * 1.8 for value in amounts)
            if len(amounts) != expected or outlier:
                comparable[year] = median * expected
    last = dt.datetime.now(dt.timezone.utc).year - 1
    if comparable.get(last, 0) <= 0: return 0, {str(y): rounded(v, 4) for y, v in sorted(totals.items())}
    streak, year = 0, last
    while comparable.get(year, 0) > 0 and comparable.get(year - 1, 0) > 0:
        # A tenth of one percent ignores only harmless floating/rounding noise.
        if comparable[year] <= comparable[year - 1] * 1.001:
            # Calendar timing can make annual sums effectively flat even though
            # the regular run-rate rose. Use the last regular payout as a narrow
            # tie-breaker, never to excuse an actual annual cut.
            current_last = statistics.median(grouped[year][-2:])
            prior_last = statistics.median(grouped[year - 1][-2:])
            if comparable[year] < comparable[year - 1] * .999 or current_last <= prior_last * 1.001:
                break
        streak += 1; year -= 1
    return streak, {str(y): rounded(v, 4) for y, v in sorted(totals.items())}


def tag_for(streak, memberships):
    if streak >= 50: return "King"
    if streak >= 25 and "SP500" in memberships: return "Aristocrat"
    if 10 <= streak <= 24: return "Contender"
    return None


def dividend_summary(rows, price, memberships):
    label, count = frequency(rows)
    today = dt.datetime.now(dt.timezone.utc).date()
    cutoff = (today - dt.timedelta(days=365)).isoformat()
    ttm = rounded(sum(amount for day, amount in rows if cutoff < day <= today.isoformat()), 4)
    latest = rows[-1] if rows else None
    forward = rounded(latest[1] * count, 4) if latest and count else None
    streak, annual = increase_streak(rows)
    return {
        "latest_dividend": latest[1] if latest else None,
        "dividend_ex_date": latest[0] if latest else None,
        "dividend_frequency": label if latest else None,
        "ttm_dividend": ttm if latest else None,
        "forward_dividend": forward,
        "dividend_yield": rounded(forward / price * 100, 2) if forward is not None and price else None,
        "ttm_yield": rounded(ttm / price * 100, 2) if latest and price else None,
        "dividend_streak": streak,
        "dividend_tag": tag_for(streak, memberships),
    }, annual



CORE_ETFS = ["VOO", "SPY", "QQQ", "IWM", "DIA", "SCHD", "JEPI", "JEPQ"]
TAG_RANK = {None: 0, "Contender": 1, "Aristocrat": 2, "King": 3}
TAG_YEARS = {"King": 50, "Aristocrat": 25, "Contender": 10}
VERIFIED_KEYS = ("dividend_verified_tag", "dividend_verified_source")


def yahoo_coverage_years(payload, today=None):
    """Years of dividend history Yahoo actually covers, through the last complete year."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    years = [int(y) for y in (payload or {}).get("a", {}) if str(y).isdigit()]
    if not years:
        days = [row[0] for row in (payload or {}).get("d", []) if row]
        years = [int(day[:4]) for day in days if str(day)[:4].isdigit()]
    if not years:
        return 0
    return max(0, (today.year - 1) - min(years) + 1)


def recent_dividend_cut(payload, today=None):
    """True when Yahoo shows a recent dividend cut or suspension that has not been restored.

    Looks at split-adjusted payouts from the last five years. A drop of more than
    15% from one payout to the next counts as a cut unless the latest payout is back
    at or above the pre-drop amount. Special dividends (a payout well above the
    surrounding regular payouts) are ignored so they do not look like cuts.
    """
    today = today or dt.datetime.now(dt.timezone.utc).date()
    rows = [(day, float(amount)) for day, amount in (payload or {}).get("d", []) if amount and amount > 0]
    if not rows:
        return False
    rows.sort()
    last_day = dt.date.fromisoformat(rows[-1][0])
    if (today - last_day).days > 400:
        return True  # payments stopped
    start = (today - dt.timedelta(days=5 * 366)).isoformat()
    window = [row for row in rows if row[0] >= start]
    if len(window) < 2:
        return False
    amounts = [amount for _, amount in window]
    regular = []
    for index, amount in enumerate(amounts):
        neighbors = [amounts[j] for j in (index - 1, index + 1) if 0 <= j < len(amounts)]
        # Only an interior spike above BOTH neighbors is a special dividend. A high
        # payout followed by a much smaller one is a cut, not a special.
        special = len(neighbors) == 2 and all(amount > 1.8 * n for n in neighbors)
        if not special:
            regular.append(amount)
    for index in range(1, len(regular)):
        before, after = regular[index - 1], regular[index]
        if after < before * 0.85 and regular[-1] < before * 0.98:
            return True
    return False


def load_verified_refs(paths):
    """Read local cross-check lists (never committed). Returns {ticker: (tag, source)}."""
    verified = {}
    for path in paths:
        data = load(path, {})
        if not isinstance(data, dict):
            continue
        source = "Sure Dividend" if "suredividend" in os.path.basename(path).lower() else "Dividend Growth Investor"
        for key, value in data.items():
            if not isinstance(value, list):
                continue
            label = key.lower()
            if "king" in label:
                tag = "King"
            elif "aristocrat" in label:
                tag = "Aristocrat"
            elif "contender" in label:
                tag = "Contender"
            else:
                continue
            for ticker in value:
                ticker = str(ticker).strip().upper().replace(".", "-")
                prior = verified.get(ticker)
                if prior is None or TAG_RANK[tag] > TAG_RANK[prior[0]]:
                    verified[ticker] = (tag, source)
                elif TAG_RANK[tag] == TAG_RANK[prior[0]] and source not in prior[1]:
                    verified[ticker] = (tag, prior[1] + " / " + source)
    return verified


def apply_verified_tags(stocks, dividends, verified=None):
    """Let verified lists set a streak tag only where Yahoo's dividend history is too short.

    verified: optional {ticker: (tag, source)} from local reference files. When absent
    (GitHub Actions), the verified tag/source saved on each prior row is reused.
    Yahoo decides recent cuts: a recent unrecovered cut removes the override.
    """
    applied, blocked, kept = [], [], []
    for row in stocks:
        ticker = row.get("ticker")
        if verified is not None and ticker in verified:
            row["dividend_verified_tag"], row["dividend_verified_source"] = verified[ticker]
        tag = row.get("dividend_verified_tag")
        source = row.get("dividend_verified_source") or "Sure Dividend"
        # Start from Yahoo's own tag every time so a removed override falls back cleanly.
        yahoo_tag = row.get("dividend_yahoo_tag", row.get("dividend_tag"))
        if "dividend_yahoo_tag" not in row:
            row["dividend_yahoo_tag"] = row.get("dividend_tag")
        yahoo_tag = row.get("dividend_yahoo_tag")
        row["dividend_tag"] = yahoo_tag
        row.pop("dividend_tag_note", None)
        row.pop("dividend_tag_source", None)
        if not tag:
            continue
        payload = dividends.get(ticker) or {}
        years = yahoo_coverage_years(payload)
        if recent_dividend_cut(payload):
            blocked.append(ticker)
            row["dividend_verified_cut"] = True
            continue
        row.pop("dividend_verified_cut", None)
        truncated = years < TAG_YEARS.get(tag, 0)
        if truncated and TAG_RANK.get(tag, 0) > TAG_RANK.get(yahoo_tag, 0):
            row["dividend_tag"] = tag
            row["dividend_tag_source"] = source
            row["dividend_tag_note"] = f"Dividend {tag} via {source}; Yahoo history covers {years} yrs"
            applied.append(ticker)
        else:
            kept.append(ticker)
    return applied, blocked, kept


def fill_etf_fields(stocks):
    for row in stocks:
        if row.get("ticker") in CORE_ETFS:
            row["memberships"] = sorted(set(row.get("memberships") or []) | {"ETF"})
            if not row.get("sector"):
                row["sector"] = "ETF"

def pull_one(item, old_stats, old_dividends):
    ticker = item["ticker"]
    error = None
    for attempt in range(3):
        try:
            if yf is None: raise RuntimeError("install yfinance")
            tk = yf.Ticker(ticker)
            info = tk.info or {}
            history = tk.history(period="1y", interval="1d", auto_adjust=False)
            if history is None or history.empty: raise RuntimeError("no Yahoo price history")
            closes = history["Close"].dropna()
            if closes.empty: raise RuntimeError("no Yahoo closes")
            row = {"ticker": ticker, "name": info.get("shortName") or item.get("name") or ticker,
                   "memberships": item.get("memberships") or [], "as_of": NOW}
            row.update({dest: finite(info.get(src)) for src, dest in FIELDS.items()})
            row["name"] = row.get("name") or item.get("name") or ticker
            row["sector"] = row.get("sector") or item.get("sector")
            row["price"] = rounded(row.get("price") or closes.iloc[-1], 2)
            row["prev_close"] = rounded(row.get("prev_close") or (closes.iloc[-2] if len(closes) > 1 else None), 2)
            if row.get("change") is None and row["price"] is not None and row["prev_close"]:
                row["change"] = rounded(row["price"] - row["prev_close"], 2)
            if row.get("chg_pct") is None and row.get("change") is not None and row["prev_close"]:
                row["chg_pct"] = rounded(row["change"] / row["prev_close"] * 100, 4)
            debt = row.get("debt_equity_pct")
            row["debt_equity_ratio"] = rounded(debt / 100, 4) if debt is not None else None
            row.update(derived_market_metrics(closes, info))
            dividends = normalize_series(tk.dividends)
            splits = normalize_series(tk.splits)
            summary, annual = dividend_summary(dividends, row["price"], row["memberships"])
            row.update(summary)
            row["dividend_yahoo_tag"] = summary.get("dividend_tag")
            history_payload = {"d": dividends, "s": splits, "a": annual}
            return ticker, finite(row), history_payload, None
        except Exception as exc:
            error = str(exc)
            if attempt < 2: time.sleep(2 ** attempt)
    old = old_stats.get(ticker)
    if old:
        old = {**old, "stale": True}
        for key in VERIFIED_KEYS + ("dividend_yahoo_tag",):
            if key in old_stats.get(ticker, {}):
                old[key] = old_stats[ticker][key]
    return ticker, old, old_dividends.get(ticker), error


def write_stats(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write('{"generated_at":' + json.dumps(NOW) + ',"stocks":[\n')
        for index, row in enumerate(rows):
            handle.write(json.dumps(finite(row), separators=(",", ":"), ensure_ascii=False))
            handle.write(",\n" if index + 1 < len(rows) else "\n")
        handle.write("]}\n")


def shard_mode(args):
    universe = load(os.path.join(DATA, "universe_all.json"), [])
    if args.sample:
        wanted = {value.strip().upper() for value in args.sample.split(",") if value.strip()}
        lookup = {item["ticker"]: item for item in universe}
        universe = [lookup.get(ticker, {"ticker": ticker, "name": ticker, "sector": None, "memberships": []})
                    for ticker in sorted(wanted)]
    else:
        universe = [item for index, item in enumerate(universe) if index % args.shard_count == args.shard_index]
    old_stats, old_dividends = prior_data()
    started = time.time(); results = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(pull_one, item, old_stats, old_dividends) for item in universe]
        for future in as_completed(futures): results.append(future.result())
    results.sort(key=lambda result: result[0])
    payload = {"generated_at": NOW,
               "stocks": [row for _, row, _, _ in results if row],
               "dividends": {ticker: div for ticker, _, div, _ in results if div is not None},
               "failures": {ticker: error for ticker, _, _, error in results if error}}
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, separators=(",", ":"), ensure_ascii=False)
    print(f"shard {args.shard_index}/{args.shard_count}: {len(payload['stocks'])}/{len(universe)} records, "
          f"{len(payload['failures'])} failures, {time.time()-started:.1f}s")


def merge_mode(directory):
    old_stats, old_dividends = prior_data(); stocks = dict(old_stats); dividends = dict(old_dividends)
    failures = {}; files = sorted(glob.glob(os.path.join(directory, "**", "*.json"), recursive=True))
    for path in files:
        payload = load(path, {})
        for row in payload.get("stocks", []): stocks[row["ticker"]] = row
        dividends.update(payload.get("dividends", {})); failures.update(payload.get("failures", {}))
    # Carry verified-list attributions forward from the committed dataset so the
    # nightly job keeps them without the uncommitted reference lists.
    for ticker, row in stocks.items():
        prior = old_stats.get(ticker) or {}
        for key in VERIFIED_KEYS:
            if key in prior and key not in row:
                row[key] = prior[key]
        if "dividend_yahoo_tag" not in row:
            row["dividend_yahoo_tag"] = row.get("dividend_tag")
    rows = sorted(stocks.values(), key=lambda row: row["ticker"])
    fill_etf_fields(rows)
    applied, blocked, kept = apply_verified_tags(rows, dividends)
    print(f"verified dividend tags: {len(applied)} applied, {len(blocked)} blocked by recent Yahoo cuts, "
          f"{len(kept)} left to Yahoo")
    write_stats(os.path.join(DATA, "universe_stats.json"), rows)
    out_dir = os.path.join(DATA, "universe_dividends"); os.makedirs(out_dir, exist_ok=True)
    buckets = {}
    for ticker, value in dividends.items(): buckets.setdefault(ticker[0].lower() if ticker else "_", {})[ticker] = value
    for key, values in buckets.items():
        with open(os.path.join(out_dir, f"{key}.json"), "w", encoding="utf-8") as handle:
            handle.write("{\n")
            keys = sorted(values)
            for index, ticker in enumerate(keys):
                handle.write(json.dumps(ticker) + ":" + json.dumps(values[ticker], separators=(",", ":")))
                handle.write(",\n" if index + 1 < len(keys) else "\n")
            handle.write("}\n")
    print(f"merge: {len(rows)} stats, {len(dividends)} dividend histories, {len(failures)} soft failures from {len(files)} shards")


def apply_verified_mode(paths):
    stats_path = os.path.join(DATA, "universe_stats.json")
    payload = load(stats_path, {})
    _, dividends = prior_data()
    verified = load_verified_refs(paths) if paths else None
    rows = payload.get("stocks", [])
    fill_etf_fields(rows)
    applied, blocked, kept = apply_verified_tags(rows, dividends, verified)
    write_stats(stats_path, rows)
    print(f"verified dividend tags: {len(applied)} applied, {len(blocked)} blocked by recent Yahoo cuts, "
          f"{len(kept)} left to Yahoo")
    print("applied:", ", ".join(applied))
    print("blocked:", ", ".join(blocked))
    print("left to Yahoo:", ", ".join(kept))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--shard-count", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", default=os.path.join(ROOT, ".tmp", "universe-shard.json"))
    parser.add_argument("--sample", help="comma-separated tickers")
    parser.add_argument("--merge-dir")
    parser.add_argument("--apply-verified", nargs="*", metavar="REF_JSON",
                        help="seed/refresh verified dividend tags from local reference lists, then exit")
    args = parser.parse_args()
    if args.apply_verified is not None:
        apply_verified_mode(args.apply_verified)
    elif args.merge_dir: merge_mode(args.merge_dir)
    else: shard_mode(args)


if __name__ == "__main__":
    main()
