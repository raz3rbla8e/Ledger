"""School-term mode: weekly allowance with overspend carried, split-by-default, the shared house tab and sheet sync.
Run: python -m tests.test_school"""
import sys as _s; [x.reconfigure(encoding="utf-8", errors="replace") for x in (_s.stdout, _s.stderr) if hasattr(x, "reconfigure")]
import json
import os
import sys
import tempfile
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["LEDGER_HOME"] = tmp; os.environ["LEDGER_NO_WATCH"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ledger import api, config, db, house_sync, school  # noqa: E402

cfg = config.load()
cfg["school"].update(start="2027-01-04", end="2027-05-02", weekly=200, plan_end_left=1810)
cfg["house"].update(me="Alex", roommate="Sam")
con = db.connect(Path(tmp) / "ledger.db")
con.execute("INSERT INTO accounts(id, name) VALUES ('card', 'Card')")
N = [0]


def tx(d, amt, cat, merchant="Shop", kind="expense", shared=None):
    N[0] += 1
    con.execute("INSERT INTO transactions(account_id, date, amount, description, merchant, category, kind, cat_source, source, shared) "
                "VALUES ('card',?,?,?,?,?,?,'rule','email',?)", (d, amt, merchant, merchant, cat, kind, shared))
    return con.execute("SELECT max(id) FROM transactions").fetchone()[0]


ok = 0


def check(name, cond, extra=""):
    global ok
    assert cond, f"FAIL {name} {extra}"
    ok += 1
    print("  ✓", name)


# Week 1 (Jan 4–10): groceries $120 split (counts $60), gas $50 mine, rent excluded, coffee $10 split ($5)
g1 = tx("2027-01-05", -120, "Groceries", "No Frills")
tx("2027-01-06", -50, "Gas", "Esso")
tx("2027-01-04", -1850, "Rent", "Landlord", kind="expense")
tx("2027-01-07", -10, "Coffee", "Tims")
# a personal item explicitly un-split
tx("2027-01-08", -90, "Groceries", "Costco", shared=0)
# Week 1 total: 60 + 50 + 5 + 90 = 205 → over by 5
W1 = school.week_spend(con, cfg, date(2027, 1, 4), date(2027, 1, 10))
check("week 1 counts split at half, skips rent", W1[0] == 205, W1[0])
check("buckets", W1[1] == {"Groceries": 150, "Everything else": 50, "Eating out": 5}, W1[1])

T = school.term(con, cfg, date(2027, 1, 12))
check("17 weeks Monday–Sunday", len(T["weeks"]) == 17 and T["weeks"][0]["start"] == "2027-01-04" and T["weeks"][-1]["end"] == "2027-05-02")
check("week 2 shrinks by week 1's overspend", T["weeks"][1]["allowance"] == 195, T["weeks"][1])
check("projection unchanged while next week absorbs it", T["projected_end_left"] == 1810, T["projected_end_left"])

# Week 2: roommate paid hydro $80 for both (my half $40) via the sheet; I spent $100 on a split dinner ($50)
con.execute("INSERT INTO house_entries(ext_id, date, what, amount, paid_by, for_whom, category, type, source) "
            "VALUES ('form:1','2027-01-12','Hydro',80,'Sam','Both','Utilities','Cost','sheet')")
tx("2027-01-13", -100, "Restaurants", "Pho")
C = school.current_week(con, cfg, date(2027, 1, 14))
check("roommate's house cost counts half toward my week", C["spent"] == 90 and C["allowance"] == 195 and C["left"] == 105, (C["spent"], C["left"]))
check("days left / per day", C["days_left"] == 4 and C["per_day"] == 26.25, (C["days_left"], C["per_day"]))
hb = {b["name"]: b for b in C["buckets"]}
check("hydro bucket", hb["Hydro, gas & internet"]["spent"] == 40 and hb["Hydro, gas & internet"]["target"] == 30)

# Underspend in week 2 (spent 90 of 195) is kept: projection rises by 200 − 90 − (week 1's −5) once week 2 is done
T = school.term(con, cfg, date(2027, 1, 19))
check("underspend raises the end-of-term number", T["projected_end_left"] == 1810 - 5 + 110, T["projected_end_left"])
check("week 3 back to the full amount", T["weeks"][2]["allowance"] == 200)

# House tab: I paid groceries 120 split (+60), coffee 10 split (+5), dinner 100 split (+50); Sam paid hydro 80 (−40)
school.refresh_local(con, cfg)
H = school.house(con, cfg)
check("house balance (+ = roommate owes me)", H["balance"] == 75, H["balance"])
ids = {r["ext_id"] for r in con.execute("SELECT ext_id FROM house_entries WHERE source='ledger'")}
check("only split purchases go on the tab", ids == {f"tx:{g1}", f"tx:{g1 + 3}", f"tx:{N[0]}"}, ids)
# un-split the coffee → it leaves the tab
con.execute("UPDATE transactions SET shared=0 WHERE id=?", (g1 + 3,))
school.refresh_local(con, cfg)
check("un-split removes it from the tab", school.house(con, cfg)["balance"] == 70)
# a settle-up from Sam of $70 → square
st = tx("2027-01-15", 70, "House settle-up", "Sam", kind="transfer")
school.refresh_local(con, cfg)
check("settle-up squares the tab", school.house(con, cfg)["balance"] == 0, school.house(con, cfg)["balance"])
check("settle-ups don't count as spending", school.week_spend(con, cfg, date(2027, 1, 11), date(2027, 1, 17))[0] == 90)


# ───────── sync against a fake Apps Script web app ─────────
SHEET = [dict(row=2, date="2027-01-16", what="Dish soap", amount="6.50", paid_by="Sam", for_whom="Both", category="Home Supplies", type="Cost", ext_id="form:abc")]
POSTS = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _out(self, o):
        b = json.dumps(o).encode(); self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        self._out({"ok": "token=secret-token-1234567890ab" in self.path, "entries": SHEET, "error": "bad token"})

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        POSTS.append(b)
        SHEET[:] = [e for e in SHEET if e["ext_id"] not in set(b.get("remove") or [])]
        for e in b["entries"]:
            SHEET.append(dict(e, row=len(SHEET) + 2))
        self._out({"ok": b.get("token") == "secret-token-1234567890ab"})


srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["LEDGER_HOUSE_URL"] = f"https://script.google.com/fake"
os.environ["LEDGER_HOUSE_TOKEN"] = "secret-token-1234567890ab"
real_call = house_sync._call


def local_call(payload=None, timeout=5):  # same code path, but pointed at the fake server instead of Google
    import urllib.request, urllib.parse
    base = f"http://127.0.0.1:{srv.server_address[1]}/exec"
    tok = os.environ["LEDGER_HOUSE_TOKEN"]
    if payload is None:
        r = urllib.request.urlopen(base + "?" + urllib.parse.urlencode({"token": tok, "action": "list"}), timeout=timeout)
    else:
        r = urllib.request.urlopen(urllib.request.Request(base, data=json.dumps(dict(payload, token=tok)).encode()), timeout=timeout)
    out = json.loads(r.read())
    if not out.get("ok"):
        raise RuntimeError(out.get("error"))
    return out


house_sync._call = local_call
R = house_sync.sync(con, cfg)
check("sync pushes my 3 tab rows (2 split + settle-up)", R["pushed"] == 3 and len(POSTS) == 1, R)
check("pull stored the roommate's row", con.execute("SELECT amount, paid_by FROM house_entries WHERE ext_id='form:abc'").fetchone()[:] == (6.5, "Sam"))
R2 = house_sync.sync(con, cfg)
check("second sync sends nothing new", R2["pushed"] == 0 and len(POSTS) == 1, R2)
SHEET[:] = [e for e in SHEET if e["ext_id"] != "form:abc"]
house_sync.sync(con, cfg)
dinner = con.execute("SELECT max(id) FROM transactions WHERE merchant='Pho'").fetchone()[0]
con.execute("UPDATE transactions SET shared=0 WHERE id=?", (dinner,))
house_sync.sync(con, cfg)
check("un-splitting in Ledger takes it off the shared sheet", f"tx:{dinner}" not in {e["ext_id"] for e in SHEET})
check("a row deleted from the sheet disappears here", not con.execute("SELECT 1 FROM house_entries WHERE ext_id='form:abc'").fetchone())
check("address must be Google's", (lambda: (os.environ.__setitem__("LEDGER_HOUSE_URL", "https://evil.example/x"), real_call)[1])() is real_call)
try:
    real_call()
    raise AssertionError("should refuse")
except ValueError:
    check("refuses a non-Google address", True)

# pages render
P = api.week_page(con, cfg, date(2027, 1, 14))
check("week page", P["active"] and P["week"]["n"] == 2)
M = api.month_page(con, cfg, "2027-01")
check("month page", M["active"] and len(M["weeks"]) == 4 and M["budget"] == 800, (len(M["weeks"]), M["budget"]))
check("house page", "balance" in api.house_page(con, cfg))

# before the tab's start date: only purchases you mark as split go on, and the roommate's sheet rows always count
cfg["house"]["start"] = "2027-01-04"
old_default = tx("2026-12-20", -30, "Groceries", "Old shop")           # split by category, but before the start: stays off
old_marked = tx("2026-12-21", -40, "Groceries", "Old marked", shared=1)  # marked split by hand: goes on
school.refresh_local(con, cfg)
ids = {r["ext_id"] for r in con.execute("SELECT ext_id FROM house_entries WHERE source='ledger'")}
check("pre-start: only hand-marked splits go on the tab", f"tx:{old_marked}" in ids and f"tx:{old_default}" not in ids)
con.execute("INSERT INTO house_entries(ext_id, date, what, amount, paid_by, for_whom, category, type, source) "
            "VALUES ('form:old','2026-12-17','Internet',100,'Sam','Both','Internet & Phone','Cost','sheet')")
bal0 = school.house(con, cfg)["balance"]
check("pre-start sheet rows still count", any(e["ext_id"] == "form:old" for e in school.house(con, cfg)["entries"]))
pay_old = tx("2026-12-22", -50, "House settle-up", "Sam", kind="transfer")
school.refresh_local(con, cfg)
check("pre-start pay-back stays off unless marked", school.house(con, cfg)["balance"] == bal0)
con.execute("UPDATE transactions SET shared=1 WHERE id=?", (pay_old,)); school.refresh_local(con, cfg)
check("marked pre-start pay-back counts", school.house(con, cfg)["balance"] == round(bal0 + 50, 2), (bal0, school.house(con, cfg)["balance"]))
con.execute("DELETE FROM transactions WHERE id=?", (pay_old,))
con.execute("DELETE FROM house_entries WHERE ext_id='form:old'"); con.execute("DELETE FROM transactions WHERE id IN (?,?)", (old_default, old_marked))
school.refresh_local(con, cfg)
cfg["house"].pop("start")

# messages
from ledger import notify  # noqa: E402
import datetime as _dt  # noqa: E402
cfg["notify"]["weekly_report"] = "sun 00:00"
con.execute("DELETE FROM house_entries WHERE source='sheet'")
tx("2027-01-27", -170, "Groceries", "Loblaws", shared=0)   # week 4 (Jan 25–31): $170 of $200 → $30 left
notify.detect_school(con, cfg, date(2027, 1, 27))
h = con.execute("SELECT title, body FROM outbox WHERE key LIKE 'headsup:%'").fetchone()
check("heads-up at $40 or less left", h and "$30 left" in h["body"], dict(h) if h else None)
notify.detect_school(con, cfg, date(2027, 1, 28))
check("only one heads-up a week", con.execute("SELECT count(*) FROM outbox WHERE key LIKE 'headsup:%'").fetchone()[0] == 1)
body = notify.school_recap(con, cfg, date(2027, 1, 31))
print(body)
check("recap mentions next week and the April number", "Next week: $200" in body and "End of April" in body)
check("no payday/brief messages in school mode", not con.execute("SELECT 1 FROM outbox WHERE key LIKE 'pay:%' OR key LIKE 'brief:%' OR key LIKE 'big:%'").fetchone())
print(f"\n{ok} checks passed")

# leftover jar, meals out, monthly review
cfg["notify"]["weekly_report"] = "sun 23:59"
T = school.term(con, cfg, date(2027, 2, 1))
J = T["jar"]
check("jar fills from finished weeks under budget", J["earned"] == round(sum(max(0, w["allowance"] - w["spent"]) for w in T["weeks"] if w["done"]), 2) and J["used"] == 0, J)
big = tx("2027-02-02", -120, "Games", "PlayStation")
W0 = school.current_week(con, cfg, date(2027, 2, 3))
con.execute("UPDATE transactions SET from_jar=1 WHERE id=?", (big,))
W1 = school.current_week(con, cfg, date(2027, 2, 3))
check("a jar purchase leaves the week", round(W0["spent"] - W1["spent"], 2) == 120, (W0["spent"], W1["spent"]))
check("…comes out of the jar", W1["term"]["jar"]["used"] == 120 and W1["term"]["jar"]["balance"] == round(J["earned"] - 120, 2))
check("…and still counts against April", round(W0["term"]["projected_end_left"] - W1["term"]["projected_end_left"], 2) == 120,
      (W0["term"]["projected_end_left"], W1["term"]["projected_end_left"]))
tx("2027-02-03", -18, "Restaurants", "Chipotle", shared=0); tx("2027-02-04", -22, "Restaurants", "Pho", shared=0)
W2 = school.current_week(con, cfg, date(2027, 2, 4))
check("meals out counted", {b["name"]: b for b in W2["buckets"]}["Eating out"]["count"] == 2)
body = notify.month_review(con, cfg, "2027-01", date(2027, 2, 1))
print(body)
check("monthly review covers January", body.startswith("January:") and "Where it went" in body and "End of April" in body)
B2 = notify.month_review(con, cfg, "2027-02", date(2027, 3, 1))
check("February review compares with January", "Jan:" in B2, B2)
print(f"\n{ok} checks passed")

# savings from one known balance plus everything after it
cfg["school"]["savings_anchor"] = {"date": "2027-01-01", "amount": 5000}
cfg["school"]["checkpoints"] = {"2027-01-31": 4000, "2027-04-30": 1810}
cfg["school"]["plan_start"] = {"date": "2027-01-04", "amount": 5000}
con.execute("DELETE FROM transactions WHERE date>='2027-01-01'")
tx("2027-01-05", -100, "Groceries", "No Frills")                    # spending: counts
tx("2027-01-06", 3322, "Government & Benefits", "OSAP", kind="income")  # money in: counts
tx("2027-01-07", -500, "Internal Transfer", "To savings", kind="transfer")  # between your accounts: doesn't
tx("2027-01-08", -300, "Investing", "TFSA", kind="transfer")          # out to investing: counts
tx("2027-01-09", 40, "House settle-up", "Sam", kind="transfer")       # roommate paid back: counts
S = school.savings(con, cfg, date(2027, 1, 10))
check("savings = balance + money in and out, ignoring moves between your accounts", S["current"] == 5000 - 100 + 3322 - 300 + 40, S["current"])
check("savings line by day from the term's start", S["series"][0][0] == "2027-01-03" and S["series"][-1] == ["2027-01-10", 7962.0], S["series"][-3:])
plan10 = round(5000 + (4000 - 5000) * 6 / 27, 2)
check("compared with the plan line", S["plan_now"] == plan10 and S["gap"] == round(7962 - plan10, 2) and S["projected_end"] == round(1810 + 7962 - plan10, 2), S)
print(f"\n{ok} checks passed")
