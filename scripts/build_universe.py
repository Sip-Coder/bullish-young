#!/usr/bin/env python3
"""Build the broad stock universe from public constituent lists.

Price and fundamental data are deliberately not read here.  On a source error,
that source's prior memberships remain in data/universe_all.json.
"""
import csv
import io
import json
import os
import urllib.request

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "universe_all.json")
UA = "Mozilla/5.0 (compatible; BullishYoung/1.0)"
CORE_ETFS = {"VOO": "Vanguard S&P 500 ETF", "SPY": "State Street SPDR S&P 500 ETF Trust",
             "QQQ": "Invesco QQQ Trust", "IWM": "iShares Russell 2000 ETF",
             "DIA": "State Street SPDR Dow Jones Industrial Average ETF Trust",
             "SCHD": "Schwab U.S. Dividend Equity ETF", "JEPI": "JPMorgan Equity Premium Income ETF",
             "JEPQ": "JPMorgan Nasdaq Equity Premium Income ETF"}
SOURCES = {
    "R1000": "https://www.ishares.com/us/products/239707/ishares-russell-1000-etf/latest-holdings.csv",
    "R2000": "https://www.ishares.com/us/products/239710/ishares-russell-2000-etf/latest-holdings.csv",
}
SP500 = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
NDX = "https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies"
DOW = "https://en.wikipedia.org/wiki/List_of_Dow_Jones_Industrial_Average_companies"


def yahoo_ticker(value):
    return str(value).strip().upper().replace(".", "-").replace(" ", "-")


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/csv,text/html,*/*"})
    with urllib.request.urlopen(req, timeout=45) as response:
        return response.read()


def load_previous():
    try:
        with open(OUT, encoding="utf-8") as handle:
            rows = json.load(handle)
        return {row["ticker"]: row for row in rows if row.get("ticker")}
    except (OSError, ValueError):
        return {}


def sp500_rows():
    tables = pd.read_html(io.BytesIO(get(SP500)))
    table = next(frame for frame in tables if "Symbol" in frame.columns and "Security" in frame.columns)
    return [{"ticker": yahoo_ticker(row.Symbol), "name": str(row.Security).strip(),
             "sector": str(row["GICS Sector"]).strip()} for _, row in table.iterrows()]


def wikipedia_rows(url, ticker_names, name_names, sector_names):
    tables = pd.read_html(io.BytesIO(get(url)))
    for table in tables:
        columns = {str(column).strip(): column for column in table.columns}
        ticker_col = next((columns[name] for name in ticker_names if name in columns), None)
        name_col = next((columns[name] for name in name_names if name in columns), None)
        if ticker_col is None or name_col is None or len(table) < 20:
            continue
        sector_col = next((columns[name] for name in sector_names if name in columns), None)
        return [{"ticker": yahoo_ticker(row[ticker_col]), "name": str(row[name_col]).strip(),
                 "sector": str(row[sector_col]).strip() if sector_col is not None else None}
                for _, row in table.iterrows()]
    raise RuntimeError("constituents table not found")


def ndx_rows():
    return wikipedia_rows(NDX, ("Ticker", "Symbol"), ("Company", "Security"),
                          ("GICS Sector", "Sector"))


def dow_rows():
    return wikipedia_rows(DOW, ("Symbol", "Ticker"), ("Company", "Security"),
                          ("Industry", "Sector"))


def ishares_rows(url):
    text = get(url).decode("utf-8-sig", "replace")
    lines = text.splitlines()
    header = next(i for i, line in enumerate(lines) if line.startswith("Ticker,"))
    rows = []
    for row in csv.DictReader(lines[header:]):
        ticker = yahoo_ticker(row.get("Ticker", ""))
        asset = (row.get("Asset Class") or "").lower()
        exchange = (row.get("Exchange") or "").upper()
        if not ticker or ticker in ("-", "CASH") or "equity" not in asset or "NO MARKET" in exchange:
            continue
        rows.append({"ticker": ticker, "name": (row.get("Name") or ticker).strip(),
                     "sector": (row.get("Sector") or "").strip() or None})
    if len(rows) < 500:
        raise RuntimeError(f"unexpected iShares row count: {len(rows)}")
    return rows


def apply_source(items, membership, rows):
    for item in items.values():
        item["memberships"] = [value for value in item.get("memberships", []) if value != membership]
    for row in rows:
        ticker = row["ticker"]
        item = items.setdefault(ticker, {"ticker": ticker, "name": row.get("name") or ticker,
                                         "sector": row.get("sector"), "memberships": []})
        if row.get("name"): item["name"] = row["name"]
        if row.get("sector"): item["sector"] = row["sector"]
        if membership not in item["memberships"]: item["memberships"].append(membership)


def main():
    items = load_previous()
    fetched = {}
    jobs = [("SP500", sp500_rows), ("NDX", ndx_rows), ("DOW", dow_rows)]
    jobs += [(key, lambda url=url: ishares_rows(url)) for key, url in SOURCES.items()]
    for membership, loader in jobs:
        try:
            rows = loader()
            apply_source(items, membership, rows)
            fetched[membership] = len(rows)
        except Exception as exc:
            print(f"{membership} failed; retaining previous membership: {exc}")
    rows = []
    order = {"SP500": 0, "NDX": 1, "DOW": 2, "R1000": 3, "R2000": 4}
    for item in items.values():
        memberships = sorted(set(item.get("memberships") or []), key=lambda value: order.get(value, 9))
        if memberships:
            rows.append({"ticker": item["ticker"], "name": item.get("name") or item["ticker"],
                         "sector": item.get("sector") or None, "memberships": memberships})
    # Core ETFs are a fixed safeguard so they search and chart without a live lookup.
    for ticker, name in CORE_ETFS.items():
        existing = next((row for row in rows if row["ticker"] == ticker), None)
        if existing:
            if "ETF" not in existing["memberships"]:
                existing["memberships"].append("ETF")
        else:
            rows.append({"ticker": ticker, "name": name, "sector": "ETF", "memberships": ["ETF"]})
    rows.sort(key=lambda item: item["ticker"])
    if not rows:
        raise SystemExit("no universe sources and no previous universe; refusing to write")
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, separators=(",", ":"), ensure_ascii=False)
        handle.write("\n")
    print(f"universe: {len(rows)} unique tickers; fetched {fetched}; wrote {OUT}")


if __name__ == "__main__":
    main()
