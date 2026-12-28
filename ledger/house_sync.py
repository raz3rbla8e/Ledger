"""Two-way sync with the shared house Google Sheet (through its small Apps Script web app).

  pull: rows your roommate added (form or typed in the sheet) → house_entries, source='sheet'
  push: your split purchases and settle-up e-transfers → the sheet, keyed by 'tx:<id>' so nothing is added twice

Only house rows ever leave this computer: date, what, amount, who paid, who it's for, category. The web app's
address and its token live in the keychain (LEDGER_HOUSE_URL / LEDGER_HOUSE_TOKEN), never in config or the repo.
"""
import json
import logging
import os
import urllib.parse
import urllib.request

from . import school

log = logging.getLogger("ledger.house")
FIELDS = ("ext_id", "date", "what", "amount", "paid_by", "for_whom", "category", "type")


def configured():
    if not (os.environ.get("LEDGER_HOUSE_URL") and os.environ.get("LEDGER_HOUSE_TOKEN")):
        try:  # connected with `python -m ledger house` while Ledger was running: pick it up without a restart
            from . import secrets_store
            secrets_store.load_into_env()
        except Exception:
            pass
    return bool(os.environ.get("LEDGER_HOUSE_URL") and os.environ.get("LEDGER_HOUSE_TOKEN"))


def _call(payload=None, timeout=25):
    url, tok = os.environ["LEDGER_HOUSE_URL"].strip(), os.environ["LEDGER_HOUSE_TOKEN"].strip()
    if not url.startswith("https://script.google.com/"):
        raise ValueError("The house sheet address should start with https://script.google.com/")
    if payload is None:
        req = urllib.request.Request(url + ("&" if "?" in url else "?") + urllib.parse.urlencode({"token": tok, "action": "list"}))
    else:
        req = urllib.request.Request(url, data=json.dumps(dict(payload, token=tok)).encode(), headers={"Content-Type": "text/plain"})
    with urllib.request.urlopen(req, timeout=timeout) as r:   # Apps Script answers a POST with a redirect to the result
        body = r.read().decode("utf-8", "replace")
    try:
        out = json.loads(body)
    except ValueError:
        raise RuntimeError("The house sheet didn't answer with data. Is the web app deployed for 'Anyone'?") from None
    if not out.get("ok"):
        raise RuntimeError(out.get("error") or "house sheet error")
    return out


def _num(v):
    try:
        return round(float(str(v).replace("$", "").replace(",", "").strip()), 2)
    except ValueError:
        return None


def pull(con, cfg):
    data = _call()
    me, them = school._names(cfg)
    seen = set()
    for e in data.get("entries", []):
        ext = str(e.get("ext_id") or "")
        if ext.startswith("tx:"):
            continue   # yours, already here from the bank
        amt = _num(e.get("amount"))
        if not amt or not e.get("date"):
            continue
        ext = ext or f"row:{e.get('row')}"
        seen.add(ext)
        who = str(e.get("paid_by") or them).strip()
        who = me if who.lower() == me.lower() else them if who.lower() == them.lower() else who
        fw = str(e.get("for_whom") or "Both").strip()
        fw = "Both" if fw.lower().startswith("both") or not fw else me if me.lower() in fw.lower() else them if them.lower() in fw.lower() else fw
        typ = "Settle-up" if str(e.get("type") or "").lower().startswith("settle") else "Cost"
        con.execute("""INSERT INTO house_entries(ext_id, date, what, amount, paid_by, for_whom, category, type, source, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,'sheet',datetime('now'))
                       ON CONFLICT(ext_id) DO UPDATE SET date=excluded.date, what=excluded.what, amount=excluded.amount, paid_by=excluded.paid_by,
                       for_whom=excluded.for_whom, category=excluded.category, type=excluded.type, updated_at=datetime('now')""",
                    (ext, str(e["date"])[:10], str(e.get("what") or "")[:120], amt, who, fw, str(e.get("category") or "")[:40], typ))
    removed = 0
    for (ext,) in con.execute("SELECT ext_id FROM house_entries WHERE source='sheet'").fetchall():
        if ext not in seen:
            con.execute("DELETE FROM house_entries WHERE ext_id=?", (ext,))
            removed += 1
    con.commit()
    return len(seen), removed, {str(e.get("ext_id")) for e in data.get("entries", []) if str(e.get("ext_id") or "").startswith("tx:")}


def sync(con, cfg):
    """Refresh your rows locally, push changes, pull theirs. Safe to call often; does nothing without the sheet set up."""
    changed, gone = school.refresh_local(con, cfg)
    if not configured():
        return dict(ok=True, connected=False)
    n, removed, on_sheet = pull(con, cfg)
    mine = {r["ext_id"]: dict(r) for r in con.execute("SELECT * FROM house_entries WHERE source='ledger'")}
    up = [dict((f, mine[k][f]) for f in FIELDS) for k in mine if k not in on_sheet or k in {c["ext_id"] for c in changed}]
    drop = [k for k in on_sheet if k not in mine]
    if up or drop:
        _call(dict(action="upsert", entries=up, remove=drop))
    con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('house_last_sync', datetime('now'))")
    con.commit()
    log.info("house sheet: %d from sheet (%d gone), %d sent, %d removed", n, removed, len(up), len(drop))
    return dict(ok=True, connected=True, pulled=n, pushed=len(up), removed=len(drop))
