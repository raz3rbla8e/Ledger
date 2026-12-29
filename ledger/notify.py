"""The assistant talking to you: instant pings, bill reminders, payday briefs, weekly/monthly reports.
Every message is queued in the outbox table and sent once (quiet hours respected)."""
import json
import os
import smtplib
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from email.message import EmailMessage

from . import insights as ins
from .insights import nice
from . import planner, state
from .ingest_email import inboxes

SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (key TEXT PRIMARY KEY, title TEXT, body TEXT, urgent INTEGER DEFAULT 0,
  created TEXT DEFAULT (datetime('now')), sent_at TEXT, channels TEXT);
"""

money = lambda v: ("−" if v < 0 else "") + f"${abs(v):,.2f}"
money0 = lambda v: ("−" if v < 0 else "") + f"${abs(v):,.0f}"


def _queue(con, key, title, body, urgent=False):
    con.execute("INSERT OR IGNORE INTO outbox(key, title, body, urgent) VALUES (?,?,?,?)", (key, title, body, int(urgent)))


# ───────────────────────── what's worth saying ─────────────────────────

def detect(con, cfg, today=None):
    con.executescript(SCHEMA)
    today = today or date.today()
    if cfg.get("school", {}).get("start"):
        return detect_school(con, cfg, today)
    nc = cfg["notify"]
    big = float(nc.get("large_purchase", 150))
    last_id = int((con.execute("SELECT value FROM meta WHERE key='notified_upto'").fetchone() or {"value": 0})["value"] or 0)
    first_run = last_id == 0
    new = con.execute("SELECT * FROM transactions WHERE id>? ORDER BY id", (last_id,)).fetchall()
    if new:
        con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES ('notified_upto', ?)", (str(new[-1]["id"]),))
    recent = (today - timedelta(days=3)).isoformat()
    if not first_run:  # don't spam the whole backfill on day one
        for t in new:
            if t["date"] < recent:
                continue
            amt = -t["amount"]
            if t["category"] == "Salary" and t["amount"] > 0 and not t["counterparty"]:  # a real paycheque, not you moving money
                pp = planner.pay_period(con, cfg, today)
                due = ", ".join(f"{b['name']} {money0(b['amount'])} ({b['due'][5:]})" for b in pp["due"][:4]) or "nothing big"
                prev = [r[0] for r in con.execute("SELECT amount FROM transactions WHERE category='Salary' AND amount>0 AND id!=? "
                                                  "AND date<? ORDER BY date DESC LIMIT 6", (t["id"], t["date"]))]
                usual = sorted(prev)[len(prev) // 2] if len(prev) >= 3 else None
                short = (f"That's {money0(usual - t['amount'])} less than your usual {money0(usual)} (fewer hours or a holiday?).\n"
                         if usual and usual - t["amount"] >= 15 else "")
                _queue(con, f"pay:{t['id']}", f"💰 Payday: {money(t['amount'])}",
                       f"{money(t['amount'])} from {t['merchant']} just landed.\n" + short +
                       f"{money0(pp['bills'])} of it is this pay's share of the bills. Due before next payday: {due}.\n"
                       f"→ Free until next payday: {money0(pp['left'])} (~{money0(pp['per_day'])}/day).", True)
            elif t["kind"] == "expense" and amt >= big:
                _queue(con, f"big:{t['id']}", f"💳 {money(amt)} at {t['merchant']}",
                       f"{money(amt)} at {t['merchant']} ({t['category']}) on {t['date']}. Not you? Check it now.", True)
            elif t["kind"] == "expense" and t["merchant"]:
                hist = [r[0] for r in con.execute("SELECT -amount FROM transactions WHERE merchant=? AND kind='expense' AND id!=? AND date<?",
                                                  (t["merchant"], t["id"], t["date"]))]
                if len(hist) >= 3:
                    import statistics
                    med = statistics.median(hist)
                    if amt > max(3 * med, med + 40):
                        _queue(con, f"odd:{t['id']}", f"👀 Unusual: {money(amt)} at {t['merchant']}",
                               f"You usually spend about {money(med)} there. This one was {money(amt)} ({amt/med:.1f}×).", True)
            elif t["counterparty"] and t["amount"] > 0 and t["kind"] in ("income", "reimbursement"):
                memo = f" — “{t['memo']}”" if t["memo"] else ""
                how = "counted as paid back" if t["kind"] == "reimbursement" else "counted as income"
                _queue(con, f"etr:{t['id']}", f"📥 {t['merchant']} sent {money0(t['amount'])}",
                       f"{t['merchant']} sent you {money(t['amount'])}{memo}. Filed as {t['category']} ({how}). Wrong? Fix it in Review.")

    # bills due tomorrow
    tomorrow = (today + timedelta(days=1)).isoformat()
    due = [r for r in ins.recurring(con) if r["active"] and r["next_expected"] == tomorrow and r["category"] in planner.SUBSCRIPTIONS | {"Utilities"}]
    if due:
        _queue(con, f"bills:{tomorrow}", "🗓️ Tomorrow: " + ", ".join(r["merchant"] for r in due),
               "Going out tomorrow:\n" + "\n".join(f"• {r['merchant']} — {money(r['amount'])}" for r in due)
               + f"\nTotal {money(sum(r['amount'] for r in due))}. Make sure the account it comes from has it.")

    # missing paycheque
    pc = planner.pay_cycle(con, today)
    if pc and pc["overdue_days"] >= 3:
        due_on = date.fromisoformat(pc["last"]) + timedelta(days=pc["every_days"])
        unread = con.execute("SELECT count(*) FROM unparsed WHERE resolved=0 AND date>=? AND (lower(subject) LIKE '%deposit%' OR lower(subject) LIKE '%pay%')",
                             ((due_on - timedelta(days=3)).isoformat(),)).fetchone()[0]
        _queue(con, f"paymissing:{pc['next']}", "⚠️ Paycheque hasn't arrived" if not unread else "⚠️ Ledger may have missed your paycheque",
               f"Your {pc['payer']} pay (~{money0(pc['typical'])}, every {pc['every_days']} days) was due around {due_on.isoformat()} "
               + ("and hasn't shown up yet." if not unread else
                  f"and isn't in Ledger, but {unread} deposit email{'s' if unread > 1 else ''} came in that Ledger couldn't read. "
                  "The bank probably changed its email wording: ask Claude to update the reader."), True)

    # going past what this pay leaves (once per pay period: the only "budget" that matters when you live pay to pay)
    pp = planner.pay_period(con, cfg, today)
    if pp["mode"] == "pay" and pp["left"] < -10:
        until = f"payday ({date.fromisoformat(pp['next']):%a} {date.fromisoformat(pp['next']).day})" if pp["next_is_pay"] else "the end of the month"
        _queue(con, f"overpay:{pp['start']}", f"🚨 {money0(-pp['left'])} past this pay",
               f"After this pay's share of the bills, you've spent {money0(-pp['left'])} more than it leaves. "
               f"That comes out of the next one. Keep it light until {until}.", True)

    _subs_watch(con, today)

    # low balance alerts from the bank → tell him where to pull money from
    for h in con.execute("SELECT * FROM balance_hints WHERE date>=?", ((today - timedelta(days=2)).isoformat(),)):
        acct = con.execute("SELECT name FROM accounts WHERE id=?", (h["account_id"],)).fetchone()
        _queue(con, f"low:{h['account_id']}:{h['date']}", f"🟠 {acct['name'] if acct else h['account_id']} is under ${h['max_balance']:,.0f}",
               f"Your bank flagged {acct['name'] if acct else h['account_id']} as under ${h['max_balance']:,.0f}. "
               "If card payments or e-transfers come out of it this week, move money over from Wealthsimple.", True)

    # life events coming up (7 days out + day of)
    for e in cfg["plan"].get("events", []):
        when = e.get("date") or e.get("start")
        if not when:
            continue
        days = (date.fromisoformat(when) - today).days
        if days in (7, 0) or (0 < days <= 7 and e.get("kind") in ("stop", "trip")):
            from .forecast import forecast
            fc = forecast(con, cfg, today)
            extra = (f" Forecast low point after that: {money0(fc['low']['balance'])} on {nice(fc['low']['date'])}." if not fc["relative"] else "")
            label = "Today" if days == 0 else f"In {days} days"
            _queue(con, f"event:{e['name']}:{days == 0}", f"📅 {label}: {e['name']}",
                   f"{label}: {e['name']}." + (f" Amount: {money(abs(float(e['amount'])))}." if e.get("amount") else "") + extra)

    # forecast: will you dip below your buffer?
    try:
        from .forecast import forecast
        fc = forecast(con, cfg, today)
        if not fc["relative"] and fc["below_buffer"]:
            _queue(con, f"fcbuf:{fc['below_buffer'][:7]}", "📉 Heads up on cash",
                   f"At your current pace you'll drop below your {money0(fc['buffer'])} buffer around {nice(fc['below_buffer'])} "
                   f"(lowest {money0(fc['low']['balance'])} on {nice(fc['low']['date'])}). Ledger is holding back "
                   f"{money0(planner.safe_to_spend(con, cfg, today)['hold_back'])}/mo of your safe-to-spend to cover it.")
    except Exception:
        pass

    # goals reached
    try:
        from .goals import goals_status
        for g in goals_status(con, cfg)["goals"]:
            if g["done"]:
                _queue(con, f"goal:{g['name']}:{g['target']}", f"🎯 Goal funded: {g['name']}", f"{g['name']} is fully covered ({money0(g['target'])}). Nice.")
    except Exception:
        pass

    _intake_watch(con, today)

    # morning brief
    mb = nc.get("morning_brief", "08:30")
    if mb and datetime.now().strftime("%H:%M") >= mb:
        pp = planner.pay_period(con, cfg, today)
        y = today - timedelta(days=1)
        ys, yn = planner.spend_between(con, y.isoformat(), y.isoformat(), flexible_only=True)
        nd = date.fromisoformat(pp["next"])
        until = f"payday ({nd:%a %b} {nd.day})" if pp["next_is_pay"] else "the end of the month"
        line = (f"{money0(pp['left'])} free until {until}, ~{money0(pp['per_day'])}/day." if pp["left"] > 0 else
                f"You're {money0(-pp['left'])} past what this pay leaves. Keep today light.")
        soon = [b for b in pp["due"] if b["due"] <= (today + timedelta(days=3)).isoformat()]
        _queue(con, f"brief:{today}", f"☀️ {line}",
               f"{line}\nYesterday: {money0(ys)} on everyday stuff ({yn} purchase{'s' if yn != 1 else ''})." +
               (f"\nComing up: " + ", ".join(f"{b['name']} {money0(b['amount'])} ({b['due'][5:]})" for b in soon) if soon else ""))

    # reports
    wk = nc.get("weekly_report", "sun 19:00")
    if wk:
        day, hm = wk.split()
        now = datetime.now()
        if now.strftime("%a").lower().startswith(day[:3].lower()) and now.strftime("%H:%M") >= hm:
            _queue(con, f"weekly:{today.isocalendar()[0]}-{today.isocalendar()[1]}", "📊 Your week in money", weekly_report(con, cfg, today))
    if nc.get("monthly_report", True) and today.day == 1 and datetime.now().hour >= 9:
        lm = (today - timedelta(days=1)).strftime("%Y-%m")
        _queue(con, f"monthly:{lm}", f"🗓️ {datetime.strptime(lm, '%Y-%m'):%B} wrap-up", monthly_report(con, cfg, lm))
    con.commit()


def _subs_watch(con, today):
    # subscription price changes: only real subscriptions, and only against the same merchant's charge about a month
    # earlier (so a hydro bill that varies, Dad's transfers, or Apple's two different monthly charges never trip it)
    recent14 = (today - timedelta(days=14)).isoformat()
    subs = tuple(planner.SUBSCRIPTIONS)
    q = ",".join("?" * len(subs))
    for t in con.execute(f"SELECT id, merchant, date, -amount a FROM transactions WHERE category IN ({q}) AND kind='expense' AND date>=?",
                         (*subs, recent14)).fetchall():
        d0 = date.fromisoformat(t["date"])
        before = [r[0] for r in con.execute("SELECT -amount FROM transactions WHERE merchant=? AND kind='expense' AND date BETWEEN ? AND ?",
                                            (t["merchant"], (d0 - timedelta(days=38)).isoformat(), (d0 - timedelta(days=22)).isoformat()))]
        if len(before) == 1 and abs(before[0] - t["a"]) >= 0.5 and abs(before[0] - t["a"]) / before[0] > 0.04:
            diff = t["a"] - before[0]
            _queue(con, f"price:{t['merchant']}:{t['a']}", f"📈 {t['merchant']} went {'up' if diff > 0 else 'down'} to {money(t['a'])}",
                   f"{t['merchant']} charged {money(t['a'])} on {t['date']}, up from {money(before[0])} last month "
                   f"({'+' if diff > 0 else '−'}{money0(abs(diff) * 12)}/yr). Ledger now counts the new price in your bills."
                   .replace("up from", "up from" if diff > 0 else "down from"))
    for s_ in ins.recurring(con):
        if s_["active"] and s_["count"] == 3 and s_["cadence"] == "monthly" and s_["category"] in planner.SUBSCRIPTIONS:
            _queue(con, f"newsub:{s_['merchant']}", f"🔁 New subscription: {s_['merchant']}",
                   f"{s_['merchant']} has charged {money(s_['amount'])} three months running ({money0(s_['yearly_cost'])}/yr). Still using it?")
    # a subscription you said you cancelled, charging again
    for t in con.execute("SELECT id, merchant, date, -amount a FROM transactions WHERE kind='expense' AND date>=?", (recent14,)).fetchall():
        if t["merchant"] and state.is_cancelled(t["merchant"]):
            _queue(con, f"zombie:{t['id']}", f"⚠️ {t['merchant']} charged you again",
                   f"{t['merchant']} charged {money(t['a'])} on {t['date']}, but you told Ledger you cancelled it. "
                   "Worth checking the cancellation went through, and asking for a refund.", True)



def _intake_watch(con, today):
    # intake health
    for src in con.execute("SELECT * FROM sources WHERE fail_streak>=3"):
        _queue(con, f"health:{src['key']}:{(src['last_error_at'] or '')[:10]}", "🩺 Ledger can't read an inbox",
               f"{src['key']}: {src['last_error']}. Until this is fixed, transactions from it are missing. "
               "Usually: the Gmail app password was revoked/changed — make a new one and put it in .env.", True)
    fresh = con.execute("SELECT msg_id FROM unparsed WHERE resolved=0 AND date>=? ORDER BY msg_id", ((today - timedelta(days=2)).isoformat(),)).fetchall()
    unp = len(fresh)
    if unp:
        _queue(con, "unparsed:" + ",".join(r[0][-12:] for r in fresh), "🧩 A bank email couldn't be read" if unp == 1 else "🧩 Some bank emails couldn't be read",
               f"{unp} bank email(s) didn't match any reader. Start Ollama (local AI) and Ledger will read them itself, "
               "or check System → Unread emails.")



# ───────────────────────── school term: two kinds of message, that's it ─────────────────────────

def detect_school(con, cfg, today):
    """A Sunday recap, and one heads-up a week when the week is nearly spent. Plus the few that mean Ledger itself
    needs you (an unreadable bank email, an inbox it can't reach, a cancelled subscription charging again)."""
    from . import school
    last_id = int((con.execute("SELECT value FROM meta WHERE key='notified_upto'").fetchone() or {"value": 0})["value"] or 0)
    top = con.execute("SELECT COALESCE(max(id),0) FROM transactions").fetchone()[0]
    if top > last_id:
        con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES ('notified_upto', ?)", (str(top),))
    _subs_watch(con, today)
    _intake_watch(con, today)
    W = school.current_week(con, cfg, today)
    if W and not W["current"]:
        _month_review_due(con, cfg, today)
    if W and not W["before_term"] and W["current"]:
        s = school.settings(cfg)
        lim = float(s.get("heads_up_below", 40))
        if W["left"] <= lim and today.weekday() < 6:   # Sunday has the recap instead
            msg = (f"{money0(W['left'])} left for the week, until Sunday." if W["left"] >= 0 else
                   f"You're {money0(-W['left'])} over this week. Next week starts at {money0(W['weekly'] + W['left'])} instead of {money0(W['weekly'])}.")
            worst = sorted((b for b in W["buckets"] if b["target"] and b["spent"] > b["target"]), key=lambda b: b["target"] - b["spent"])
            if worst:
                msg += f"\nMost of it: {worst[0]['name'].lower()}, {money0(worst[0]['spent'])} of {money0(worst[0]['target'])}."
            _queue(con, f"headsup:{W['start']}", "🟠 Week's nearly spent" if W["left"] >= 0 else "🔴 Over for the week", msg)
        _month_review_due(con, cfg, today)
        wk = cfg["notify"].get("weekly_report", "sun 19:00") or "sun 19:00"
        day, hm = wk.split()
        now = datetime.now()
        if now.strftime("%a").lower().startswith(day[:3].lower()) and now.strftime("%H:%M") >= hm:
            _queue(con, f"recap:{W['start']}", school_recap_title(W), school_recap(con, cfg, today))
    con.commit()


def _month_review_due(con, cfg, today):
    """On the 1st (from 9am), a look back at the month that just ended, if any of it was in the term."""
    from . import school
    if today.day != 1 or datetime.now().hour < 9:
        return
    prev = (today.replace(day=1) - timedelta(days=1))
    month = prev.strftime("%Y-%m")
    ts, te = school.term_bounds(cfg)
    if prev < ts or prev.replace(day=1) > te:
        return
    _queue(con, f"monthly:{month}", f"🗓️ {prev.strftime('%B')} in review", month_review(con, cfg, month, today))


def month_review(con, cfg, month, today):
    from . import school
    M = school.month_view(con, cfg, month, today)
    y, m = map(int, month.split("-"))
    name = date(y, m, 1).strftime("%B")
    lines = [f"{name}: {money0(M['spent'])} of about {money0(M['budget'])}"
             + (f" — {money0(M['budget'] - M['spent'])} under." if M["spent"] <= M["budget"] else f" — {money0(M['spent'] - M['budget'])} over.")]
    pm = (date(y, m, 1) - timedelta(days=1))
    ts, _ = school.term_bounds(cfg)
    P = school.month_view(con, cfg, pm.strftime("%Y-%m"), today) if pm >= ts else None
    pb = {b["name"]: b for b in (P["buckets"] if P else [])}
    lines.append("")
    for b in M["buckets"]:
        if not (b["target"] or b["spent"]):
            continue
        mark = "" if not b["target"] else " ✓" if b["spent"] <= b["target"] else f" ({money0(b['spent'] - b['target'])} over)"
        extra = f", {b['count']} meals out" if b["name"] == "Eating out" and b.get("count") else ""
        was = f" · {pm.strftime('%b')}: {money0(pb[b['name']]['spent'])}" if b["name"] in pb else ""
        lines.append(f"• {b['name']}: {money0(b['spent'])}" + (f" of {money0(b['target'])}" if b["target"] else "") + mark + extra + was)
    if M["top"]:
        lines.append("")
        lines.append("Where it went: " + ", ".join(f"{n} {money0(v)}" + (f" ({c}×)" if c > 1 else "") for n, v, c in M["top"][:5]) + ".")
    T = M["term"]
    J = T.get("jar") or {}
    lines.append("")
    if J.get("balance", 0) > 0.5:
        lines.append(f"Leftover jar: {money0(J['balance'])}.")
    if T.get("plan_end_left"):
        diff = T["projected_end_left"] - T["plan_end_left"]
        lines.append(f"End of April, if every week from here is on budget: {money0(T['projected_end_left'])}"
                     + (f" ({money0(diff)} ahead of plan)." if diff > 0.5 else f" ({money0(-diff)} behind plan)." if diff < -0.5 else " (right on plan)."))
    cp = (school.settings(cfg).get("checkpoints") or {}).get(f"{month}-{(date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day:02d}")
    if cp:
        lines.append(f"Plan check: Savings should be at least {money0(cp)} now — worth a glance in the app.")
    h = school.house(con, cfg)
    if h["roommate"]:
        mt = round(sum(e["amount"] for e in h["entries"] if e["type"] == "Cost" and e["date"][:7] == month), 2)
        bal = h["balance"]
        lines.append(f"House: {money0(mt)} of shared costs in {name}. " + ("All square." if abs(bal) < 0.5 else
                     f"{h['roommate']} owes you {money0(bal)}." if bal > 0 else f"You owe {h['roommate']} {money0(-bal)}."))
    return "\n".join(lines)


def school_recap_title(W):
    return (f"📊 Week {W['n']}: {money0(W['spent'])} of {money0(W['allowance'])}" + (" ✓" if W["left"] >= 0 else f" ({money0(-W['left'])} over)"))


def school_recap(con, cfg, today):
    from . import school
    W = school.current_week(con, cfg, today)
    T = W["term"]
    lines = [f"Week {W['n']} of {len(W['weeks'])} ({nice(W['start'], False)}–{nice(W['end'], False)}): spent {money0(W['spent'])} of {money0(W['allowance'])}."]
    for b in W["buckets"]:
        if b["target"] or b["spent"]:
            mark = "" if not b["target"] else " ✓" if b["spent"] <= b["target"] else f"  ({money0(b['spent'] - b['target'])} over)"
            extra = f", {b['count']} meals out" if b["name"] == "Eating out" and b.get("count") else ""
            lines.append(f"• {b['name']}: {money0(b['spent'])}" + (f" of {money0(b['target'])}" if b["target"] else "") + mark + extra)
    J = (W.get("term") or {}).get("jar") or {}
    nxt = W["weekly"] - max(0.0, -W["left"])
    lines.append("")
    lines.append(f"Next week: {money0(nxt)}" + (f" (this week's {money0(-W['left'])} over comes off it)." if W["left"] < 0 else "."))
    if J.get("balance", 0) > 0.5:
        lines.append(f"Leftover jar: {money0(J['balance'])} (this week's {money0(max(0, W['left']))} goes in once the week's done)." if W["left"] > 0 else f"Leftover jar: {money0(J['balance'])}.")
    lines.append(f"Move {money0(W['weekly'])} from Savings to Spending tomorrow, and pay off the card tonight.")
    if T.get("plan_end_left"):
        diff = T["projected_end_left"] - T["plan_end_left"]
        lines.append(f"End of April, if every week from here is on budget: {money0(T['projected_end_left'])}"
                     + (f" ({money0(diff)} ahead of plan)." if diff > 0.5 else f" ({money0(-diff)} behind plan)." if diff < -0.5 else " (right on plan)."))
    h = school.house(con, cfg)
    if h["roommate"] and abs(h["balance"]) >= 1:
        lines.append(f"House tab: {h['roommate']} owes you {money0(h['balance'])}." if h["balance"] > 0 else f"House tab: you owe {h['roommate']} {money0(-h['balance'])}.")
    big = sorted(W["items"], key=lambda x: -x["cost"])[:3]
    if big:
        lines.append("Biggest: " + ", ".join(f"{x['what']} {money0(x['cost'])}" for x in big) + ".")
    return "\n".join(lines)


# ───────────────────────── reports ─────────────────────────

def weekly_report(con, cfg, today=None):
    today = today or date.today()
    start = today - timedelta(days=6)
    s, n = planner.spend_between(con, start.isoformat(), today.isoformat())
    f, _ = planner.spend_between(con, start.isoformat(), today.isoformat(), flexible_only=True)
    weeks = [planner.spend_between(con, (start - timedelta(days=7 * k)).isoformat(), (today - timedelta(days=7 * k)).isoformat(), flexible_only=True)[0] for k in range(1, 9)]
    avg = sum(weeks) / len(weeks) if weeks else 0
    cats = con.execute(
        f"""SELECT category, -sum(amount) s FROM transactions WHERE kind IN {ins.SPEND_KINDS} AND date BETWEEN ? AND ?
            GROUP BY category ORDER BY s DESC LIMIT 4""", (start.isoformat(), today.isoformat())).fetchall()
    biggest = con.execute("SELECT merchant, -amount a, date FROM transactions WHERE kind='expense' AND date BETWEEN ? AND ? ORDER BY amount LIMIT 3",
                          (start.isoformat(), today.isoformat())).fetchall()
    st = planner.safe_to_spend(con, cfg, today)
    nxt = [r for r in ins.recurring(con) if r["active"] and r["next_expected"] and r["next_expected"] <= (today + timedelta(days=7)).isoformat()]
    k = ins.kpis(con, today.strftime("%Y-%m"))
    lines = [f"Spent {money0(s)} across {n} transactions. Day-to-day spending (excluding rent, Dad and bills) was {money0(f)} — " + (
        f"{money0(avg - f)} less than your usual week 👍" if f < avg * 0.9 else
        f"{money0(f - avg)} more than your usual week" if f > avg * 1.1 else "about a normal week") + f" (avg {money0(avg)}).", ""]
    if cats:
        lines.append("Where it went: " + ", ".join(f"{c['category']} {money0(c['s'])}" for c in cats))
    if biggest:
        lines.append("Biggest: " + ", ".join(f"{b['merchant']} {money0(b['a'])}" for b in biggest))
    lines += ["", f"This month so far: spent {money0(k['expenses'])}, income {money0(k['income'])}" +
              (f", saving {int(k['savings_rate'] * 100)}%" if k["savings_rate"] is not None else "") + "."]
    lines.append(f"Safe to spend for the rest of the month: {money0(st['safe_to_spend'])} (~{money0(st['per_day'])}/day).")
    if st["structural_gap"] < 0:
        lines.append(f"⚠️ Your fixed bills ({money0(st['fixed_monthly'])}/mo) are more than your expected income ({money0(st['income'])}/mo) — the gap comes out of savings.")
    if nxt:
        lines.append("Coming up this week: " + ", ".join(f"{r['merchant']} {money0(r['amount'])} ({r['next_expected'][5:]})" for r in nxt))
    tip = _tip(con, cfg, today)
    if tip:
        lines += ["", "💡 " + tip]
    return "\n".join(lines)


def monthly_report(con, cfg, month):
    k = ins.kpis(con, month)
    cats = ins.by_category(con, month)["categories"]
    sv = planner.savings(con, cfg)
    goal = int(cfg["plan"]["savings_goal_pct"])
    lines = [f"Income {money0(k['income'])} · Spent {money0(k['expenses'])} · Kept {money0(k['net'])}"
             + (f" ({int(k['savings_rate'] * 100)}% — goal {goal}% {'✅' if k['savings_rate'] >= goal / 100 else '❌'})" if k["savings_rate"] is not None else ""), ""]
    ups = sorted([c for c in cats if c["avg3"] and c["spent"] - c["avg3"] > 30], key=lambda c: c["avg3"] - c["spent"])[:3]
    downs = sorted([c for c in cats if c["avg3"] and c["avg3"] - c["spent"] > 30], key=lambda c: c["spent"] - c["avg3"])[:3]
    lines.append("Top categories: " + ", ".join(f"{c['category']} {money0(c['spent'])}" for c in cats[:5]))
    if ups:
        lines.append("Up vs usual: " + ", ".join(f"{c['category']} +{money0(c['spent'] - c['avg3'])}" for c in ups))
    if downs:
        lines.append("Down vs usual: " + ", ".join(f"{c['category']} −{money0(c['avg3'] - c['spent'])}" for c in downs))
    subs = [r for r in ins.recurring(con) if r["active"]]
    if subs:
        lines.append(f"Recurring: {len(subs)} bills/subscriptions = {money0(sum(r['yearly_cost'] for r in subs) / 12)}/mo")
    if sv["of"]:
        lines.append(f"Last {sv['of']} months: hit your {goal}% goal {sv['hit']}×, kept {money0(sv['saved_6m'])}, invested {money0(sv['invested_6m'])}.")
    tip = _tip(con, cfg, date.today())
    if tip:
        lines += ["", "💡 " + tip]
    return "\n".join(lines)


def _tip(con, cfg, today):
    """One concrete, money-saving nudge based on your own data."""
    start = (today - timedelta(days=90)).isoformat()
    deliv, n = planner.spend_between(con, start, today.isoformat(), category="Food Delivery")
    if deliv > 150:
        return f"Food delivery cost you {money0(deliv)} over the last 90 days ({n} orders). Cooking half of those would save about {money0(deliv * 2)} a year."
    subs = [r for r in ins.recurring(con) if r["active"] and r["category"] in ("Streaming & Music", "Software & AI")]
    if len(subs) >= 3:
        tot = sum(r["yearly_cost"] for r in subs)
        return f"You have {len(subs)} subscriptions costing {money0(tot)}/yr ({', '.join(r['merchant'] for r in subs[:4])}). Cancel one you didn't open this month."
    coffee, n = planner.spend_between(con, start, today.isoformat(), category="Coffee")
    if n >= 20:
        return f"{n} coffee runs in 90 days = {money0(coffee)}. That's ~{money0(coffee * 4)}/yr."
    return None


# ───────────────────────── delivery ─────────────────────────

def _quiet(cfg):
    q = cfg["notify"].get("quiet_hours")
    if not q:
        return False
    a, b = q.split("-")
    now = datetime.now().strftime("%H:%M")
    return now >= a or now < b if a > b else a <= now < b


def send_email(cfg, subject, body):
    ibs = inboxes(cfg)
    if not ibs or not cfg["notify"].get("email", True):
        return False
    ib = ibs[0]
    pw = os.environ.get(ib["password_env"], "").replace(" ", "")
    if not pw:
        return False
    m = EmailMessage()
    m["From"] = f"Ledger <{ib['address']}>"
    m["To"] = cfg["notify"].get("email_to") or ib["address"]
    m["Subject"] = subject
    m.set_content(body + "\n\n— Ledger (open your dashboard for details)")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(ib["address"], pw)
        s.send_message(m)
    return True


def telegram_ok(cfg):
    return cfg["notify"].get("telegram", True) and os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")


def send_telegram(cfg, text, chat_id=None):
    tok = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat_id:
        return False
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": "true"}).encode()
    with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=data, timeout=20) as r:
        return json.load(r).get("ok", False)


def flush(con, cfg, log=print):
    con.executescript(SCHEMA)
    quiet = _quiet(cfg)
    rows = con.execute("SELECT * FROM outbox WHERE sent_at IS NULL ORDER BY created").fetchall()
    for r in rows:
        if quiet and not (r["urgent"] and r["key"].startswith(("big:", "odd:"))):
            continue
        ch = []
        long = r["key"].startswith(("weekly:", "monthly:", "recap:"))
        try:
            if telegram_ok(cfg) and send_telegram(cfg, f"{r['title']}\n\n{r['body']}"):
                ch.append("telegram")
            if r["key"].startswith("brief:") and not ch:
                con.execute("UPDATE outbox SET sent_at=datetime('now'), channels='skipped (no telegram)' WHERE key=?", (r["key"],))
                continue
            if (long or not ch) and send_email(cfg, r["title"], r["body"]):
                ch.append("email")
        except Exception as e:
            log(f"  notify: {e}")
            continue
        if ch:
            con.execute("UPDATE outbox SET sent_at=datetime('now'), channels=? WHERE key=?", (",".join(ch), r["key"]))
            log(f"  notify → {','.join(ch)}: {r['title']}")
    con.commit()
