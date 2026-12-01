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

# (title contains, kind, size of a real surprise, what it is). First match wins, so specific names come first.
# kind: 1 inflation, 2 jobs, 3 unemployment/claims (higher = weaker), 4 growth, 5 sentiment
RULES = [
    ("Inflation Expectations", 1, 0.2, "What consumers expect inflation to be"),
    ("ISM Manufacturing Prices", 1, 2.0, "Prices factories pay (inflation)"),
    ("ISM Services Prices", 1, 2.0, "Prices service companies pay (inflation)"),
    ("Average Hourly Earnings", 1, 0.1, "Wage growth (inflation pressure)"),
    ("PCE", 1, 0.1, "The Fed's favourite inflation number"),
    ("CPI", 1, 0.1, "Consumer inflation"),
    ("PPI", 1, 0.2, "Producer inflation (prices companies pay)"),
    ("Federal Funds Rate", 1, 0.25, "Fed interest rate decision"),
    ("ADP", 2, 40, "Private jobs added (preview of NFP)"),
    ("Non-Farm Employment Change", 2, 50, "Jobs added last month (biggest news of the month)"),
    ("JOLTS", 2, 0.3, "Open jobs in the US"),
    ("Unemployment Claims", 3, 15, "New people asking for unemployment money"),
    ("Unemployment Rate", 3, 0.1, "% of people without a job"),
    ("ISM", 4, 1.5, "Business survey (above 50 = economy growing)"),
    ("Flash", 4, 1.5, "Early business survey (above 50 = growing)"),
    ("Empire State", 4, 5, "New York factory survey"),
    ("Philly Fed", 4, 5, "Philadelphia factory survey"),
    ("Retail Sales", 4, 0.3, "How much consumers spent"),
    ("GDP", 4, 0.4, "How fast the economy grows"),
    ("Durable Goods", 4, 1.0, "Orders for long-lasting goods"),
    ("Consumer Sentiment", 5, 2.0, "How optimistic consumers are"),
    ("Consumer Confidence", 5, 3.0, "How optimistic consumers are"),
]
NQ_EFF = {1: -1, 2: -1, 3: 1, 4: -0.5, 5: 0.5}   # NQ reaction when the number is HIGHER than forecast
WHY_HIGH = {1: "more inflation, rates stay high", 2: "strong jobs, rates stay high",
            3: "weaker jobs, rate cuts more likely", 4: "strong economy, rates may stay high",
            5: "consumers confident, risk-on"}
WHY_LOW = {1: "less inflation, rate cuts more likely", 2: "weaker jobs, rate cuts more likely",
           3: "stronger jobs, rates stay high", 4: "weaker economy, rate cuts more likely",
           5: "consumers worried, risk-off"}


def num(s):
    m = re.search(r"-?\d+(\.\d+)?", s or "")
    return float(m.group()) if m else None


def unit(s):
    m = re.search(r"[KMB%]", s or "")
    return m.group() if m else ""


def local(ev):
    return datetime.fromisoformat(ev["date"]).astimezone(TZ)


def read(ev):
    """Lines for one event, NQ score if it comes as forecast, and its 'good for NQ' / 'bad for NQ' levels."""
    fc_s, pv_s = ev.get("forecast", ""), ev.get("previous", "")
    dot = "🔴" if ev["impact"] == "High" else "🟠"
    r = next((x[1:] for x in RULES if x[0] in ev["title"]), None)
    lines = [f"{dot} {local(ev):%H:%M}  {ev['title']}"]
    if r:
        lines.append(r[2])
    lines.append(f"Forecast {fc_s or '—'} | Previous {pv_s or '—'}")
    fc, pv = num(fc_s), num(pv_s)
    if not r or fc is None or pv is None:
        return lines + ["⚡ No forecast to read: just expect a fast move at this time."], 0.0, None, None

    k, big, _ = r
    u = unit(fc_s or pv_s)
    hi, lo = f"{fc + big * 0.5:g}{u}", f"{fc - big * 0.5:g}{u}"
    up_is_good = NQ_EFF[k] > 0
    good_side, bad_side = (f"above {hi}", f"below {lo}") if up_is_good else (f"below {lo}", f"above {hi}")
    good_why, bad_why = (WHY_HIGH[k], WHY_LOW[k]) if up_is_good else (WHY_LOW[k], WHY_HIGH[k])
    note = {2: " (but VERY weak = recession fear, NQ can drop too)",
            3: " (but VERY high = recession fear, NQ can drop too)"}.get(k, "")
    lines += [f"📈 Good for NQ if {good_side} ({good_why}){note}",
              f"📉 Bad for NQ if {bad_side} ({bad_why})",
              f"➖ Between {lo} and {hi}: no surprise, small move"]

    d = fc - pv
    lvl = 0 if abs(d) <= big * 0.5 + 1e-9 else 1 if abs(d) < big * 1.5 else 2
    score = (0 if lvl == 0 else (1 if d > 0 else -1)) * NQ_EFF[k] * lvl * (2 if ev["impact"] == "High" else 1)
    short = ev["title"].replace("Prelim ", "").replace(" m/m", "")
    return lines, score, f"{short} {good_side}", f"{short} {bad_side}"


def bias_block(name, lean, helps, hurts):
    if lean == "NEUTRAL":
        verdict = "news is NEUTRAL → trade your chart"
    elif lean == name:
        verdict = "news SUPPORTS your bias ✅"
    else:
        verdict = "news is AGAINST your bias ⚠️ be careful"
    icon = "🐂" if name == "BULLISH" else "🐻"
    return [f"{icon} If your bias is {name}:",
            f"If it comes as forecast → {verdict}",
            "✅ Extra push for you if: " + (", ".join(helps) or "—"),
            "⛔ Danger for you if: " + (", ".join(hurts) or "—")]


def report(events, day):
    todays = sorted((e for e in events if e["country"] == "USD" and e["impact"] in ("High", "Medium")
                     and local(e).date() == day), key=local)
    title = f"📅 USD news for {day:%a %d %b} (Skopje time)"
    if not todays:
        return f"{title}\nNo red or orange USD news today. Trade your chart bias."
    out, total, good, bad = [title, ""], 0.0, [], []
    for e in todays:
        lines, score, g, b = read(e)
        out += lines + [""]
        total += score
        if g:
            good.append(g)
            bad.append(b)
    lean = "BULLISH" if total > 0.5 else "BEARISH" if total < -0.5 else "NEUTRAL"
    out += ["━━━━━━━━━━━━━━"]
    out += bias_block("BULLISH", lean, good, bad) + [""]
    out += bias_block("BEARISH", lean, bad, good) + [""]
    out += ["⏱ Don't trade the spike. Wait for the news candle to close, then follow structure (sweep → BOS → FVG)."]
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
    assert "news is NEUTRAL" in tue and "Construction" not in tue and "German" not in tue, tue
    assert "16:00  ISM Manufacturing PMI" in tue, tue          # 10:00 New York = 16:00 Skopje
    assert "Good for NQ if below 54.25" in tue and "Good for NQ if below 7.29M" in tue, tue
    assert "news SUPPORTS your bias" in fri and "news is AGAINST your bias" in fri, fri
    assert "Non-Farm Employment Change below 69K" in fri and "No forecast to read" in fri, fri
    assert "Unemployment Rate above 4.15%" in fri.split("If your bias is BULLISH")[1].split("Danger")[0], fri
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
