# Shared house sheet

`Code.gs` is a Google Apps Script for a shared house-costs sheet: a Google Form for quick entry, a running
"who owes whom" tab, and a token-protected web app that Ledger syncs with (`ledger/house_sync.py`).

Setup: paste it into a new Google Sheet (Extensions → Apps Script), set `ME` and `ROOMMATE`, run `setup`,
deploy it as a web app (Execute as: Me, access: Anyone), then run `python -m ledger house` and paste the web
app URL and the token from the log. Ledger keeps both in the OS keychain.
