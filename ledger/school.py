"""School term: a fixed amount moved to Spending every week, and no paycheque.

Everything here is worked out from transactions Ledger already reads plus the shared house sheet. No account
balances are needed: the plan's end-of-term figure is a number you give Ledger once, and the only thing that can
move it is how each week actually goes.

  week's allowance  = weekly amount − whatever last week went over by (never topped up, never carried up)
  week's spending   = your everyday purchases (split ones count half) + your half of what the roommate paid
                      for the house, from the shared sheet
  bills             = rent, the line of credit and subscriptions come out of Savings on their own, so they are
                      left out of the week entirely
"""
from datetime import date, timedelta

from .insights import SPEND_KINDS

OTHER = "Everything else"


def _d(s):
    return s if isinstance(s, date) else date.fromisoformat(str(s)[:10])


def settings(cfg):
    return cfg.get("school") or {}


def active(cfg, today=None):
    s = settings(cfg)
    return bool(s.get("start"))


def term_bounds(cfg):
    s = settings(cfg)
    start = _d(s["start"])
    start -= timedelta(days=start.weekday())  # weeks run Monday to Sunday
    end = _d(s["end"]) if s.get("end") else start + timedelta(weeks=17) - timedelta(days=1)
    return start, end


def weeks(cfg):
    start, end = term_bounds(cfg)
    out, w = [], start
    while w <= end:
        out.append((w, w + timedelta(days=6)))
        w += timedelta(days=7)
    return out


def bucket_of(cfg, category):
    return (settings(cfg).get("buckets") or {}).get(category or "", OTHER)


def default_shared(cfg, category):
    return (category or "") in set(settings(cfg).get("split_by_default") or [])


def is_shared(cfg, row):
    v = row["shared"] if "shared" in row.keys() else None
    return bool(v) if v is not None else default_shared(cfg, row["category"])


def _names(cfg):
    h = cfg.get("house") or {}
    return h.get("me") or "Me", h.get("roommate") or ""


# ───────── what counts toward the week ─────────

def everyday_rows(con, cfg, start, end):
    aside = list(settings(cfg).get("set_aside") or [])
    q = ",".join("?" * len(aside)) or "''"
    return con.execute(
        f"""SELECT t.*, a.name account_name FROM transactions t LEFT JOIN accounts a ON a.id=t.account_id
            WHERE t.kind IN {SPEND_KINDS} AND t.date>=? AND t.date<=? AND COALESCE(t.category,'') NOT IN ({q})
            ORDER BY t.date DESC, t.id DESC""", (str(start), str(end), *aside)).fetchall()


def roommate_rows(con, cfg, start, end):
    """House costs the roommate paid (from the sheet) that are partly or fully yours."""
    me, them = _names(cfg)
    if not them:
        return []
    out = []
    for r in con.execute("SELECT * FROM house_entries WHERE source='sheet' AND type='Cost' AND paid_by=? AND date>=? AND date<=? "
                         "ORDER BY date DESC, id DESC", (them, str(start), str(end))):
        share = r["amount"] / 2 if (r["for_whom"] or "Both") == "Both" else r["amount"] if r["for_whom"] == me else 0
        if share:
            out.append((r, round(share, 2)))
    return out


def items(con, cfg, start, end):
    """Every purchase that counts toward a week, with what it costs you."""
    out = []
    for t in everyday_rows(con, cfg, start, end):
        sh = is_shared(cfg, t)
        cost = round(-t["amount"] * (0.5 if sh else 1), 2)
        out.append(dict(id=t["id"], date=t["date"], what=t["merchant"] or t["counterparty"] or t["description"], category=t["category"],
                        bucket=bucket_of(cfg, t["category"]), amount=round(-t["amount"], 2), cost=cost, shared=sh,
                        shared_set=t["shared"] is not None, kind=t["kind"], source="bank", account=t["account_name"],
                        from_jar=bool(t["from_jar"]) if "from_jar" in t.keys() else False))
    me, them = _names(cfg)
    for r, share in roommate_rows(con, cfg, start, end):
        out.append(dict(id=None, house_id=r["id"], date=r["date"], what=r["what"] or "House", category=r["category"],
                        bucket=bucket_of(cfg, r["category"]), amount=round(r["amount"], 2), cost=share, shared=(r["for_whom"] or "Both") == "Both",
                        kind="expense", source="house", paid_by=them))
    out.sort(key=lambda x: (x["date"], x["id"] or 0), reverse=True)
    return out


def week_spend(con, cfg, start, end):
    """Spent, by bucket, and every item. Things paid from the leftover jar are listed but don't count toward the week."""
    it = items(con, cfg, start, end)
    by = {}
    for x in it:
        if x.get("from_jar"):
            continue
        by[x["bucket"]] = round(by.get(x["bucket"], 0) + x["cost"], 2)
    return round(sum(x["cost"] for x in it if not x.get("from_jar")), 2), by, it


def counts(it):
    """How many times per bucket (purchases, not refunds); for eating out this is meals out."""
    c = {}
    for x in it:
        if x["cost"] > 0 and not x.get("from_jar") and x["source"] == "bank":
            c[x["bucket"]] = c.get(x["bucket"], 0) + 1
    return c


def jar(con, cfg, rows, today):
    """The leftover jar: what finished weeks came in under budget by, minus what you've paid for out of it."""
    start, end = term_bounds(cfg)
    earned = round(sum(max(0.0, w["allowance"] - w["spent"]) for w in rows if w["done"]), 2)
    used_items = [x for x in items(con, cfg, start, min(end, today)) if x.get("from_jar")]
    used = round(sum(x["cost"] for x in used_items), 2)
    return dict(earned=earned, used=used, balance=round(earned - used, 2), items=used_items,
                weeks_under=sum(1 for w in rows if w["done"] and w["spent"] < w["allowance"]))


# ───────── the term, week by week ─────────

def term(con, cfg, today=None):
    today = _d(today or date.today())
    s = settings(cfg)
    weekly = float(s.get("weekly", 200))
    targets = s.get("targets") or {}
    carry = s.get("carry_overspend", True)
    rows, owed = [], 0.0
    for i, (a, b) in enumerate(weeks(cfg)):
        allowance = round(weekly - owed, 2)
        started = a <= today
        spent, by, _ = week_spend(con, cfg, a, b) if started else (0.0, {}, [])
        done = b < today
        over = round(max(0.0, spent - allowance), 2)
        rows.append(dict(n=i + 1, start=str(a), end=str(b), allowance=allowance, spent=spent, left=round(allowance - spent, 2),
                         over=over, carried_in=round(owed, 2), by=by, done=done, current=a <= today <= b, future=not started))
        if started:
            owed = over if carry else 0.0
    # What's left at the end of the term if every week from here spends exactly its allowance. All the money is
    # moved weekly no matter what, so the end figure only moves by (weekly − spent) per week; an overspend is
    # taken back by the next week's smaller allowance, so it only costs you if there's no week left to take it.
    base = float(s.get("plan_end_left") or 0)
    started = [w for w in rows if not w["future"]]
    vs_plan = 0.0
    for w in started:
        eff = w["spent"] if w["done"] else max(w["spent"], w["allowance"])
        vs_plan += weekly - eff
    if carry and started and len(started) < len(rows):
        w = started[-1]
        vs_plan += max(0.0, (w["spent"] if w["done"] else max(w["spent"], w["allowance"])) - w["allowance"])
    J = jar(con, cfg, rows, today)
    vs_plan -= J["used"]   # jar purchases are real money, they just don't count against a week
    projected = round(base + vs_plan, 2)
    return dict(weekly=weekly, targets=targets, weeks=rows, plan_end_left=base, projected_end_left=projected, jar=J,
                vs_plan=round(vs_plan, 2), start=rows[0]["start"] if rows else None, end=rows[-1]["end"] if rows else None)


# ───────── Savings: one known balance, then every dollar in and out after it ─────────

POOL_TRANSFERS = ("Investing", "House settle-up")   # transfers that really leave or join your money; the rest move between your own accounts


def savings(con, cfg, today=None):
    """Your money over the term, from one balance you gave Ledger plus everything after it.

    Purchases count the day you make them (card included, so paying the card off later changes nothing), money moved
    between your own accounts doesn't count, and money sent to investing or to/from your roommate does."""
    today = _d(today or date.today())
    s = settings(cfg)
    a = s.get("savings_anchor") or {}
    if not a.get("date") or a.get("amount") is None:
        return None
    ad, amt = _d(a["date"]), float(a["amount"])
    cats = list(s.get("pool_transfers") or POOL_TRANSFERS)
    q = ",".join("?" * len(cats))
    flows = {r[0]: r[1] for r in con.execute(
        f"""SELECT date, round(sum(amount), 2) FROM transactions WHERE date>? AND date<=? AND (kind!='transfer' OR category IN ({q}))
            GROUP BY date""", (str(ad), str(today), *cats))}
    ts, te = term_bounds(cfg)
    series, bal, d = [], amt, ad
    while d <= min(today, te):
        bal += flows.get(str(d), 0.0) if d > ad else 0.0
        if d >= ts - timedelta(days=1):
            series.append([str(d), round(bal, 2)])
        d += timedelta(days=1)
    current = round(amt + sum(flows.values()), 2)
    # the plan line: an optional starting point, then the checkpoints
    pts = sorted((str(k), float(v)) for k, v in (s.get("checkpoints") or {}).items())
    ps = s.get("plan_start") or {}
    if ps.get("date") and ps.get("amount") is not None:
        pts = sorted([(str(ps["date"]), float(ps["amount"]))] + pts)
    plan_now = _interp(pts, today)
    gap = round(current - plan_now, 2) if plan_now is not None else None
    end_plan = pts[-1][1] if pts else None
    return dict(current=current, anchor=dict(date=str(ad), amount=amt), series=series, plan=pts, plan_now=plan_now,
                gap=gap, projected_end=round(end_plan + gap, 2) if gap is not None and end_plan is not None else None,
                end_plan=end_plan, end_date=pts[-1][0] if pts else str(te), start=str(ts), term_end=str(te))


def _interp(pts, d):
    d = str(d)
    if not pts or d < pts[0][0]:
        return None
    for (d0, v0), (d1, v1) in zip(pts, pts[1:]):
        if d0 <= d <= d1:
            a, b, x = _d(d0), _d(d1), _d(d)
            return round(v0 + (v1 - v0) * ((x - a).days / max(1, (b - a).days)), 2)
    return pts[-1][1]


def streak(rows):
    n = 0
    for w in reversed([w for w in rows if w["done"]]):
        if w["spent"] <= w["allowance"]:
            n += 1
        else:
            break
    return n


def current_week(con, cfg, today=None):
    today = _d(today or date.today())
    T = term(con, cfg, today)
    W = T["weeks"]
    if not W:
        return None
    cur = next((w for w in W if w["current"]), None)
    before = today < _d(W[0]["start"])
    if cur is None:
        cur = W[0] if before else W[-1]
    a, b = _d(cur["start"]), _d(cur["end"])
    spent, by, it = week_spend(con, cfg, a, b) if not before else (0.0, {}, [])
    targets = T["targets"]
    names = list(targets) + sorted(k for k in by if k not in targets)
    days_left = (b - today).days + 1 if a <= today <= b else 7 if before else 0
    cnt = counts(it)
    buckets = [dict(name=n, target=float(targets.get(n, 0)), spent=by.get(n, 0.0), left=round(float(targets.get(n, 0)) - by.get(n, 0.0), 2),
                    count=cnt.get(n, 0)) for n in names]
    left = round(cur["allowance"] - spent, 2)
    return dict(cur, weekly=T["weekly"], savings=savings(con, cfg, today), streak=streak(W), spent=spent, left=left, buckets=buckets, items=it, days_left=days_left, before_term=before,
                per_day=round(max(0.0, left) / days_left, 2) if days_left else 0.0, term=dict((k, v) for k, v in T.items() if k != "weeks"),
                weeks=W, checkpoints=settings(cfg).get("checkpoints") or {})


def month_view(con, cfg, month, today=None):
    """A calendar month of the term: each week that touches it, and spending by bucket for the days in it."""
    y, m = map(int, month.split("-"))
    first = date(y, m, 1)
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    ts, te = term_bounds(cfg)
    first, last = max(first, ts), min(last, te)   # only the part of the month that's in the term
    if first > last:
        first = last = max(first, last)
    spent, by, it = week_spend(con, cfg, first, min(last, today or date.today()))
    T = term(con, cfg, today)
    wk = [w for w in T["weeks"] if _d(w["end"]) >= first and _d(w["start"]) <= last]
    targets = T["targets"]
    days = (last - first).days + 1
    names = list(targets) + sorted(k for k in by if k not in targets)
    cnt = counts(it)
    buckets = [dict(name=n, target=round(float(targets.get(n, 0)) * days / 7, 2), spent=by.get(n, 0.0), count=cnt.get(n, 0)) for n in names]
    top = {}
    for x in it:
        if x.get("from_jar"):
            continue
        top.setdefault(x["what"] or "?", [0, 0])
        top[x["what"] or "?"][0] += x["cost"]
        top[x["what"] or "?"][1] += 1
    top = sorted(([k, round(v[0], 2), v[1]] for k, v in top.items()), key=lambda r: -r[1])[:10]
    return dict(month=month, spent=spent, budget=round(T["weekly"] * days / 7, 2), buckets=buckets, weeks=wk, top=top,
                items=it, term=dict((k, v) for k, v in T.items() if k != "weeks"), checkpoints=settings(cfg).get("checkpoints") or {})


# ───────── the shared house tab ─────────

def house_start(cfg):
    h = cfg.get("house") or {}
    return str(h.get("start") or settings(cfg).get("start") or "2000-01-01")


def desired_ledger_entries(con, cfg):
    """Your bank purchases that should be on the shared sheet: split ones, plus settle-up e-transfers."""
    me, them = _names(cfg)
    if not them:
        return {}
    start = house_start(cfg)
    out = {}
    aside = list(settings(cfg).get("set_aside") or [])
    # From the start date on, splitting is automatic (by category, with your one-tap changes). Before it, only what
    # you mark as split yourself goes on the tab: older purchases were settled the old way unless you say otherwise.
    for t in everyday_rows(con, cfg, "2000-01-01", "9999-12-31"):
        if t["category"] in aside:
            continue
        if not (is_shared(cfg, t) if t["date"] >= start else t["shared"] == 1):
            continue
        out[f"tx:{t['id']}"] = dict(ext_id=f"tx:{t['id']}", date=t["date"], what=t["merchant"] or t["description"] or "", amount=round(-t["amount"], 2),
                                    paid_by=me, for_whom="Both", category=t["category"] or "", type="Cost", source="ledger", tx_id=t["id"])
    # pay-backs: automatic from the start date; before it, only ones marked as being for the tab (shared=1)
    for t in con.execute("SELECT * FROM transactions WHERE category='House settle-up' AND (date>=? OR shared=1)", (start,)):
        payer = them if t["amount"] > 0 else me   # money in = they paid you back; money out = you paid them
        out[f"tx:{t['id']}"] = dict(ext_id=f"tx:{t['id']}", date=t["date"], what="E-transfer", amount=round(abs(t["amount"]), 2), paid_by=payer,
                                    for_whom=me if payer == them else them, category="", type="Settle-up", source="ledger", tx_id=t["id"])
    return out


def refresh_local(con, cfg):
    """Keep the ledger-sourced house rows in step with transactions (works with or without the sheet)."""
    want = desired_ledger_entries(con, cfg)
    have = {r["ext_id"]: dict(r) for r in con.execute("SELECT * FROM house_entries WHERE source='ledger'")}
    changed = []
    for k, e in want.items():
        h = have.get(k)
        if not h or any(str(h.get(f)) != str(e[f]) for f in ("date", "what", "amount", "paid_by", "for_whom", "category", "type")):
            con.execute("""INSERT INTO house_entries(ext_id, date, what, amount, paid_by, for_whom, category, type, source, tx_id, updated_at)
                           VALUES (:ext_id,:date,:what,:amount,:paid_by,:for_whom,:category,:type,:source,:tx_id,datetime('now'))
                           ON CONFLICT(ext_id) DO UPDATE SET date=excluded.date, what=excluded.what, amount=excluded.amount, paid_by=excluded.paid_by,
                           for_whom=excluded.for_whom, category=excluded.category, type=excluded.type, updated_at=datetime('now')""", e)
            changed.append(e)
    gone = [k for k in have if k not in want]
    for k in gone:
        con.execute("DELETE FROM house_entries WHERE ext_id=?", (k,))
    con.commit()
    return changed, gone


def house(con, cfg):
    me, them = _names(cfg)
    start = house_start(cfg)
    # everything on the tab counts, whatever its date: the roommate's sheet rows, and your rows (which already follow the
    # start-date rule above)
    rows = [dict(r) for r in con.execute("SELECT * FROM house_entries ORDER BY date DESC, id DESC")]
    bal = 0.0   # + means the roommate owes you
    for r in rows:
        a = r["amount"]
        if r["type"] == "Settle-up":
            bal += a if r["paid_by"] == me else -a
            r["effect"] = round(a if r["paid_by"] == me else -a, 2)
            continue
        fw = r["for_whom"] or "Both"
        mine = a / 2 if fw == "Both" else a if fw == me else 0
        theirs = a - mine
        eff = theirs if r["paid_by"] == me else -mine
        bal += eff
        r["effect"] = round(eff, 2)
    month = date.today().isoformat()[:7]
    spent_month = round(sum(r["amount"] for r in rows if r["type"] == "Cost" and r["date"][:7] == month), 2)
    since = min([start] + [r["date"] for r in rows])
    return dict(me=me, roommate=them, balance=round(bal, 2), entries=rows[:200], start=since, month_total=spent_month,
                connected=__import__("ledger.house_sync", fromlist=["x"]).configured(), last_sync=None)
