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
  const v = SpreadsheetApp.newDataValidation;
  sh.getRange('D2:D').setDataValidation(v().requireValueInList([ME, ROOMMATE]).build());
  sh.getRange('E2:E').setDataValidation(v().requireValueInList(['Both', ME + ' only', ROOMMATE + ' only']).build());
  sh.getRange('G2:G').setDataValidation(v().requireValueInList(['Cost', 'Settle-up']).build());

  styleEntries_(sh);
  buildSummary_(ss);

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

// ───────── how the sheet looks (safe to re-run: setup rebuilds the Summary and restyles Entries) ─────────
const INK = '#1B1A17', MUTED = '#8F887C', PAPER = '#FBF8F2', LINE = '#E4DCCD', GREEN = '#0E7F5A', RED = '#C8372D', SOFT = '#F1ECE2';

function styleEntries_(sh) {
  sh.setFrozenRows(1);
  sh.getRange(1, 1, 1, HEAD.length).setBackground(INK).setFontColor('#FFFFFF').setFontWeight('bold').setVerticalAlignment('middle');
  sh.setRowHeight(1, 32);
  sh.getBandings().forEach(b => b.remove());
  sh.getRange(1, 1, sh.getMaxRows(), 7).applyRowBanding(SpreadsheetApp.BandingTheme.LIGHT_GREY, true, false)
    .setHeaderRowColor(INK).setFirstRowColor('#FFFFFF').setSecondRowColor(PAPER);
  sh.getRange('A2:A').setNumberFormat('mmm d, yyyy');
  sh.getRange('C2:C').setNumberFormat('$#,##0.00');
  [110, 240, 95, 90, 110, 140, 95].forEach((w, i) => sh.setColumnWidth(i + 1, w));
  sh.getRange('A:G').setFontFamily('Roboto').setFontSize(10);
  sh.getRange('C:C').setHorizontalAlignment('right');
  sh.hideColumns(8, 2);   // "Added by" and "ID": Ledger needs them, people don't
  const rule = SpreadsheetApp.newConditionalFormatRule().whenFormulaSatisfied('=$G2="Settle-up"')
    .setBackground('#E3F1EA').setFontColor(GREEN).setRanges([sh.getRange('A2:G')]).build();
  sh.setConditionalFormatRules([rule]);
}

function buildSummary_(ss) {
  let sum = ss.getSheetByName('Summary') || ss.getSheetByName('Tab') || ss.insertSheet('Summary');
  sum.setName('Summary');
  sum.clear(); sum.clearConditionalFormatRules();
  sum.setHiddenGridlines(true);
  sum.getRange('A1:Z60').setFontFamily('Roboto').setFontColor(INK).setVerticalAlignment('middle');
  [230, 120, 24, 100, 210, 95, 85, 95, 85].forEach((w, i) => sum.setColumnWidth(i + 1, w));
  const E = 'Entries!';
  // + means ROOMMATE owes ME. A cost paid by ME for Both: half is theirs; "X only": all of it is X's. Kept out of sight in Z1.
  const bal = `=SUMPRODUCT((${E}G2:G="Cost")*(${E}D2:D="${ME}")*((${E}E2:E="Both")*${E}C2:C/2+(${E}E2:E="${ROOMMATE} only")*${E}C2:C))` +
              `-SUMPRODUCT((${E}G2:G="Cost")*(${E}D2:D="${ROOMMATE}")*((${E}E2:E="Both")*${E}C2:C/2+(${E}E2:E="${ME} only")*${E}C2:C))` +
              `+SUMPRODUCT((${E}G2:G="Settle-up")*(${E}D2:D="${ME}")*${E}C2:C)-SUMPRODUCT((${E}G2:G="Settle-up")*(${E}D2:D="${ROOMMATE}")*${E}C2:C)`;
  sum.getRange('Z1').setFormula(bal);
  sum.hideColumns(26);

  sum.getRange('A1').setValue('House costs').setFontSize(22).setFontWeight('bold');
  sum.getRange('A2').setValue(`${ME} & ${ROOMMATE} · keeps itself up to date`).setFontColor(MUTED);
  sum.setRowHeight(1, 40);

  // the balance card
  sum.getRange('A4:B6').setBackground(SOFT);
  sum.getRange('A4').setFormula(`=IF(ABS(Z1)<0.005,"All square",IF(Z1>0,"${ROOMMATE} owes ${ME}","${ME} owes ${ROOMMATE}"))`).setFontSize(13).setFontColor(MUTED);
  sum.getRange('A5').setFormula('=IF(ABS(Z1)<0.005,0,ABS(Z1))').setNumberFormat('$#,##0.00').setFontSize(30).setFontWeight('bold');
  sum.getRange('A6').setValue('E-transfers between you are added on their own. Cash: use the form.').setFontSize(9).setFontColor(MUTED);
  sum.setRowHeight(4, 28); sum.setRowHeight(5, 52); sum.setRowHeight(6, 24);
  const card = SpreadsheetApp.newConditionalFormatRule().whenFormulaSatisfied('=ABS($Z$1)<0.005').setFontColor(GREEN).setRanges([sum.getRange('A5')]).build();

  // this month
  sum.getRange('A8').setFormula('="This month · "&TEXT(TODAY(),"mmmm")').setFontWeight('bold').setFontSize(12);
  sum.getRange('A8:B8').setBorder(null, null, true, null, null, null, LINE, SpreadsheetApp.BorderStyle.SOLID);
  const m = `(TEXT(${E}A2:A,"yyyy-mm")=TEXT(TODAY(),"yyyy-mm"))*(${E}G2:G="Cost")`;
  sum.getRange('A9:B11').setValues([['Total house costs', ''], [`${ME} paid`, ''], [`${ROOMMATE} paid`, '']]);
  sum.getRange('B9').setFormula(`=SUMPRODUCT(${m}*${E}C2:C)`);
  sum.getRange('B10').setFormula(`=SUMPRODUCT(${m}*(${E}D2:D="${ME}")*${E}C2:C)`);
  sum.getRange('B11').setFormula(`=SUMPRODUCT(${m}*(${E}D2:D="${ROOMMATE}")*${E}C2:C)`);
  sum.getRange('B9:B11').setNumberFormat('$#,##0.00').setHorizontalAlignment('right');
  sum.getRange('A9:B9').setFontWeight('bold');

  // by category, this month
  sum.getRange('A13').setValue('By category · this month').setFontWeight('bold').setFontSize(12);
  sum.getRange('A13:B13').setBorder(null, null, true, null, null, null, LINE, SpreadsheetApp.BorderStyle.SOLID);
  sum.getRange('A14').setFormula(`=IFERROR(QUERY(${E}A2:G,"select F, sum(C) where G='Cost' and A is not null and month(A)="&(MONTH(TODAY())-1)&" and year(A)="&YEAR(TODAY())&" group by F order by sum(C) desc label F '', sum(C) ''",0),"Nothing yet this month")`);
  sum.getRange('B14:B40').setNumberFormat('$#,##0.00').setHorizontalAlignment('right');

  // latest
  sum.getRange('D1').setValue('Latest').setFontSize(16).setFontWeight('bold');
  sum.getRange('D2').setValue('Newest first · full list on the Entries tab').setFontColor(MUTED);
  sum.getRange('D4').setFormula(`=QUERY(${E}A2:G,"select A, B, C, D, E, G where A is not null order by A desc limit 25 label A 'Date', B 'What', C 'Amount', D 'Paid by', E 'For', G 'Type'",0)`);
  sum.getRange('D4:I4').setFontWeight('bold').setFontColor(MUTED).setBorder(null, null, true, null, null, null, LINE, SpreadsheetApp.BorderStyle.SOLID);
  sum.getRange('D5:D40').setNumberFormat('mmm d');
  sum.getRange('F5:F40').setNumberFormat('$#,##0.00').setHorizontalAlignment('right');
  sum.getRange('D4:I40').setFontSize(10);
  const settle = SpreadsheetApp.newConditionalFormatRule().whenFormulaSatisfied('=$I5="Settle-up"').setFontColor(GREEN).setRanges([sum.getRange('D5:I40')]).build();
  sum.setConditionalFormatRules([card, settle]);
  ss.setActiveSheet(sum);
  ss.moveActiveSheet(1);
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
