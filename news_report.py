"""USD news + discipline bot for NQ, sent to Telegram.

python news_report.py            morning report (Forex Factory forecasts)
python news_report.py --session  runs through the day: news results after each release
                                 + discipline reminders every 10 min from NY open -10 to +90 min
python news_report.py --demo     send one reminder + latest news result now (test button)
python news_report.py --dry      morning report, print only
python news_report.py --test     self-check with sample data
"""
import json, os, re, sys, time as systime, urllib.parse, urllib.request
from datetime import date, datetime, time, timedelta, timezone
from itertools import groupby
from zoneinfo import ZoneInfo

FF_FEED = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
TV_CAL = "https://economic-calendar.tradingview.com/events"   # has the ACTUAL numbers; FF feed doesn't
TZ = ZoneInfo("Europe/Skopje")
NY = ZoneInfo("America/New_York")
DRY = False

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

DISCIPLINE = [
    "🧘 Missed the move? Let it go. Chasing it is how you lose. The next setup will come.",
    "🎯 No sweep, no BOS/IFVG, no retrace = no trade. Sitting on your hands IS a position.",
    "⛔ Is this an A+ setup or are you bored? If you have to ask, it's not A+.",
    "🛑 In a trade? Your stop stays where it is. Never move it further away.",
    "📏 Max 2 trades today. Hit your limit (win or loss)? Close the chart.",
    "💰 One clean trade beats five random ones. Quality over quantity.",
    "😤 Lost a trade? No revenge trade. The next one only with a full setup.",
    "⏳ Patience pays. The market gives the same setup again and again.",
]


# ---------- helpers ----------
def num(s):
    m = re.search(r"-?\d+(\.\d+)?", s or "")
    return float(m.group()) if m else None


def unit(s):
    m = re.search(r"[KMB%]", s or "")
    return m.group() if m else ""


def local(ev):
    return datetime.fromisoformat(ev["date"].replace("Z", "+00:00")).astimezone(TZ)


def rule_for(title):
    return next((x[1:] for x in RULES if x[0] in title), None)


def level(big, d):
    """0 = in line, 1 = surprise, 2 = big surprise."""
    return 0 if abs(d) <= big * 0.5 + 1e-9 else 1 if abs(d) < big * 1.5 else 2


def weight(ev):
    return 2 if ev["impact"] == "High" else 1


def todays(events, day):
    return sorted((e for e in events if e["country"] == "USD" and e["impact"] in ("High", "Medium")
                   and local(e).date() == day), key=local)


def verdicts(total):
    if total > 0.5:
        return "news HELPS you ✅", "news is AGAINST you ⚠️ be careful"
    if total < -0.5:
        return "news is AGAINST you ⚠️ be careful", "news HELPS you ✅"
    return "news is NEUTRAL → trade your chart", "news is NEUTRAL → trade your chart"


def get_json(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
    return json.load(urllib.request.urlopen(req, timeout=20))


def send(text):
    print(text, "\n")
    if DRY:
        return
    data = urllib.parse.urlencode({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage", data, timeout=20)


# ---------- morning report ----------
def read(ev):
    """Lines for one event, NQ score if it comes as forecast, and its 'good for NQ' / 'bad for NQ' levels."""
    fc_s, pv_s = ev.get("forecast", ""), ev.get("previous", "")
    dot = "🔴" if ev["impact"] == "High" else "🟠"
    r = rule_for(ev["title"])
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
    lvl = level(big, d)
    score = (0 if lvl == 0 else (1 if d > 0 else -1)) * NQ_EFF[k] * lvl * weight(ev)
    short = ev["title"].replace("Prelim ", "").replace(" m/m", "")
    return lines, score, f"{short} {good_side}", f"{short} {bad_side}"


def bias_block(name, verdict, helps, hurts):
    icon = "🐂" if name == "BULLISH" else "🐻"
    return [f"{icon} If your bias is {name}:",
            f"If it comes as forecast → {verdict}",
            "✅ Extra push for you if: " + (", ".join(helps) or "—"),
            "⛔ Danger for you if: " + (", ".join(hurts) or "—")]


def report(events, day):
    evs = todays(events, day)
    title = f"📅 USD news for {day:%a %d %b} (Skopje time)"
    if not evs:
        return f"{title}\nNo red or orange USD news today. Trade your chart bias."
    out, total, good, bad = [title, ""], 0.0, [], []
    for e in evs:
        lines, score, g, b = read(e)
        out += lines + [""]
        total += score
        if g:
            good.append(g)
            bad.append(b)
    bull, bear = verdicts(total)
    out += ["━━━━━━━━━━━━━━"]
    out += bias_block("BULLISH", bull, good, bad) + [""]
    out += bias_block("BEARISH", bear, bad, good) + [""]
    out += ["⏱ Don't trade the spike. Wait for the news candle to close, then follow structure (sweep → BOS → FVG)."]
    return "\n".join(out)


# ---------- actual numbers after release ----------
def words(t):
    t = t.lower()
    for a, b in (("m/m", " mom "), ("y/y", " yoy "), ("q/q", " qoq "), ("uom", "michigan"),
                 ("non-farm employment change", "nonfarm payrolls"), ("non farm", "nonfarm"),
                 ("unemployment claims", "initial jobless claims")):
        t = t.replace(a, b)
    return set(re.findall(r"[a-z]+", t)) - {"prelim", "prel", "final", "flash", "advance", "adv", "the", "of", "us"}


def match(ff_ev, tv_events):
    """The TradingView event for this Forex Factory event: same release minute + most words in common."""
    when, w = local(ff_ev), words(ff_ev["title"])
    periods = {"mom", "yoy", "qoq"}
    best, best_score = None, 0
    for tv in tv_events:
        if abs((local(tv) - when).total_seconds()) > 120:
            continue
        tw = words(tv.get("title", ""))
        if (w & periods) and (tw & periods) and not (w & tw & periods):
            continue  # m/m vs y/y of the same report
        score = len(w & tw)
        if score > best_score:
            best, best_score = tv, score
    return best if best_score >= 2 else None


def scaled_actual(ff_ev, tv):
    """TradingView sometimes uses other units (94000 vs 94K); scale its number to Forex Factory's."""
    act = tv.get("actual")
    if act is None:
        return None
    ref_ff = num(ff_ev.get("previous")) or num(ff_ev.get("forecast"))
    ref_tv = tv.get("previous") if ref_ff == num(ff_ev.get("previous")) else tv.get("forecast")
    if not ref_ff or not ref_tv:
        return float(act)
    f = min((1, 1e-3, 1e-6, 1e-9, 1e3), key=lambda f: abs(ref_tv * f - ref_ff))
    return float(act) * f


def tv_events(day):
    start = datetime.combine(day, time.min, TZ).astimezone(timezone.utc)
    q = urllib.parse.urlencode({"from": start.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                                "to": (start + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                                "countries": "US"})
    data = get_json(f"{TV_CAL}?{q}", {"Origin": "https://www.tradingview.com"})
    return data.get("result", []) if isinstance(data, dict) else data


def result_msg(group, actuals):
    """group: Forex Factory events released at the same minute; actuals: their numbers (None = not found)."""
    lines, total, warn = [f"📢 {local(group[0]):%H:%M} news results"], 0.0, False
    for ev, act in zip(group, actuals):
        r, fc, u = rule_for(ev["title"]), num(ev.get("forecast")), unit(ev.get("forecast") or ev.get("previous"))
        if act is None:
            lines.append(f"• {ev['title']}: actual not found → check Forex Factory")
            continue
        if not r or fc is None:
            lines.append(f"• {ev['title']}: {act:g}{u} (no forecast to compare)")
            continue
        k, big, _ = r
        d = act - fc
        lvl = level(big, d)
        nq = (0 if lvl == 0 else (1 if d > 0 else -1)) * NQ_EFF[k]
        tag = "➖ no surprise" if lvl == 0 else ("📈 good for NQ" if nq > 0 else "📉 bad for NQ") + (" (BIG surprise)" if lvl == 2 else "")
        lines.append(f"• {ev['title']}: {act:g}{u} (forecast {ev['forecast']}) → {tag}")
        total += nq * lvl * weight(ev)
        warn |= lvl == 2 and ((k == 2 and d < 0) or (k == 3 and d > 0))
    bull, bear = verdicts(total)
    lines += ["", f"🐂 BULLISH bias: {bull}", f"🐻 BEARISH bias: {bear}"]
    if warn:
        lines.append("⚠️ Jobs VERY weak: recession fear can push NQ down too. Let price confirm.")
    lines.append("⏱ Wait for this candle to CLOSE before you act. The first spike can be a fake.")
    return "\n".join(lines)


def fetch_actuals(group, day, tries=1):
    """Actual numbers for the group, plus why they are missing (shown in Telegram so problems are visible)."""
    actuals, why = [None] * len(group), ""
    for i in range(tries):
        try:
            tvs = tv_events(day)
            found = [match(ev, tvs) for ev in group]
            actuals = [scaled_actual(ev, tv) if tv else None for ev, tv in zip(group, found)]
            near = [tv.get("title") for tv in tvs if abs((local(tv) - local(group[0])).total_seconds()) <= 120]
            why = "" if all(a is not None for a in actuals) else (
                f"calendar answered with {len(tvs)} US events; at this time: {near or 'none'}; "
                f"matched: {[tv.get('title') if tv else None for tv in found]}")
        except Exception as e:
            why = f"calendar error: {type(e).__name__}: {e}"
        print("actuals:", actuals, why)
        if all(a is not None for a in actuals) or i == tries - 1:
            break
        systime.sleep(40)
    return actuals, why[:400]


# ---------- discipline reminders ----------
def reminder(offset, when, news):
    """offset = minutes from NY open (−10 … 90). news = today's events with a forecast."""
    if offset == -10:
        return "🔔 NY open in 10 min. Write down your bias and plan NOW: which liquidity must be swept before you enter? No plan = no trade."
    if offset == 90:
        return "🏁 Session over. Close the charts. Journal it: did you follow your plan today? One line is enough."
    if any(abs(local(e) - when) <= timedelta(minutes=2) for e in news):
        return "📰 News is out NOW. Hands off until the candle closes. Result comes in 1 min."
    soon = next((e for e in news if timedelta(0) < local(e) - when <= timedelta(minutes=10)), None)
    if soon:
        mins = round((local(soon) - when).total_seconds() / 60)
        return f"📰 {soon['title']} in {mins} min. No new entries now. In a trade? Stop to break-even or take a partial."
    if offset == 0:
        return "🔔 NY open. The first 5–15 min are a trap zone. Don't chase. Wait: sweep → BOS/IFVG → retrace."
    return DISCIPLINE[(offset // 10 + when.toordinal()) % len(DISCIPLINE)]


def session_plan(day, events):
    ny_open = datetime.combine(day, time(9, 30), NY).astimezone(TZ)   # 15:30 Skopje most of the year
    plan = [(ny_open + timedelta(minutes=m), "remind", m) for m in range(-10, 91, 10)]
    with_fc = [e for e in todays(events, day) if num(e.get("forecast")) is not None]
    for when, grp in groupby(with_fc, key=local):
        plan.append((when + timedelta(minutes=1), "result", list(grp)))
    return sorted(plan, key=lambda p: (p[0], p[1] == "remind"))


def session():
    day = datetime.now(TZ).date()
    try:
        events = get_json(FF_FEED)
    except Exception as e:
        print("Forex Factory error:", e)
        events = []
    news = [e for e in todays(events, day) if num(e.get("forecast")) is not None]
    for when, kind, payload in session_plan(day, events):
        wait = (when - datetime.now(TZ)).total_seconds()
        if kind == "remind" and wait < -180:
            continue  # job started late: skip old reminders, never old news results
        if wait > 0:
            systime.sleep(wait)
        try:
            if kind == "remind":
                send(reminder(payload, when, news))
            else:
                acts, why = fetch_actuals(payload, day, tries=20)
                send(result_msg(payload, acts) + (f"\n\n🔧 {why}" if why else ""))
        except Exception as e:  # one failed message must not stop the rest of the session
            print("send error:", e)


def demo():
    now, day = datetime.now(TZ), datetime.now(TZ).date()
    send("🧪 Test: this is how a discipline reminder looks:\n\n" + DISCIPLINE[now.minute % len(DISCIPLINE)])
    try:
        evs = [e for e in todays(get_json(FF_FEED), day) if num(e.get("forecast")) is not None and local(e) < now]
    except Exception as e:
        return send(f"🧪 Test: couldn't load Forex Factory ({e}).")
    if not evs:
        return send("🧪 Test: no news with a forecast released yet today, so actual numbers can't be tested now.")
    last = [e for e in evs if local(e) == local(evs[-1])]
    acts, why = fetch_actuals(last, day)
    send("🧪 Test with today's real data:\n\n" + result_msg(last, acts) + (f"\n\n🔧 {why}" if why else ""))


# ---------- self-check ----------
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
    assert "news HELPS you" in fri and "news is AGAINST you" in fri, fri
    assert "Non-Farm Employment Change below 69K" in fri and "No forecast to read" in fri, fri
    assert "No red or orange" in report(sample, date(2026, 12, 2))

    # TradingView matching + units (NFP given as 94000 there, AHE as y/y and m/m)
    tv = lambda t, a, p, f: {"title": t, "date": "2026-12-04T13:30:00.000Z", "actual": a, "previous": p, "forecast": f}
    tvs = [tv("Non Farm Payrolls", 10000, 165000, 94000), tv("Average Hourly Earnings YoY", 3.9, 4.0, 3.9),
           tv("Average Hourly Earnings MoM", 0.2, 0.4, 0.3), tv("Unemployment Rate", 4.1, 4.1, 4.1)]
    nfp, ahe, ur = sample[5], sample[4], sample[6]
    assert match(nfp, tvs)["title"] == "Non Farm Payrolls" and scaled_actual(nfp, match(nfp, tvs)) == 10
    assert match(ahe, tvs)["title"] == "Average Hourly Earnings MoM"
    msg = result_msg([ahe, nfp, ur], [0.2, 10.0, 4.1])
    assert "Non-Farm Employment Change: 10K (forecast 94K) → 📈 good for NQ (BIG surprise)" in msg, msg
    assert "BULLISH bias: news HELPS you" in msg and "recession fear" in msg, msg
    assert "actual not found" in result_msg([nfp], [None])

    # session: NY open 9:30 = 15:30 Skopje; reminders 15:20–17:00; results 1 min after release
    plan = session_plan(date(2026, 12, 1), sample)
    reminds = [p[0].strftime("%H:%M") for p in plan if p[1] == "remind"]
    assert reminds[0] == "15:20" and reminds[-1] == "17:00" and len(reminds) == 11, reminds
    assert [p[0].strftime("%H:%M") for p in plan if p[1] == "result"] == ["16:01"]
    news = [e for e in todays(sample, date(2026, 12, 1)) if num(e.get("forecast")) is not None]
    at = lambda hm: datetime(2026, 12, 1, *hm, tzinfo=TZ)
    assert "ISM Manufacturing PMI in 10 min" in reminder(20, at((15, 50)), news)
    assert reminder(-10, at((15, 20)), news).startswith("🔔 NY open in 10 min")
    assert reminder(40, at((16, 10)), news) in DISCIPLINE
    assert reminder(30, at((16, 0)), news).startswith("📰 News is out NOW")
    print(fri, "\n\n", msg, "\n\nself-check OK")


def main():
    global DRY
    DRY = "--dry" in sys.argv
    if "--test" in sys.argv:
        return test()
    if "--session" in sys.argv:
        return session()
    if "--demo" in sys.argv:
        return demo()
    try:
        text = report(get_json(FF_FEED), datetime.now(TZ).date())
    except Exception as e:  # still tell the user, so a silent morning never looks like "no news"
        text = f"⚠️ Couldn't load today's news from Forex Factory ({e}). Check forexfactory.com manually."
    send(text)


if __name__ == "__main__":
    main()
