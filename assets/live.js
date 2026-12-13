(() => {
  "use strict";
  const base = (ticker) => `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(ticker)}?range=10y&interval=1d&events=div%2Csplits`;
  const proxy = (url) => `https://api.allorigins.win/raw?url=${encodeURIComponent(url)}`;
  async function request(ticker) {
    let key = `by-live-v1:${ticker}`;
    try {
      let cached = JSON.parse(sessionStorage.getItem(key) || "null");
      if (cached && Date.now() - cached.saved < 30 * 60 * 1000) return cached.value;
    } catch (_) {}
    let error;
    for (let url of [base(ticker), proxy(base(ticker))]) {
      try {
        let response = await fetch(url, { cache: "no-cache", signal: AbortSignal.timeout(7000) });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        let payload = await response.json(), value = parse(ticker, payload);
        try { sessionStorage.setItem(key, JSON.stringify({ saved: Date.now(), value })); } catch (_) {}
        return value;
      } catch (exc) { error = exc; }
    }
    throw new Error(`Yahoo chart data is temporarily unavailable (${error?.message || "request failed"}).`);
  }
  function parse(ticker, payload) {
    let result = payload?.chart?.result?.[0];
    if (!result) throw new Error(payload?.chart?.error?.description || "No Yahoo result");
    let quote = result.indicators?.quote?.[0] || {}, adj = result.indicators?.adjclose?.[0]?.adjclose || [];
    let daily = (result.timestamp || []).map((stamp, index) => {
      let values = [quote.open?.[index], quote.high?.[index], quote.low?.[index], quote.close?.[index]];
      if (values.some((value) => value == null || !Number.isFinite(+value))) return null;
      return { time: new Date(stamp * 1000).toISOString().slice(0, 10), open: +values[0].toFixed(4),
        high: +values[1].toFixed(4), low: +values[2].toFixed(4), close: +values[3].toFixed(4),
        adjclose: adj[index] == null ? undefined : +adj[index].toFixed(4), volume: quote.volume?.[index] || 0 };
    }).filter(Boolean);
    if (!daily.length) throw new Error("Yahoo returned no daily bars");
    let meta = result.meta || {}, price = meta.regularMarketPrice ?? daily.at(-1).close;
    let previous = meta.chartPreviousClose ?? meta.previousClose ?? daily.at(-2)?.close;
    let dividends = Object.values(result.events?.dividends || {}).map((row) => ({
      ex_date: new Date((row.date || row.amountDate) * 1000).toISOString().slice(0, 10),
      amount: +row.amount, amount_adj: +row.amount,
    })).filter((row) => row.ex_date && Number.isFinite(row.amount)).sort((a, b) => a.ex_date.localeCompare(b.ex_date));
    return { daily, dividends, stock: { ticker, name: meta.longName || meta.shortName || ticker,
      price, prev_close: previous, change: previous ? price - previous : null,
      chg_pct: previous ? (price / previous - 1) * 100 : null, sector: null, industry: meta.exchangeName || null,
      high_52w: meta.fiftyTwoWeekHigh, low_52w: meta.fiftyTwoWeekLow, live: true } };
  }
  window.BYLive = { load: request };
})();
