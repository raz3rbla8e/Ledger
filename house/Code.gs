/**
 * Shared house costs: a Google Form for quick entry, a sheet that keeps the running tab,
 * and a tiny private web app Ledger uses to add your split purchases and read the rest.
 *
 * Setup (once, ~5 minutes):
 *   1. Make a new Google Sheet. Extensions → Apps Script. Paste this whole file over what's there. Save.
 *   2. Change ME and ROOMMATE below to your two first names. Save.
 *   3. Pick "setup" in the function menu and press Run. Allow access when Google asks (it's your own script).
 *      The log at the bottom shows the form link (for your roommate) and the Ledger token.
 *   4. Deploy → New deployment → type "Web app". Execute as: Me. Who has access: Anyone. Deploy.
 *      Copy the web app URL. Put the URL and token into Ledger (python -m ledger house).
 *
 * "Anyone" only means the address answers without a Google sign-in; without the token it refuses everything.
 * The token is a long random string kept in this script's properties, never in the sheet.
 */
const ME = 'Me';
const ROOMMATE = 'Roommate';
const PAYBACK = 'Paying back in cash (not e-transfer)';
const CATEGORIES = ['Groceries', 'Hydro', 'Gas (heating)', 'Internet', 'Household supplies', 'Eating out / takeout', 'Alcohol', 'Other', PAYBACK];
const CAT_MAP = { 'Hydro': 'Utilities', 'Gas (heating)': 'Utilities', 'Internet': 'Internet & Phone', 'Household supplies': 'Home Supplies',
                  'Eating out / takeout': 'Restaurants', 'Groceries': 'Groceries', 'Alcohol': 'Alcohol', 'Other': 'Misc' };
const HEAD = ['Date', 'What', 'Amount', 'Paid by', 'For', 'Category', 'Type', 'Added by', 'ID'];

function setup() {
  const ss = SpreadsheetApp.getActive();
  ss.rename('House costs');
  let sh = ss.getSheetByName('Entries') || ss.getSheets()[0];
  sh.setName('Entries');
  if (sh.getLastRow() === 0) sh.appendRow(HEAD);
  sh.getRange(1, 1, 1, HEAD.length).setFontWeight('bold');
  sh.setFrozenRows(1);
  sh.getRange('A:A').setNumberFormat('yyyy-mm-dd');
  sh.getRange('C:C').setNumberFormat('$#,##0.00');
  const v = SpreadsheetApp.newDataValidation;
  sh.getRange('D2:D').setDataValidation(v().requireValueInList([ME, ROOMMATE]).build());
  sh.getRange('E2:E').setDataValidation(v().requireValueInList(['Both', ME + ' only', ROOMMATE + ' only']).build());
  sh.getRange('G2:G').setDataValidation(v().requireValueInList(['Cost', 'Settle-up']).build());

  let sum = ss.getSheetByName('Tab') || ss.insertSheet('Tab');
  sum.clear();
  sum.getRange('A1:B1').setValues([['Who owes whom', '']]).setFontWeight('bold');
  // + means ROOMMATE owes ME. A cost paid by ME for Both: half is theirs. For "X only": all of it is X's.
  const f = `=SUMPRODUCT((Entries!G2:G="Cost")*(Entries!D2:D="${ME}")*((Entries!E2:E="Both")*Entries!C2:C/2+(Entries!E2:E="${ROOMMATE} only")*Entries!C2:C))` +
            `-SUMPRODUCT((Entries!G2:G="Cost")*(Entries!D2:D="${ROOMMATE}")*((Entries!E2:E="Both")*Entries!C2:C/2+(Entries!E2:E="${ME} only")*Entries!C2:C))` +
            `+SUMPRODUCT((Entries!G2:G="Settle-up")*(Entries!D2:D="${ME}")*Entries!C2:C)-SUMPRODUCT((Entries!G2:G="Settle-up")*(Entries!D2:D="${ROOMMATE}")*Entries!C2:C)`;
  sum.getRange('B3').setFormula(f).setNumberFormat('$#,##0.00').setFontWeight('bold').setFontSize(16);
  sum.getRange('A3').setFormula(`=IF(B3>0.005,"${ROOMMATE} owes ${ME}",IF(B3<-0.005,"${ME} owes ${ROOMMATE}","All square"))`).setFontSize(16);
  sum.getRange('A5:B5').setValues([['This month, total house costs', '']]);
  sum.getRange('B5').setFormula('=SUMPRODUCT((Entries!G2:G="Cost")*(TEXT(Entries!A2:A,"yyyy-mm")=TEXT(TODAY(),"yyyy-mm"))*Entries!C2:C)').setNumberFormat('$#,##0.00');
  sum.getRange('B3').setNote('Amount shown as the absolute value in A3. Positive = ' + ROOMMATE + ' owes ' + ME + '.');
  ss.setActiveSheet(sum);

  const props = PropertiesService.getScriptProperties();
  if (!props.getProperty('TOKEN')) props.setProperty('TOKEN', Utilities.getUuid().replace(/-/g, '') + Utilities.getUuid().replace(/-/g, ''));

  let form;
  const fid = props.getProperty('FORM');
  if (fid) { try { form = FormApp.openById(fid); } catch (e) { form = null; } }
  if (!form) {
    form = FormApp.create('House cost');
    form.setDescription('Anything bought for the place. It goes straight onto the shared tab. E-transfers between you two are added automatically: only use "' + PAYBACK + '" for cash.');
    form.addTextItem().setTitle('What was it?').setRequired(true);
    form.addTextItem().setTitle('Amount').setRequired(true)
      .setValidation(FormApp.createTextValidation().requireNumberGreaterThan(0).setHelpText('Just the number, like 42.50').build());
    form.addListItem().setTitle('Category').setChoiceValues(CATEGORIES).setRequired(true);
    form.addMultipleChoiceItem().setTitle('Who paid?').setChoiceValues([ROOMMATE, ME]).setRequired(true);
    form.addMultipleChoiceItem().setTitle('Who is it for?').setHelpText('Skip this when paying back').setChoiceValues(['Both (split it)', ME + ' only', ROOMMATE + ' only']).setRequired(false);
    form.addDateItem().setTitle('When? (leave blank for today)');
    props.setProperty('FORM', form.getId());
    ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
    ScriptApp.newTrigger('onFormSubmit').forForm(form).onFormSubmit().create();
  }
  Logger.log('Form link for ' + ROOMMATE + ' (bookmark it on her phone): ' + form.getPublishedUrl());
  Logger.log('Ledger token (paste into Ledger, keep it private): ' + props.getProperty('TOKEN'));
  Logger.log('Next: Deploy → New deployment → Web app → Execute as Me, access Anyone → copy the URL into Ledger.');
}

function onFormSubmit(e) {
  const r = {};
  e.response.getItemResponses().forEach(i => r[i.getItem().getTitle()] = i.getResponse());
  const when = r['When? (leave blank for today)'];
  const forRaw = String(r['Who is it for?'] || 'Both');
  const forWho = forRaw.indexOf('Both') === 0 ? 'Both' : forRaw;
  const payback = r['Category'] === PAYBACK;
  const cat = payback ? '' : (CAT_MAP[r['Category']] || 'Misc');
  const other = r['Who paid?'] === ME ? ROOMMATE : ME;
  sheet_().appendRow([when ? new Date(when + 'T12:00:00') : new Date(), r['What was it?'], Number(String(r['Amount']).replace(/[$,]/g, '')),
                      r['Who paid?'], payback ? other + ' only' : forWho, cat, payback ? 'Settle-up' : 'Cost', 'form', 'form:' + e.response.getId()]);
}

function sheet_() { return SpreadsheetApp.getActive().getSheetByName('Entries'); }
function out_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }
function ok_(t) { const want = PropertiesService.getScriptProperties().getProperty('TOKEN'); return want && t && String(t) === want; }
function ymd_(d) { return d instanceof Date ? Utilities.formatDate(d, Session.getScriptTimeZone(), 'yyyy-MM-dd') : String(d || '').slice(0, 10); }
function forName_(f) { f = String(f || 'Both'); return f === 'Both' ? 'Both' : f.replace(/ only$/, ''); }

function doGet(e) {
  if (!ok_(e.parameter.token)) return out_({ ok: false, error: 'bad token' });
  const sh = sheet_(), n = sh.getLastRow();
  const rows = n > 1 ? sh.getRange(2, 1, n - 1, HEAD.length).getValues() : [];
  const entries = rows.map((r, i) => ({ row: i + 2, date: ymd_(r[0]), what: r[1], amount: r[2], paid_by: r[3], for_whom: forName_(r[4]),
                                        category: r[5], type: r[6] || 'Cost', source: r[7], ext_id: r[8] || ('row:' + (i + 2)) }))
                      .filter(x => x.date && x.amount !== '');
  return out_({ ok: true, entries: entries });
}

function doPost(e) {
  let b;
  try { b = JSON.parse(e.postData.contents); } catch (err) { return out_({ ok: false, error: 'bad json' }); }
  if (!ok_(b.token)) return out_({ ok: false, error: 'bad token' });
  const lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    const sh = sheet_(), n = sh.getLastRow();
    const ids = n > 1 ? sh.getRange(2, 9, n - 1, 1).getValues().map(r => String(r[0])) : [];
    const drop = new Set((b.remove || []).filter(x => String(x).indexOf('tx:') === 0));   // Ledger may only remove its own rows
    for (let i = ids.length - 1; i >= 0; i--) if (drop.has(ids[i])) sh.deleteRow(i + 2);
    const now = n > 1 ? sh.getRange(2, 9, Math.max(1, sh.getLastRow() - 1), 1).getValues().map(r => String(r[0])) : [];
    (b.entries || []).forEach(x => {
      if (String(x.ext_id).indexOf('tx:') !== 0) return;
      const fw = x.for_whom === 'Both' ? 'Both' : x.for_whom + ' only';
      const row = [new Date(x.date + 'T12:00:00'), x.what, Number(x.amount), x.paid_by, fw, x.category, x.type || 'Cost', 'ledger', x.ext_id];
      const at = now.indexOf(String(x.ext_id));
      if (at >= 0) sh.getRange(at + 2, 1, 1, row.length).setValues([row]); else { sh.appendRow(row); now.push(String(x.ext_id)); }
    });
    sh.getRange(2, 1, Math.max(1, sh.getLastRow() - 1), HEAD.length).sort({ column: 1, ascending: false });
  } finally { lock.releaseLock(); }
  return out_({ ok: true });
}
