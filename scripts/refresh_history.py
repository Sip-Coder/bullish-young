#!/usr/bin/env python3
"""Prebuild compact daily Yahoo chart JSON for the full market universe.

Writes data/history/<TICKER>.json (array of {time, open, high, low, close, volume})
for every ticker in the market universe, the core QYLD set, and the core ETFs,
using batched yfinance.download() calls. Core QYLD files keep the pretty
indent=1 layout that scripts/refresh.py writes, so the hourly refresh and this
job do not churn each other's formatting. All other files use one compact bar
per line.

Tickers: data/universe_all.json + data/universe_stats.json + existing core files
+ CORE_ETFS. Yahoo (yfinance) is the only data source.
"""
import argparse
import glob
import json
import math
import os
import time

import pandas as pd
import yfinance as yf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
HISTORY = os.path.join(DATA, "history")
CORE_ETFS = ["VOO", "SPY", "QQQ", "IWM", "DIA", "SCHD", "JEPI", "JEPQ"]


def load(path, default):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def all_tickers():
    tickers = {row["ticker"] for row in load(os.path.join(DATA, "universe_all.json"), []) if row.get("ticker")}
    tickers |= {row["ticker"] for row in load(os.path.join(DATA, "universe_stats.json"), {}).get("stocks", []) if row.get("ticker")}
    tickers |= {row["ticker"] for row in load(os.path.join(DATA, "stats.json"), {}).get("stocks", []) if row.get("ticker")}
    tickers |= set(CORE_ETFS)
    return sorted(tickers)


def core_tickers():
    return {row["ticker"] for row in load(os.path.join(DATA, "stats.json"), {}).get("stocks", []) if row.get("ticker")}


def num(value, digits=2):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return round(value, digits) if math.isfinite(value) else None


def rows_for(frame, years):
    if frame is None or frame.empty or "Close" not in frame:
        return []
    frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
    if frame.empty:
        return []
    last = frame.index[-1]
    cutoff = last - pd.DateOffset(years=years)
    frame = frame[frame.index > cutoff]
    rows = []
    for stamp, row in frame.iterrows():
        volume = row.get("Volume")
        rows.append({"time": str(stamp.date()), "open": num(row["Open"]), "high": num(row["High"]),
                     "low": num(row["Low"]), "close": num(row["Close"]),
                     "volume": int(volume) if volume is not None and pd.notna(volume) else 0})
    return rows


def write_rows(ticker, rows, core):
    path = os.path.join(HISTORY, f"{ticker}.json")
    with open(path, "w", encoding="utf-8") as handle:
        if core:
            json.dump(rows, handle, indent=1, allow_nan=False)
        else:
            handle.write("[\n" + ",\n".join(json.dumps(row, separators=(",", ":"), allow_nan=False) for row in rows) + "\n]")
        handle.write("\n")


def download(chunk, period):
    for attempt in range(3):
        try:
            return yf.download(chunk, period=period, interval="1d", auto_adjust=False,
                               group_by="ticker", progress=False, threads=True)
        except Exception as exc:  # network hiccup; retry
            print(f"download error ({exc}); retry {attempt + 1}")
            time.sleep(3 * (attempt + 1))
    return None


def frame_for(data, ticker, chunk):
    if data is None:
        return None
    if isinstance(data.columns, pd.MultiIndex):
        return data[ticker] if ticker in data.columns.get_level_values(0) else None
    return data if len(chunk) == 1 else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--years", type=int, default=2, help="daily history window in years")
    parser.add_argument("--batch", type=int, default=150)
    parser.add_argument("--sample", help="comma-separated tickers (testing)")
    args = parser.parse_args()
    os.makedirs(HISTORY, exist_ok=True)
    tickers = all_tickers()
    if args.sample:
        wanted = {t.strip().upper() for t in args.sample.split(",") if t.strip()}
        tickers = [t for t in tickers if t in wanted] or sorted(wanted)
    core = core_tickers()
    period = f"{args.years}y"
    started = time.time()
    written, missing = 0, []
    for start in range(0, len(tickers), args.batch):
        chunk = tickers[start:start + args.batch]
        data = download(chunk, period)
        for ticker in chunk:
            rows = rows_for(frame_for(data, ticker, chunk), args.years)
            if not rows:
                try:
                    rows = rows_for(yf.Ticker(ticker).history(period=period, interval="1d", auto_adjust=False), args.years)
                except Exception:
                    rows = []
            if not rows:
                # Keep the previous file (if any) rather than deleting a chart.
                missing.append(ticker)
                continue
            write_rows(ticker, rows, ticker in core)
            written += 1
        print(f"history: {min(start + args.batch, len(tickers))}/{len(tickers)}", flush=True)
    total = len(glob.glob(os.path.join(HISTORY, "*.json")))
    print(f"history files written: {written}/{len(tickers)}; files on disk: {total}; "
          f"no Yahoo bars: {missing}; {time.time() - started:.0f}s")


if __name__ == "__main__":
    main()
