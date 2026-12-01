"""Morning USD news report for NQ traders, sent to Telegram.

python news_report.py          fetch Forex Factory, send to Telegram
python news_report.py --dry    fetch and print only
python news_report.py --test   self-check with sample data
"""
import json, os, re, sys, urllib.parse, urllib.request
from datetime import date, datetime
from zoneinfo import ZoneInfo

FEED = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
TZ = ZoneInfo("Europe/Skopje")

# (title contains, kind, size of a real surprise). First match wins, so specific names come first.
# kind: 1 inflation, 2 jobs, 3 unemployment/claims (higher = weaker), 4 growth, 5 sentiment
RULES = [
    ("Inflation Expectations", 1, 0.2),
    ("ISM Manufacturing Prices", 1, 2.0),
    ("ISM Services Prices", 1, 2.0),
    ("Average Hourly Earnings", 1, 0.1),
    ("PCE", 1, 0.1),
    ("CPI", 1, 0.1),
    ("PPI", 1, 0.2),
    ("Federal Funds Rate", 1, 0.25),
    ("ADP", 2, 40),
    ("Non-Farm Employment Change", 2, 50),
    ("JOLTS", 2, 0.3),
    ("Unemployment Claims", 3, 15),
    ("Unemployment Rate", 3, 0.1),
    ("ISM", 4, 1.5),
    ("Flash", 4, 1.5),
    ("Empire State", 4, 5),
    ("Philly Fed", 4, 5),
    ("Retail Sales", 4, 0.3),
    ("GDP", 4, 0.4),
    ("Durable Goods", 4, 1.0),
    ("Consumer Sentiment", 5, 2.0),
    ("Consumer Confidence", 5, 3.0),
]
USD_EFF = {1: 1, 2: 1, 3: -1, 4: 1, 5: 0}          # effect when the number is HIGHER
NQ_EFF = {1: -1, 2: -1, 3: 1, 4: -0.5, 5: 0.5}
HIGH = {1: "more inflation → Fed keeps rates high", 2: "strong jobs → Fed keeps rates high",
        3: "weaker jobs → rate cuts more likely", 4: "strong economy → rates may stay high",
        5: "consumers more confident → risk-on"}
LOW = {1: "less inflation → rate cuts more likely", 2: "weaker jobs → rate cuts more likely",
       3: "stronger jobs → Fed keeps rates high", 4: "weaker economy → rate cuts more likely",
       5: "consumers more worried → risk-off"}


def num(s):
    m = re.search(r"-?\d+(\.\d+)?", s or "")
    return float(m.group()) if m else None


def unit(s):
    m = re.search(r"[KMB%]", s or "")
    return m.group() if m else ""


def arrow(x):
    if x > 0.6: return "▲ up"
    if x > 0: return "▲ slightly up"
    if x < -0.6: return "▼ down"
    if x < 0: return "▼ slightly down"
    return "◆ flat/mixed"


def local(ev):
    return datetime.fromisoformat(ev["date"]).astimezone(TZ)


def read(ev):
    """Lines of text for one event, plus its NQ score if it comes in as forecast."""
    fc_s, pv_s = ev.get("forecast", ""), ev.get("previous", "")
    dot = "🔴" if ev["impact"] == "High" else "🟠"
    head = f"{dot} {local(ev):%H:%M}  {ev['title']}\n   Forecast {fc_s or '—'} | Previous {pv_s or '—'}"
    r = next(((k, b) for key, k, b in RULES if key in ev["title"]), None)
    fc, pv = num(fc_s), num(pv_s)
    if not r or fc is None or pv is None:
        return [head, "   No forecast to read → just expect volatility at this time."], 0.0

    k, big = r
    u = unit(fc_s or pv_s)
    d = fc - pv
    lvl = 0 if abs(d) <= big * 0.5 + 1e-9 else 1 if abs(d) < big * 1.5 else 2
    dirn = 0 if lvl == 0 else (1 if d > 0 else -1)
    nq, usd = dirn * NQ_EFF[k], dirn * USD_EFF[k]

    if lvl == 0:
        exp = "   If as forecast: ≈ previous, no surprise → NQ ◆ flat/mixed"
    else:
        why = HIGH[k] if d > 0 else LOW[k]
        exp = f"   If as forecast: {'higher' if d > 0 else 'lower'} than before, {why} → USD {arrow(usd)}, NQ {arrow(nq)}"
    hi_note = " (very high = recession fear, NQ can drop too)" if k == 3 else ""
    lo_note = " (very weak = recession fear, NQ can drop too)" if k == 2 else ""
    lines = [head, exp,
             f"   Above {fc + big * 0.5:g}{u}: {HIGH[k]} → NQ {arrow(NQ_EFF[k])}{hi_note}",
             f"   Below {fc - big * 0.5:g}{u}: {LOW[k]} → NQ {arrow(-NQ_EFF[k])}{lo_note}"]
    weight = 2 if ev["impact"] == "High" else 1
    return lines, nq * lvl * weight


def report(events, day):
    todays = sorted((e for e in events if e["country"] == "USD" and e["impact"] in ("High", "Medium")
                     and local(e).date() == day), key=local)
    title = f"📅 USD news for {day:%a %d %b} (Skopje time)"
    if not todays:
        return f"{title}\nNo red or orange USD news today. Trade your chart bias."
    out, total = [title, ""], 0.0
    for e in todays:
        lines, score = read(e)
        out += lines + [""]
        total += score
    lean = "BULLISH" if total > 0.5 else "BEARISH" if total < -0.5 else "NEUTRAL"
    out += [f"📊 If everything comes as forecast, NQ lean: {lean}",
            "Compare it with your bias. Don't trade the spike: wait for the news candle to close, "
            "then follow structure (sweep → BOS → FVG)."]
    return "\n".join(out)


def send(text):
    data = urllib.parse.urlencode({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage", data, timeout=20)


def test():
    ev = lambda d, t, imp, f, p, c="USD": {"title": t, "country": c, "date": d, "impact": imp, "forecast": f, "previous": p}
    sample = [
        ev("2026-12-01T10:00:00-05:00", "ISM Manufacturing PMI", "Medium", "55.0", "55.5"),
        ev("2026-12-01T10:00:00-05:00", "JOLTS Job Openings", "Medium", "7.44M", "7.52M"),
        ev("2026-12-01T10:00:00-05:00", "Construction Spending m/m", "Low", "0.7%", "-1.9%"),
        ev("2026-12-01T04:00:00-05:00", "German Unemployment Change", "High", "10K", "5K", "EUR"),
        ev("2026-12-04T08:30:00-05:00", "Average Hourly Earnings m/m", "High", "0.3%", "0.4%"),
        ev("2026-12-04T08:30:00-05:00", "Non-Farm Employment Change", "High", "94K", "165K"),
        ev("2026-12-04T08:30:00-05:00", "Unemployment Rate", "High", "4.1%", "4.1%"),
        ev("2026-12-04T10:00:00-05:00", "Prelim UoM Consumer Sentiment", "Medium", "53.4", "51.0"),
        ev("2026-12-04T10:00:00-05:00", "Prelim UoM Inflation Expectations", "Medium", "", "4.3%"),
    ]
    tue, fri = report(sample, date(2026, 12, 1)), report(sample, date(2026, 12, 4))
    assert "NEUTRAL" in tue and "Construction" not in tue and "German" not in tue, tue
    assert "16:00  ISM Manufacturing PMI" in tue, tue          # 10:00 New York = 16:00 Skopje
    assert "BULLISH" in fri and "Below 69K" in fri and "No forecast to read" in fri, fri
    assert "No red or orange" in report(sample, date(2026, 12, 2))
    print(fri, "\n\nself-check OK")


def main():
    if "--test" in sys.argv:
        return test()
    try:
        req = urllib.request.Request(FEED, headers={"User-Agent": "Mozilla/5.0"})
        text = report(json.load(urllib.request.urlopen(req, timeout=20)), datetime.now(TZ).date())
    except Exception as e:  # still tell the user, so a silent morning never looks like "no news"
        text = f"⚠️ Couldn't load today's news from Forex Factory ({e}). Check forexfactory.com manually."
    print(text)
    if "--dry" not in sys.argv:
        send(text)


if __name__ == "__main__":
    main()
