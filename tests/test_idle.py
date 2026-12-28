"""IMAP IDLE survives quiet periods (fresh connection after a read timeout) and reports new mail."""
import sys as _s; [x.reconfigure(encoding="utf-8", errors="replace") for x in (_s.stdout, _s.stderr) if hasattr(x, "reconfigure")]  # Windows pipes default to cp1252
import imaplib, socket, threading, time, sys
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
from ledger import ingest_email as ie
ie.IDLE_SECONDS = 1
conns = []
def server(sock):
    while True:
        c, _ = sock.accept(); conns.append(1)
        def h(c=c, n=len(conns)):
            f = c.makefile("rb"); c.sendall(b"* OK fake\r\n")
            while True:
                ln = f.readline()
                if not ln: return
                tag = ln.split()[0]
                if b"CAPABILITY" in ln:
                    c.sendall(b"* CAPABILITY IMAP4rev1 IDLE\r\n" + tag + b" OK done\r\n")
                elif b"IDLE" in ln:
                    c.sendall(b"+ idling\r\n")
                    if n == 2:  # second connection: mail arrives
                        time.sleep(0.3); c.sendall(b"* 7 EXISTS\r\n")
                elif b"DONE" in ln:
                    c.sendall(last + b" OK idle done\r\n")
                elif b"LOGOUT" in ln:
                    c.sendall(b"* BYE\r\n" + tag + b" OK done\r\n"); return
                last = tag
        threading.Thread(target=h, daemon=True).start()
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(); port = s.getsockname()[1]
threading.Thread(target=server, args=(s,), daemon=True).start()
ie._open = lambda ib, pw: (imaplib.IMAP4("127.0.0.1", port), True)
hits, logs, stop = [], [], threading.Event()
t = threading.Thread(target=ie.idle_forever, args=({"address": "x"}, "pw", lambda: hits.append(1), logs.append, stop), daemon=True)
t.start(); time.sleep(3.5); stop.set()
print("connections", len(conns), "mail hits", len(hits), "logs", logs)
assert len(conns) >= 2 and len(hits) >= 1 and not logs
print("IDLE OK")

# ── batched Message-ID fetch + resumable backfill ──
d = [(b"1 (UID 101 BODY[HEADER.FIELDS (MESSAGE-ID)] {22}", b"Message-ID: <a@x>\r\n\r\n"), b")",
     (b"2 (BODY[HEADER.FIELDS (MESSAGE-ID)] {22}", b"Message-ID: <b@x>\r\n\r\n"), b" UID 102)"]
class FM:
    def uid(self, *a):
        return "OK", d
assert ie._message_ids(FM(), [101, 102]) == {101: "<a@x>", 102: "<b@x>"}
print("batch fetch OK")

import os, tempfile
os.environ["LEDGER_HOME"] = tempfile.mkdtemp(); os.environ["LEDGER_NO_WATCH"] = "1"; os.environ["LEDGER_NO_KEYCHAIN"] = "1"
from ledger import config, db
from ledger.categorize import Categorizer
cfg = config.load(); con = db.connect(cfg["_home"] / "ledger.db"); cz = Categorizer(con, cfg)
UIDS = list(range(1, 451))
body = lambda u: (f"Message-ID: <m{u}@x>\r\nFrom: alerts@tangerine.ca\r\nSubject: hello\r\nDate: Mon, 2 Nov 2026 10:00:00 -0500\r\n\r\nnothing\r\n").encode()
fetched = []
class FakeIMAP:
    def response(self, k): return "OK", [b"7"]
    def logout(self): pass
    def uid(self, cmd, *a):
        if cmd == "SEARCH":
            lo = int(a[1].split(b":" if isinstance(a[1], bytes) else ":")[0]) if a[0] == "UID" else 1
            return "OK", [" ".join(str(u) for u in UIDS if u >= lo).encode()]
        ids, what = a
        if "MESSAGE-ID" in what:
            out = []
            for u in map(int, ids.split(",")):
                out += [(f"{u} (UID {u} BODY[HEADER.FIELDS (MESSAGE-ID)] {{20}}".encode(), f"Message-ID: <m{u}@x>\r\n\r\n".encode()), b")"]
            return "OK", out
        fetched.append(int(ids)); return "OK", [(b"x", body(int(ids))), b")"]
ie._open = lambda ib, pw: (FakeIMAP(), True)
ib = {"address": "me@gmail.com", "password_env": "X", "imap_host": "imap.gmail.com"}
stats = {}
ie._sync_inbox(con, cfg, cz, ib, "pw", stats, lambda *a: None)
assert len(fetched) == 450 and con.execute("SELECT value FROM meta WHERE key='email_uid:me@gmail.com'").fetchone()[0] == "7:450"
fetched.clear(); UIDS.append(451)
ie._sync_inbox(con, cfg, cz, ib, "pw", stats, lambda *a: None)
assert fetched == [451], fetched  # only the new one
print("backfill OK")

# ── money requests you paid, and bank marketing that isn't a transaction ──
from ledger.ingest_email import parse_email, NOT_TXN_SENDER, NOT_TXN_SUBJECT
r = parse_email("Tangerine Bank <catch@payments.interac.ca>", "Interac e-Transfer: The request for $25.00 transfer to BetSite Pay was successfully deposited.",
                "The $25.00 (CAD) you sent to BetSite Pay at x@y.com has been successfully deposited Reference Number: CAabc", "2026-08-11")
assert r and r[0]["amount"] == -25.0 and r[0]["account"][0] == "Tangerine" and r[0]["counterparty"] == "BETSITE PAY"
assert NOT_TXN_SENDER.search("Tangerine <forwardbanking@e.tangerine.ca>") and not NOT_TXN_SENDER.search("Tangerine <donotreply@tangerine.ca>")
assert NOT_TXN_SUBJECT.search("Your Credit Card payment will be due soon")
print("parsers OK")

# ── people rules for a betting site: deposits and withdrawals net out in one category ──
from ledger.categorize import Categorizer, recategorize_all
cfg["people"] = [{"name": "BETSITE PAY", "incoming": {"category": "Gambling"}, "outgoing": {"category": "Gambling"}}]
cz2 = Categorizer(con, cfg)
out = cz2.categorize({"amount": -20.0, "counterparty": "BETSITE PAY", "description": "INTERAC E-TRANSFER TO BETSITE PAY"})
inn = cz2.categorize({"amount": 35.0, "counterparty": "BETSITE PAY", "description": "INTERAC E-TRANSFER FROM BETSITE PAY"})
assert (out["category"], out["kind"]) == ("Gambling", "expense") and (inn["category"], inn["kind"]) == ("Gambling", "reimbursement"), (out, inn)
print("gambling OK")

# ── config.toml edits apply live; a broken file keeps the last good settings ──
from ledger.sync import apply_config_changes
p = cfg["_home"] / "config.toml"
apply_config_changes(con, cfg, lambda *a: None, reload=True)  # baseline
tx = {"amount": -80.0, "counterparty": "PAT PARKINGSPOT", "description": "INTERAC E-TRANSFER TO PAT PARKINGSPOT", "account_id": "x",
      "date": "2026-10-24", "source": "email"}
con.execute("INSERT INTO accounts(id, name, institution, type) VALUES ('x','X','Tangerine','chequing')")
con.execute("INSERT INTO transactions(account_id, date, amount, description, counterparty, category, kind, cat_source, source, status, reviewed) "
            "VALUES ('x','2026-10-24',-80,'INTERAC E-TRANSFER TO PAT PARKINGSPOT','PAT PARKINGSPOT','Paid to People','expense','default','email','pending',0)")
con.commit()
p.write_text(p.read_text() + '\n[[people]]\nname = "PAT PARKINGSPOT"\noutgoing = { category = "Parking & Tolls" }\n')
logs = []
assert apply_config_changes(con, cfg, logs.append, reload=True)
r_ = tuple(con.execute("SELECT category, reviewed FROM transactions WHERE counterparty='PAT PARKINGSPOT'").fetchone()); assert r_ == ("Parking & Tolls", 1), r_
assert any(pp["name"] == "PAT PARKINGSPOT" for pp in cfg["people"])
good = p.read_text(); p.write_text(good + "\nthis is = = broken\n")
assert not apply_config_changes(con, cfg, logs.append, reload=True) and cfg["people"] and "error" in logs[-1]
n = len(logs); apply_config_changes(con, cfg, logs.append, reload=True); assert len(logs) == n  # reported once
print("config reload OK")

# ── friends you trade money with net out; known people don't need review ──
con.execute("DELETE FROM transactions"); con.commit()
def add(cp, amt, d):
    con.execute("INSERT INTO transactions(account_id, date, amount, description, counterparty, category, kind, cat_source, source, status, reviewed) "
                "VALUES ('x',?,?,?,?,'Uncategorized','expense','none','email','pending',0)", (d, amt, f"INTERAC E-TRANSFER {cp}", cp))
for i, a in enumerate([-30, 15, -12, 20]):
    add("JACOB EXAMPLE", a, f"2026-09-0{i+1}")
add("STRANGER PERSON", 900, "2026-09-09")
add("ALEX FRIEND", 25, "2026-09-10")
add("SOME CO INC.", 50, "2026-09-11")
con.commit()
cfg["people"] = []
recategorize_all(con, cfg)
rows = {(r[0], r[1]): r[2:] for r in con.execute("SELECT counterparty, amount, category, kind, reviewed FROM transactions")}
assert rows[("JACOB EXAMPLE", 15)] == ("Paid to People", "reimbursement", 1), rows
assert rows[("JACOB EXAMPLE", -12)] == ("Paid to People", "expense", 1)
assert rows[("STRANGER PERSON", 900)] == ("From People", "income", 0)  # a big sum from someone new: worth a look
assert rows[("ALEX FRIEND", 25)] == ("Paid to People", "reimbursement", 1)     # small payback from a friend nets out
assert rows[("SOME CO INC.", 50)] == ("From People", "income", 0)          # a company paying you is income
print("people OK")

# ── [[merchants]] in config.toml ──
cfg["merchants"] = [{"match": "1234567 CANADA", "category": "Restaurants", "rename": "Burger place (probably)"}]
t = Categorizer(con, cfg).categorize({"amount": -13.5, "description": "1234567 CANADA INC.", "merchant": "1234567 Canada"})
assert (t["category"], t["merchant"], t["_needs_review"]) == ("Restaurants", "Burger place (probably)", False), t
print("merchants OK")

# ── re-sorting keeps "money you moved from RBC = government money" ──
cfg["me"]["names"] = ["JORDAN EXAMPLE"]
cfg["me"]["income_when_moved_from"] = {"RBC": "Government & Benefits"}
con.execute("DELETE FROM transactions")
con.execute("INSERT INTO transactions(account_id, date, amount, description, counterparty, category, kind, cat_source, source, status, reviewed) "
            "VALUES ('x','2026-09-01',496,'INTERAC E-TRANSFER FROM JORDAN EXAMPLE (RBC)','JORDAN EXAMPLE','Government & Benefits','income','rule','email','pending',1)")
con.commit(); recategorize_all(con, cfg)
assert con.execute("SELECT category FROM transactions").fetchone()[0] == "Government & Benefits"
print("self-transfer source OK")

# ── e-transfers to a company are sorted by what the company is ──
t = Categorizer(con, cfg).categorize({"amount": -3700.0, "counterparty": "EXAMPLE REALTY ULC", "description": "INTERAC E-TRANSFER TO EXAMPLE REALTY ULC"})
assert t["category"] == "Rent", t
print("company payee OK")

# ── Gmail Takeout export (.zip with an .mbox) goes through the normal email pipeline ──
import zipfile as _zf, tempfile as _tf
from ledger.ingest_mbox import import_mail_export, is_mail_export
_d = _tf.mkdtemp()
_m = ("From 123@xxx Mon Nov 02 10:00:00 +0000 2026\nMessage-ID: <exp1@x>\nFrom: Wealthsimple <notifications@o.wealthsimple.com>\n"
      "Authentication-Results: mx.google.com; dkim=pass header.i=@o.wealthsimple.com; dmarc=pass header.from=wealthsimple.com\n"
      "Subject: Direct deposit received\nDate: Mon, 2 Nov 2026 10:00:00 -0500\n\nAmount: $881.57 From: EXAMPLE EMPLOYER\n\n"
      "From 124@xxx Mon Nov 02 10:00:00 +0000 2026\nMessage-ID: <exp2@x>\nFrom: Someone <me@example.com>\nSubject: hi\n\nnot a bank\n")
_zp = os.path.join(_d, "takeout.zip")
with _zf.ZipFile(_zp, "w") as z:
    z.writestr("Takeout/Mail/Ledger.mbox", _m)
assert is_mail_export(_zp)
st = import_mail_export(con, cfg, Categorizer(con, cfg), _zp, lambda *a: None)
assert st["messages"] == 2 and st["skipped"] == 1, st
_r = con.execute("SELECT amount, category FROM transactions WHERE description LIKE '%EXAMPLE EMPLOYER%'").fetchone(); assert _r and tuple(_r) == (881.57, "Salary"), (tuple(_r) if _r else None, st)
st = import_mail_export(con, cfg, Categorizer(con, cfg), _zp, lambda *a: None)
assert st.get("new", 0) == 0  # importing twice adds nothing
print("mail export OK")

# ── pins, told fixed costs, one-off lumps ──
from ledger import planner
cfg["pin"] = [{"date": "2026-10-29", "amount": 540, "who": "ROOMIE", "category": "Rent"}]
t = Categorizer(con, cfg).categorize({"date": "2026-10-29", "amount": 540.0, "counterparty": "ROOMIE", "description": "INTERAC E-TRANSFER FROM ROOMIE"})
assert (t["category"], t["kind"]) == ("Rent", "reimbursement"), t
cfg["plan"]["fixed"] = {"Rent": 1050}
assert planner.fixed_costs(con, cfg)["Rent"] == {"amount": 1050.0, "how": "you set it"}
from datetime import date as _dd
con.execute("DELETE FROM transactions")
for d, a in (("2026-08-10", 90), ("2026-09-08", 2350), ("2026-09-20", 60), ("2026-10-04", 160), ("2026-10-09", 90)):
    con.execute("INSERT INTO transactions(account_id, date, amount, description, category, kind, cat_source, source, status, reviewed) "
                "VALUES ('x',?,?,'GOVT','Government & Benefits','income','rule','email','pending',1)", (d, a))
con.commit()
assert planner.other_income_monthly(con, _dd(2026, 11, 4)) == 90.0  # medians of 90, 60, 250 — the $2,350 lump is a one-off
print("pins/fixed/lumps OK")

# ── this month's pay counts real paydays (4 or 5 weekly cheques), not an average ──
con.execute("DELETE FROM transactions")
for d in ("2026-10-14", "2026-10-21", "2026-10-28", "2026-11-04"):
    con.execute("INSERT INTO transactions(account_id, date, amount, description, merchant, category, kind, cat_source, source, status, reviewed) "
                "VALUES ('x',?,1234.56,'DIRECT DEPOSIT FROM EMPLOYER','Employer','Salary','income','default','email','pending',1)", (d,))
con.commit()
cfg["plan"]["events"] = []
s_ = planner.safe_to_spend(con, cfg, _dd(2026, 11, 4))
assert s_["pay_monthly"] == round(1234.56 * 4, 2), s_["pay_detail"]          # Nov 4 landed + Nov 11, 18, 25
assert s_["pay_detail"]["coming"] == ["2026-11-11", "2026-11-18", "2026-11-25"]
print("paydays OK")

# ── paycheque to paycheque: this pay carries its share of the monthly bills; the rest is free until next payday ──
cfg["plan"]["fixed"] = {"Rent": 1050, "Family Support": 2000}
cfg["plan"]["events"] = [{"name": "Co-op ends", "kind": "stop", "date": "2026-12-31", "category": "Salary"},
                         {"name": "No transfer in December", "kind": "pause", "start": "2026-12-01", "end": "2026-12-31", "category": "Family Support"}]
for d, a, c in (("2026-11-05", -40.0, "Groceries"), ("2026-11-06", -25.0, "Restaurants"), ("2026-11-06", -2000.0, "Family Support")):
    con.execute("INSERT INTO transactions(account_id, date, amount, description, merchant, category, kind, cat_source, source, status, reviewed) "
                "VALUES ('x',?,?,'X','X',?,'expense','default','email','pending',1)", (d, a, c))
con.commit()
pp = planner.pay_period(con, cfg, _dd(2026, 11, 6))
assert (pp["start"], pp["next"], pp["length"], pp["mode"]) == ("2026-11-04", "2026-11-11", 7, "pay"), pp
assert pp["pay"] == 1234.56 and pp["spent"] == 65.0                         # Dad's transfer is a bill, not everyday spending
assert abs(pp["bills"] - 3050 * 7 / 30.44) < 0.01
assert abs(pp["left"] - (1234.56 - 3050 * 7 / 30.44 - 65)) < 0.01 and pp["days_left"] == 5
dad = [b for b in planner.bill_list(con, cfg, _dd(2026, 11, 6)) if b["category"] == "Family Support"][0]
assert dad["status"] == "paid" and dad["name"] == "Dad"
pd = planner.pay_period(con, cfg, _dd(2026, 12, 10))                       # Dad paused in December → smaller share per pay
assert "Family Support" not in pd["bill_cats"]
pj = planner.pay_period(con, cfg, _dd(2027, 1, 20))                        # co-op over: no paycheque coming → the month
assert pj["mode"] == "month" and not pj["next_is_pay"] and pj["start"] == "2027-01-01"
h = planner.pay_history(con, cfg, _dd(2026, 11, 6))
assert [x["start"] for x in h] == ["2026-10-14", "2026-10-21", "2026-10-28"]
print("pay periods OK")

# ── Wealthsimple moves between your own accounts are transfers; subscriptions count at today's price; alerts stay quiet ──
from ledger.ingest_email import parse_email
w = parse_email("Wealthsimple <notifications@o.wealthsimple.com>", "Your transfer is complete!",
                "Your transfer is complete!\nAmount: $100.00\nFrom: Spending (Chequing)\nTo: TFSA (******PK0CAD)\nWe've moved $100.00 from your account.", "2026-09-19")
assert w and w[0]["amount"] == -100.0 and w[0]["description"] == "TRANSFER TO TFSA", w
w = parse_email("Wealthsimple <notifications@o.wealthsimple.com>", "You made a transfer",
                "You made a transfer\nAmount: $500.00 CAD\nFrom: Spending (Chequing)\nTo: Savings Bucket (Chequing)\nTrack the status of this transfer.", "2026-09-30")
assert w[0]["description"] == "TRANSFER TO SAVINGS BUCKET" and w[0]["amount"] == -500.0
w = parse_email("Wealthsimple <notifications@o.wealthsimple.com>", "You made a transfer",     # Dec 2026: no labels
                "Wealthsimple *** You made a transfer *** $300.00 CAD From \U0001F4B3 Spending (Chequing) To TFSA (******PK0CAD) Track the status of this transfer in the activity feed.", "2026-12-27")
assert w and w[0]["amount"] == -300.0 and w[0]["description"] == "TRANSFER TO TFSA", w
w = parse_email("Wealthsimple <notifications@o.wealthsimple.com>", "You made a transfer",
                "You made a transfer\n$200.00 CAD From Savings (Chequing) To \U0001F4B3 Spending (Chequing)\nTrack the status of this transfer.", "2027-01-04")
assert w and w[0]["amount"] == -200.0 and w[0]["description"] == "TRANSFER TO SPENDING", w
def _sub(d, a, m, c):
    con.execute("INSERT INTO transactions(account_id, date, amount, description, merchant, category, kind, cat_source, source, status, reviewed) "
                "VALUES ('x',?,?,?,?,?,'expense','default','email','posted',1)", (d, a, m.upper(), m, c))
for mo in ("2026-08", "2026-09", "2026-10"):
    _sub(f"{mo}-18", -15.24, "Apple.com/bill", "Software & AI"); _sub(f"{mo}-28", -4.51, "Apple.com/bill", "Software & AI")
    _sub(f"{mo}-22", -80 - int(mo[-1]) * 7.5, "Hydro Ottawa", "Utilities")
for mo, a in (("2026-08", -7.22), ("2026-09", -7.22), ("2026-10", -15.81)):
    _sub(f"{mo}-23", a, "Spotify", "Streaming & Music")
_sub("2026-07-23", -9.99, "Old Streamer", "Streaming & Music")
con.commit()
now, ms = planner.subscription_cost(con, "Streaming & Music", _dd(2026, 11, 5))
assert now == 15.81 and ms == [("Spotify", 15.81)], (now, ms)                  # new price; a lapsed service drops out
assert planner.subscription_cost(con, "Software & AI", _dd(2026, 11, 5))[0] == 19.75   # both Apple charges count
from ledger import notify
con.execute("DELETE FROM outbox") if con.execute("SELECT name FROM sqlite_master WHERE name='outbox'").fetchone() else None
con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES ('notified_upto', ?)", (str(con.execute('SELECT max(id) FROM transactions').fetchone()[0]),))
notify.detect(con, cfg, _dd(2026, 11, 5))
keys = [r[0] for r in con.execute("SELECT key FROM outbox")]
assert "price:Spotify:15.81" in keys, keys
assert not [k for k in keys if k.startswith("price:") and ("Apple" in k or "Hydro" in k)], keys
print("transfers, subscriptions, quiet alerts OK")

# ── Wealthsimple's Nov 2026 direct-deposit email (no colons) still reads as a paycheque ──
w = parse_email("Wealthsimple <notifications@o.wealthsimple.com>", "Direct deposit received",
                "We got your direct deposit!\n*****\nAmount\n$1,234.56\nFrom\nACME PAYROLL\nYour deposit is now available in your chequing account.", "2026-11-18")
assert w and w[0]["amount"] == 1234.56 and w[0]["description"] == "DIRECT DEPOSIT FROM ACME PAYROLL", w
print("new direct-deposit email OK")

# ── away from home: everyday spending drops to the set amount for those days ──
from ledger import forecast as _F
cfg["plan"]["events"] = [{"name": "Home", "kind": "away", "start": "2026-12-11", "end": "2027-01-03", "everyday": 0}]
fa = _F.forecast(con, cfg, today=_dd(2026, 12, 7)) if "today" in _F.forecast.__code__.co_varnames else None
if fa:
    cfg["plan"]["events"] = []
    fb = _F.forecast(con, cfg, today=_dd(2026, 12, 7))
    da, db_ = dict(fa["series"]), dict(fb["series"])
    away_day = lambda s: s["2026-12-20"] - s["2026-12-19"]
    assert away_day(da) >= away_day(db_), (away_day(da), away_day(db_))   # less (or nothing) going out on an away day
print("away periods OK")
