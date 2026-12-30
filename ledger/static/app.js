// Ledger dashboard — vanilla JS, no build step.
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const api = async (p, opt = {}) => {
  const r = await fetch(p, { headers: { 'content-type': 'application/json', 'X-Ledger-Req': '1' }, ...opt, body: opt.body ? JSON.stringify(opt.body) : undefined });
  return r.json();
};
const fmt = (v, d = 0) => v == null ? '—' : (v < 0 ? '−' : '') + '$' + Math.abs(v).toLocaleString('en-CA', { minimumFractionDigits: d, maximumFractionDigits: d });
const fmt2 = v => fmt(v, 2);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const css = n => getComputedStyle($('#root')).getPropertyValue(n).trim();
const mname = (m, long) => new Date(m + '-15').toLocaleString('en-CA', long ? { month: 'long', year: 'numeric' } : { month: 'short', year: '2-digit' });
const dshort = d => { const x = new Date(d + 'T12:00'), far = Math.abs(Date.now() - x) > 300 * 864e5 || x.getFullYear() !== new Date().getFullYear() && Math.abs(Date.now() - x) > 60 * 864e5;
  return x.toLocaleDateString('en-CA', far ? { month: 'short', day: 'numeric', year: 'numeric' } : { month: 'short', day: 'numeric' }); };
const title = s => (s || '').toLowerCase().replace(/\b\w/g, c => c.toUpperCase());
const ago = iso => { if (!iso) return 'never'; const m = Math.round((Date.now() - new Date(iso.replace(' ', 'T') + 'Z')) / 60000); return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`; };
const toast = t => { const e = $('#toast'); e.textContent = t; e.classList.add('show'); setTimeout(() => e.classList.remove('show'), 2400); };
const thisMonth = new Date().toISOString().slice(0, 7);
const month = () => $('#month').value || thisMonth;

let page = 'week', VERSION = null, CATS = [], ACCTS = [], charts = {}, SPLIT = [], ASIDE = [];

// ───────── navigation ─────────
function go(p) {
  page = p;
  $$('#nav a, #tabbar a').forEach(a => a.classList.toggle('on', a.dataset.p === p));
  $$('main .page').forEach(s => s.classList.toggle('hidden', s.id !== 'p-' + p));
  document.body.className = 'p-' + p;
  location.hash = p;
  window.scrollTo(0, 0);
  api('/api/version').then(v => setSync(v.last_sync)).catch(() => {});
  return load();
}
$$('#nav a, #tabbar a').forEach(a => a.onclick = () => go(a.dataset.p));
addEventListener('scroll', () => $('.top').classList.toggle('scrolled', scrollY > 4), { passive: true });
document.addEventListener('click', e => { const g = e.target.closest('[data-go]'); if (g) go(g.dataset.go); });
$('#month').onchange = () => load();
const load = () => ({ week: loadWeek, month: loadMonth, house: loadHouse, activity: loadActivity, system: loadSystem })[page]();

// ───────── charts ─────────
function opts(extra = {}) {
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  Chart.defaults.color = css('--text-secondary');
  return {
    responsive: true, maintainAspectRatio: false, animation: { duration: 250 }, interaction: { mode: 'index', intersect: false },
    plugins: { legend: { display: false }, tooltip: {
      backgroundColor: css('--surface-1'), titleColor: css('--text-primary'), bodyColor: css('--text-secondary'), borderColor: css('--border'),
      borderWidth: 1, padding: 10, boxPadding: 4, usePointStyle: true, callbacks: { label: c => ` ${c.dataset.label}: ${fmt(c.parsed.y)}` } } },
    scales: {
      x: { grid: { display: false }, border: { color: css('--border') }, ticks: { color: css('--text-muted'), maxRotation: 0, autoSkipPadding: 14 } },
      y: { beginAtZero: true, grid: { color: css('--grid') }, border: { display: false }, ticks: { color: css('--text-muted'), callback: v => fmt(v), maxTicksLimit: 6 } },
    }, ...extra };
}
function chart(id, cfg) { charts[id]?.destroy(); const el = $('#' + id); if (el) charts[id] = new Chart(el, cfg); }
const bar = (label, data, color, extra = {}) => ({ label, data, backgroundColor: color, borderRadius: { topLeft: 4, topRight: 4 }, borderSkipped: 'bottom', maxBarThickness: 18, categoryPercentage: .7, barPercentage: .9, ...extra });


// ───────── WEEK: the weekly allowance ─────────
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
const NUM = {};
function countTo(sel, v, f = fmt, html = false) {
  const el = $(sel); if (!el) return;
  const put = x => html ? el.innerHTML = x : el.textContent = x;
  const from = NUM[sel], to = v; NUM[sel] = v;
  if (v == null || from == null || reduceMotion || from === to) { put(v == null ? '—' : f(v)); return; }
  const t0 = performance.now(), dur = 900;
  const step = t => { const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3); put(f(from + (to - from) * e)); if (k < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
const bigMoney = v => `<span class="c">$</span>${Math.round(Math.abs(v)).toLocaleString('en-CA')}`;
const isoToday = () => { const n = new Date(); return new Date(n - n.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
const BUCKET_COLOR = { 'Groceries': 'var(--s5)', 'Eating out': 'var(--s2)', 'Hydro, gas & internet': 'var(--s3)', 'Everything else': 'var(--s4)' };
const bcol = n => BUCKET_COLOR[n] || 'var(--s7)';
const range = (a, b) => `${dshort(a)} – ${dshort(b)}`;
function tickClock() { const c = $('#clock'); if (c) c.textContent = new Date().toLocaleDateString('en-CA', { weekday: 'long', month: 'long', day: 'numeric' }); }

function bucketRows(B, scale = 1) {
  return B.map(b => { const t = b.target * scale, pct = t ? Math.min(100, b.spent / t * 100) : 0, over = t && b.spent > t;
    return `<div class="bk ${over ? 'over' : ''}"><div class="bk-h"><span><i style="background:${bcol(b.name)}"></i>${esc(b.name)}</span>
      <span class="bk-n"><b>${fmt(b.spent)}</b>${t ? ` of ${fmt(t)}` : ''}${over ? ` · <em>${fmt(b.spent - t)} over</em>` : t ? ` · ${fmt(t - b.spent)} left` : ''}${b.name === 'Eating out' && b.count ? ` · <span class="cnt">${b.count} meal${b.count > 1 ? 's' : ''} out</span>` : ''}</span></div>
      <div class="bk-bar"><i style="width:${pct}%;background:${over ? 'var(--bad)' : bcol(b.name)}"></i></div></div>`; }).join('');
}
function itemRows(items, opts = {}) {
  if (!items.length) return `<li class="empty">${opts.empty || 'Nothing yet this week.'}</li>`;
  return items.map(x => {
    const chip = x.source === 'house' ? `<span class="chip house" title="From the house sheet">${esc(x.paid_by)} paid · your half</span>`
      : (x.kind === 'expense' || x.kind === 'refund') ? `<span class="chips"><button class="chip ${x.shared ? 'on' : ''}" data-split="${x.id}" data-v="${x.shared ? 1 : 0}" title="Tap to switch">${x.shared ? 'Split ½' : 'Just me'}</button>${x.kind === 'expense' ? `<button class="chip jar ${x.from_jar ? 'on' : ''}" data-jar="${x.id}" data-v="${x.from_jar ? 1 : 0}" title="Pay for it from the leftover jar instead of this week">${x.from_jar ? 'From jar' : 'Jar'}</button>` : ''}</span>` : '';
    return `<li><span class="it-d">${dshort(x.date)}</span><div class="it-m"><div>${esc(x.what || '—')}</div><div class="desc"><i class="dot" style="background:${bcol(x.bucket)}"></i>${esc(x.category || '')}${x.shared && x.source !== 'house' ? ` · ${fmt2(x.amount)} total` : ''}</div></div>
      <div class="it-r"><b class="${x.cost < 0 ? 'pos' : x.from_jar ? 'muted' : ''}">${x.cost < 0 ? '+' : ''}${fmt2(Math.abs(x.cost))}</b>${chip}</div></li>`; }).join('');
}
function wireSplits(root, reload) {
  root.querySelectorAll('[data-jar]').forEach(b => b.onclick = async () => {
    const on = b.dataset.v !== '1'; b.disabled = true;
    await api('/api/jar', { method: 'POST', body: { id: +b.dataset.jar, on } });
    toast(on ? 'Paid from the jar — off this week' : 'Back on this week'); reload(); });
  root.querySelectorAll('[data-split]').forEach(b => b.onclick = async () => {
    const v = b.dataset.v === '1' ? 0 : 1; b.disabled = true;
    await api('/api/split', { method: 'POST', body: { id: +b.dataset.split, shared: v } });
    toast(v ? 'Split with the house — added to the tab' : 'Just yours — taken off the tab'); reload(); });
}
function termStrip(W, today) {
  return W.map(w => { const cls = w.future ? 'fut' : w.current ? 'cur' : w.spent > w.allowance ? 'over' : 'ok';
    const tip = w.future ? `Week ${w.n}: ${range(w.start, w.end)}` : `Week ${w.n}: ${fmt(w.spent)} of ${fmt(w.allowance)}`;
    const h = w.future ? 0 : Math.min(100, w.spent / Math.max(1, w.allowance) * 100);
    return `<div class="tw ${cls}" title="${tip}"><i style="height:${h}%"></i><span>${w.n}</span></div>`; }).join('');
}
function houseLine(H) {
  if (!H || !H.roommate) return '';
  const b = H.balance;
  return Math.abs(b) < 0.5 ? 'House tab: all square' : b > 0 ? `${esc(H.roommate)} owes you <b>${fmt2(b)}</b>` : `You owe ${esc(H.roommate)} <b>${fmt2(-b)}</b>`;
}

let WEEK = null;
const DAYNAME = d => new Date(d + 'T12:00').toLocaleDateString('en-CA', { weekday: 'long' });
function tiles(B) {
  return B.map(b => {
    const t = b.target, pct = t ? Math.min(100, b.spent / t * 100) : 0, over = t && b.spent > t, warn = t && !over && b.spent >= t * .85;
    const foot = !t ? '' : over ? `${fmt(b.spent - t)} over` : `${fmt(t - b.spent)} left` + (warn && b.name === 'Eating out' ? ' · one more meal tips it over' : '');
    const pill = b.name === 'Eating out' && b.count ? `<span class="t-pill">${b.count} meal${b.count > 1 ? 's' : ''} out</span>` : '';
    return `<div class="wk-tile ${over ? 'over' : warn ? 'warn' : ''}"><div class="t-h"><span>${esc(b.name)}</span>${pill}</div>
      <div class="t-v">${fmt(b.spent)} <small>/ ${fmt(t)}</small></div>
      <div class="t-bar"><i style="width:${pct}%;background:${over ? 'var(--bad)' : bcol(b.name)}"></i></div>
      <div class="t-f">${foot}</div></div>`; }).join('');
}
function savingsChart(S) {
  // x: term start → plan end; y: 0 → a bit above the highest point. All drawn in a 1120×300 box.
  const X0 = 46, X1 = 1100, Y0 = 268, Y1 = 22;
  const t0 = new Date(S.start + 'T12:00'), t1 = new Date((S.end_date || S.term_end) + 'T12:00');
  const span = Math.max(1, (t1 - t0) / 864e5);
  const vals = S.series.map(p => p[1]).concat(S.plan.map(p => p[1]), [S.projected_end || 0]);
  const step = Math.max(500, Math.ceil(Math.max(...vals, 1000) * 1.08 / 4 / 500) * 500), top = step * 4;
  const md = d => new Date(d + 'T12:00').toLocaleDateString('en-CA', { month: 'short', day: 'numeric' });
  const x = d => X0 + Math.max(0, Math.min(1, ((new Date(d + 'T12:00') - t0) / 864e5) / span)) * (X1 - X0);
  const y = v => Y0 - (v / top) * (Y0 - Y1);
  const grid = [1, 2, 3, 4].map(i => { const v = top * i / 4; return `<line x1="${X0}" y1="${y(v)}" x2="${X1}" y2="${y(v)}" stroke="var(--line)"/><text x="0" y="${y(v) + 4}" fill="var(--ink-3)" font-size="12">$${v % 1000 ? (v / 1000).toFixed(1) : v / 1000}k</text>`; }).join('');
  const months = []; for (let d = new Date(t0.getFullYear(), t0.getMonth(), 1); d <= t1; d = new Date(d.getFullYear(), d.getMonth() + 1, 1)) { const iso = d.toISOString().slice(0, 10); if (d >= t0 || months.length === 0) months.push(`<text x="${x(d < t0 ? S.start : iso)}" y="292" fill="var(--ink-3)" font-size="12">${d.toLocaleDateString('en-CA', { month: 'short' })}</text>`); }
  const plan = S.plan.length ? `<polyline points="${S.plan.map(p => `${x(p[0])},${y(p[1])}`).join(' ')}" fill="none" stroke="var(--ink-3)" stroke-width="2" stroke-dasharray="7 6"/>` : '';
  const flags = S.plan.slice(1, -1).concat(S.plan.length > 1 ? [] : []).map(p => `<line x1="${x(p[0])}" y1="${y(p[1])}" x2="${x(p[0])}" y2="${y(p[1]) - 30}" stroke="var(--bills)" stroke-width="2"/><path d="M${x(p[0])} ${y(p[1]) - 30}h20l-5 6 5 6h-20Z" fill="var(--bills)"/><circle cx="${x(p[0])}" cy="${y(p[1])}" r="3.5" fill="var(--bills)"/><text x="${x(p[0]) + 25}" y="${y(p[1]) - 20}" fill="var(--bills)" font-size="12">${md(p[0])} · ${fmt(p[1])}</text>`).join('');
  const you = S.series.length > 1 ? `<polyline points="${S.series.map(p => `${x(p[0])},${y(p[1])}`).join(' ')}" fill="none" stroke="var(--free)" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>` : '';
  const last = S.series[S.series.length - 1];
  let proj = '';
  if (last && S.gap != null) {
    const rest = S.plan.filter(p => p[0] > last[0]).map(p => [p[0], p[1] + S.gap]);
    proj = `<polyline points="${[last].concat(rest).map(p => `${x(p[0])},${y(p[1])}`).join(' ')}" fill="none" stroke="var(--free)" stroke-width="2" stroke-dasharray="2 6" stroke-linecap="round" opacity=".85"/>`;
  }
  const dot = last ? `<circle cx="${x(last[0])}" cy="${y(last[1])}" r="16" fill="var(--free)" opacity=".18"/><circle cx="${x(last[0])}" cy="${y(last[1])}" r="7" fill="var(--free)"/>` : '';
  const end = S.end_plan != null ? `<line x1="${X1}" y1="${Y1 - 6}" x2="${X1}" y2="${Y0 + 4}" stroke="var(--ink)" stroke-width="2"/><text x="${X1 - 8}" y="${y(S.end_plan) - 30}" text-anchor="end" fill="var(--ink)" font-size="13" font-weight="700">${md(S.end_date)}</text><text x="${X1 - 8}" y="${y(S.end_plan) - 13}" text-anchor="end" fill="var(--free)" font-size="13">${S.projected_end != null ? fmt(S.projected_end) + ' vs ' : ''}${fmt(S.end_plan)}</text>` : '';
  return `<svg viewBox="0 0 1120 300" role="img" aria-label="Savings over the term compared with the plan" font-family="inherit">${grid}${months.join('')}${plan}${flags}${proj}${you}${dot}${end}</svg>`;
}

async function loadWeek() {
  const D = await api('/api/week');
  VERSION = D.version; setSync(D.last_sync); badges(D.review);
  if (!D.active) { $('#w-off').classList.remove('hidden'); $('#w-on').classList.add('hidden'); return; }
  const W = D.week, T = W.term; WEEK = W;
  const over = W.left < 0, td = isoToday();
  const evenSoFar = W.allowance / 7 * Math.min(7, Math.max(0, 7 - W.days_left + 1));
  const pace = Math.round(evenSoFar - W.spent);
  $('#hl-text').textContent = W.before_term ? `School term starts Monday ${dshort(W.start)}` : over ? `${DAYNAME(td)} · ${fmt(-W.left)} over this week` : `${DAYNAME(td)} · ${pace >= 0 ? `on track, ${fmt(pace)} under pace` : `${fmt(-pace)} over pace, go easy`}`;
  $('#wk-meta').textContent = `Week ${W.n} of ${W.weeks.length} · ${range(W.start, W.end)}`;
  $('#h-eyebrow').textContent = W.before_term ? `${fmt(W.weekly)} a week from ${dshort(W.start)}` : over ? 'Over this week' : 'Left this week';
  countTo('#h-left', W.left, bigMoney, true); $('#h-left').classList.toggle('neg', over);
  $('#h-sub').innerHTML = W.before_term ? `Move ${fmt(W.weekly)} from Savings to Spending each Monday.`
    : over ? `${fmt(W.spent)} spent of ${fmt(W.allowance)}.<br>Next week starts at <b>${fmt(W.weekly + W.left)}</b>.`
    : `of <b>${fmt(W.allowance)}</b> · <b>${fmt(W.spent)}</b> spent${W.carried_in ? ` (${fmt(W.carried_in)} came off from last week)` : ''}<br>About <b>${fmt(W.per_day)} a day</b> until Sunday`;
  const tot = Math.max(W.allowance, W.spent, 1);
  $('#h-split').innerHTML = W.buckets.filter(b => b.spent > 0).map(b => `<i style="width:${b.spent / tot * 100}%;background:${bcol(b.name)}" title="${esc(b.name)} ${fmt(b.spent)}"></i>`).join('');
  const pacePct = Math.min(100, evenSoFar / tot * 100);
  $('#h-pace').style.left = pacePct + '%';
  $('#h-pace').textContent = W.before_term ? '' : `▲ even pace by ${DAYNAME(td)}`;
  $('#h-legend').innerHTML = W.buckets.filter(b => b.spent > 0).map(b => `<span><i style="background:${bcol(b.name)}"></i>${esc(b.name)} ${fmt(b.spent)}</span>`).join('') || '<span>Nothing spent yet.</span>';
  // day by day
  const days = [...Array(7)].map((_, i) => { const d = new Date(W.start + 'T12:00'); d.setDate(d.getDate() + i); return d.toISOString().slice(0, 10); });
  const per = Object.fromEntries(days.map(d => [d, 0])); W.items.forEach(x => { if (x.date in per && !x.from_jar) per[x.date] += x.cost; });
  const even = W.allowance / 7, mx = Math.max(even * 1.7, ...Object.values(per), 1);
  $('#h-days').innerHTML = `<div class="pace" style="bottom:calc(${even / mx} * (100% - 42px) + 22px)"></div>` + days.map(d => {
    const fut = d > td, v = per[d];
    return `<div class="wk-day ${d === td ? 'today' : fut ? 'future' : v > even ? 'over' : ''}" title="${dshort(d)}: ${fmt2(v)}"><span>${fut ? '–' : fmt(v)}</span><b style="height:calc(${fut ? even / mx : Math.max(v ? .03 : 0, v / mx)} * (100% - 42px))"></b><span>${new Date(d + 'T12:00').toLocaleDateString('en-CA', { weekday: 'short' })}</span></div>`; }).join('');
  $('#days-l').textContent = `even pace ${fmt(even)}/day`;
  const big = Object.entries(per).filter(([d]) => d <= td).sort((a, b) => b[1] - a[1])[0];
  const bigItems = big && big[1] > even ? W.items.filter(x => x.date === big[0] && !x.from_jar).sort((a, b) => b.cost - a.cost).slice(0, 2).map(x => x.what) : [];
  $('#days-r').textContent = bigItems.length ? `${DAYNAME(big[0])} was the big day: ${bigItems.join(' + ')}.` : W.items.length ? `${W.items.length} purchase${W.items.length > 1 ? 's' : ''} so far.` : 'Nothing yet this week.';
  $('#w-buckets').innerHTML = tiles(W.buckets);
  // savings chart
  const S = W.savings;
  if (S) {
    $('#sv-eyebrow').textContent = `The term · savings, ${dshort(S.start)} → ${dshort(S.end_date)}`;
    $('#sv-now').innerHTML = `${fmt(S.current)}` + (S.gap != null ? ` <em style="color:${S.gap >= 0 ? 'var(--free)' : 'var(--bad)'}">${fmt(Math.abs(S.gap))} ${S.gap >= 0 ? 'above' : 'below'} the plan line</em>` : W.before_term ? ' <em class="muted">the plan line starts with the term</em>' : '');
    $('#sv-chart').innerHTML = savingsChart(S);
  } else {
    $('#sv-now').textContent = 'Add your Savings balance once in config.toml to see the chart.';
    $('#sv-chart').innerHTML = '';
  }
  // jar, house, streak
  const J = T.jar || { balance: 0, used: 0, items: [], weeks_under: 0 };
  $('#w-jar').innerHTML = `<div class="wk-eyebrow">Leftover jar</div><div class="m-row"><svg width="46" height="60" viewBox="0 0 74 96" aria-hidden="true"><rect x="16" y="2" width="42" height="10" rx="4" fill="var(--line-2)"/><path d="M10 18h54v66a10 10 0 0 1-10 10H20A10 10 0 0 1 10 84Z" fill="none" stroke="var(--line-2)" stroke-width="4"/><rect x="13" y="${92 - Math.min(70, Math.max(0, J.balance) / 2)}" width="48" height="${Math.min(70, Math.max(0, J.balance) / 2)}" rx="6" fill="var(--free)" opacity=".85"/></svg><div class="m-v ${J.balance < 0 ? 'neg' : ''}">${J.balance < 0 ? '−' : ''}${fmt(Math.abs(J.balance))}</div></div>
    <p>${J.balance < 0 ? 'More came out of the jar than went in; the extra came from your April money.' : J.weeks_under ? `From ${J.weeks_under} week${J.weeks_under > 1 ? 's' : ''} under budget${J.used ? `, ${fmt(J.used)} used` : ''}. Tap <b>Jar</b> on a big buy to pay from here.` : 'Weeks you finish under budget fill this. Tap Jar on a big buy to pay from it.'}</p>`;
  const H = D.house;
  $('#w-house').innerHTML = `<div class="wk-eyebrow wk-split"><span>House tab</span><a class="link wk-note" data-go="house">Open</a></div>` + (H && H.roommate ? (Math.abs(H.balance) < .5 ? `<div class="m-v">All square</div><p>Nothing owed either way.</p>` : `<p style="font-size:15px">${H.balance > 0 ? `${esc(H.roommate)} owes you` : `You owe ${esc(H.roommate)}`}</p><div class="m-v">${fmt2(Math.abs(H.balance))}</div>`) : `<p>Not set up yet.</p>`);
  const st = W.streak || 0;
  $('#w-streak').innerHTML = `<div class="wk-eyebrow">Streak</div><div class="m-v">${st} week${st === 1 ? '' : 's'}</div><div class="wk-dots">${[0, 1, 2].map(i => `<i class="${i < st ? 'on' : ''}"></i>`).join('')}</div><p>${W.before_term ? 'Weeks on budget in a row show up here.' : st ? `On budget in a row. Finish this week under ${fmt(W.allowance)} for ${st + 1}.` : `Finish this week under ${fmt(W.allowance)} to start one.`}</p>`;
  wireSplits($('#w-jar'), loadWeek);
  $('#w-items').innerHTML = itemRows(W.items); wireSplits($('#w-items'), loadWeek);
  $('#w-msgs').innerHTML = (D.messages || []).map(m => `<li class="msg"><div>${esc(m.title)}</div><div class="desc">${esc(m.body).replace(/\n/g, '<br>')}</div><div class="desc">${ago(m.created)}</div></li>`).join('') || '<li class="empty">No messages yet. The recap comes Sunday evening.</li>';
  document.querySelectorAll('#w-house [data-go]').forEach(a => a.onclick = () => go(a.dataset.go));
}
setInterval(tickClock, 30000);

// ───────── MONTH ─────────
async function loadMonth() {
  const M = await api('/api/month?month=' + month());
  if (!M.active) return;
  fillMonths(termMonths(M.term));
  const T = M.term, diff = T.projected_end_left - T.plan_end_left;
  $('#m-kpis').innerHTML = [
    ['Spent this month', fmt(M.spent), `of about ${fmt(M.budget)} (${fmt(T.weekly)}/week)`],
    ['Left this month', fmt(M.budget - M.spent), M.spent > M.budget ? 'over for the month' : 'at the weekly pace'],
    ['End of April', fmt(T.projected_end_left), Math.abs(diff) < 1 ? 'right on plan' : diff > 0 ? `${fmt(diff)} ahead of plan` : `${fmt(-diff)} behind plan`],
  ].map(([l, v, f]) => `<div class="card kpi"><div class="label">${l}</div><div class="val">${v}</div><div class="foot">${esc(f)}</div></div>`).join('');
  $('#m-buckets').innerHTML = bucketRows(M.buckets);
  $('#m-weeks').innerHTML = '<tr><th>Week</th><th>Dates</th><th class="num">Allowance</th><th class="num">Spent</th><th class="num">Left</th></tr>' + M.weeks.map(w =>
    `<tr class="${w.current ? 'cur' : ''}"><td>${w.n}</td><td class="sec">${range(w.start, w.end)}</td><td class="num">${fmt(w.allowance)}</td><td class="num">${w.future ? '—' : fmt(w.spent)}</td>
     <td class="num ${w.future ? 'muted' : w.left < 0 ? 'neg' : 'pos'}">${w.future ? '' : fmt(w.left)}</td></tr>`).join('');
  $('#m-top').innerHTML = '<tr><th>Where</th><th class="num">Times</th><th class="num">Your cost</th></tr>' + (M.top.map(([n, v, c]) => `<tr><td>${esc(n)}</td><td class="num sec">${c}</td><td class="num">${fmt2(v)}</td></tr>`).join('') || '<tr><td colspan=3 class="empty">Nothing yet.</td></tr>');
  $('#m-items').innerHTML = itemRows(M.items, { empty: 'Nothing this month yet.' }); wireSplits($('#m-items'), loadMonth);
  const cps = Object.entries(M.checkpoints || {}).sort();
  $('#m-checks').innerHTML = cps.map(([d, v]) => `<div class="callout">${dshort(d)}<b>${fmt(v)}</b>in Savings or more</div>`).join('') || '';
}
function termMonths(T) { const out = []; if (!T.start) return [thisMonth]; let d = new Date(T.start + 'T12:00'); const e = new Date(T.end + 'T12:00');
  while (d <= e) { out.push(d.toISOString().slice(0, 7)); d = new Date(d.getFullYear(), d.getMonth() + 1, 15); } return out; }

// ───────── HOUSE ─────────
$('#hs-sync').onclick = async () => { const b = $('#hs-sync'); b.disabled = true; b.classList.add('spin');
  try { const r = await api('/api/house/sync', { method: 'POST' });
    toast(r.ok ? (r.pulled || r.pushed || r.removed ? `Synced · ${r.pulled} on the sheet, ${r.pushed} sent, ${r.removed} removed` : 'Synced · nothing new') : (r.error || 'Sync failed'));
  } finally { b.disabled = false; b.classList.remove('spin'); loadHouse(); } };
async function loadHouse() {
  const H = await api('/api/house');
  const b = H.balance, them = H.roommate || 'your roommate';
  $('#hs-big').innerHTML = Math.abs(b) < 0.5 ? 'All square' : bigMoney(b);
  $('#hs-eyebrow').textContent = Math.abs(b) < 0.5 ? 'House tab' : b > 0 ? `${them} owes you` : `You owe ${them}`;
  $('#hs-sub').innerHTML = `Since ${dshort(H.start)}. This month the house spent <b>${fmt2(H.month_total)}</b> together.` + (Math.abs(b) >= 0.5 ? ` Settle up with an e-transfer and Ledger adds it to the tab by itself.` : '');
  $('#hs-setup').classList.toggle('hidden', H.connected);
  $('#hs-status').innerHTML = H.connected ? `Shared sheet connected · synced ${ago(H.last_sync)} · checks every 10 min on its own` : 'Shared sheet not connected yet — showing your side only';
  $('#hs-sync').classList.toggle('hidden', !H.connected);
  $('#hs-list').innerHTML = H.entries.length ? H.entries.map(e => {
    const eff = e.effect, who = e.paid_by === H.me ? 'You' : e.paid_by;
    const what = e.type === 'Settle-up' ? `${who === 'You' ? 'You' : esc(who)} paid ${who === 'You' ? esc(them) : 'you'} back` : esc(e.what || e.category || 'House');
    const forw = e.type === 'Settle-up' ? '' : (e.for_whom === 'Both' ? 'split' : e.for_whom === H.me ? 'for you' : `for ${esc(e.for_whom)}`);
    return `<li><span class="it-d">${dshort(e.date)}</span><div class="it-m"><div>${what}</div><div class="desc">${e.type === 'Settle-up' ? 'settle-up' : `${who} paid ${fmt2(e.amount)} · ${forw}`}${e.category ? ' · ' + esc(e.category) : ''}${e.source === 'ledger' ? ' · from your bank' : ' · from the sheet'}</div></div>
      <div class="it-r"><b class="${eff > 0 ? 'pos' : eff < 0 ? 'neg' : 'muted'}">${eff > 0 ? '+' : eff < 0 ? '−' : ''}${fmt2(Math.abs(eff))}</b></div></li>`; }).join('')
    : '<li class="empty">Nothing on the tab yet.</li>';
}

// ───────── ACTIVITY ─────────
function catSelect(cur, cls = 'catsel') {
  const groups = {}; CATS.forEach(c => (groups[c.grp] ||= []).push(c.name));
  return `<select class="${cls}">` + Object.entries(groups).map(([g, cs]) => `<optgroup label="${esc(g)}">` + cs.map(c => `<option ${c === cur ? 'selected' : ''}>${esc(c)}</option>`).join('') + '</optgroup>').join('') + '</select>';
}
async function loadActivity() { await loadReview(); await loadTx(); }
async function loadReview() {
  const rows = await api('/api/transactions?review=1&limit=1000');
  const groups = new Map();
  rows.forEach(t => { const key = (t.counterparty || t.merchant || t.description) + (t.amount > 0 ? '|in' : '|out');
    if (!groups.has(key)) groups.set(key, { first: t, ids: [], total: 0, n: 0 }); const g = groups.get(key); g.ids.push(t.id); g.total += t.amount; g.n++; });
  const G = [...groups.values()].sort((a, b) => b.n - a.n || Math.abs(b.total) - Math.abs(a.total));
  $('#reviewcard').classList.toggle('hidden', !G.length);
  $('#reviewtable').innerHTML = G.map((g, i) => { const t = g.first, name = t.counterparty ? title(t.counterparty) : (t.merchant || t.description);
    const hint = t.confidence ? 'read by AI — check the amount' : t.counterparty ? (t.amount > 0 ? 'money from this person' : 'money sent to this person') : esc(t.description);
    return `<tr data-g="${i}"><td><div>${esc(name)}</div><div class="desc">${hint}${t.memo ? ' · “' + esc(t.memo) + '”' : ''}</div></td>
      <td class="sec" style="white-space:nowrap">${g.n}× · ${dshort(t.date)}</td><td>${catSelect(t.category)}</td>
      <td class="num" style="font-weight:600">${g.total > 0 ? '+' : ''}${fmt2(g.total)}</td>
      <td class="num" style="white-space:nowrap"><button class="btn primary small save">${g.n > 1 ? 'Apply to all ' + g.n : 'Save'}</button> <button class="btn small ok">Looks right</button></td></tr>`; }).join('');
  $$('#reviewtable tr[data-g]').forEach(tr => { const g = G[+tr.dataset.g];
    const act = async () => { await api('/api/tx/' + g.first.id, { method: 'POST', body: { category: tr.querySelector('.catsel').value, apply_all: true } });
      await api('/api/review/ok', { method: 'POST', body: { ids: g.ids } }); };
    tr.querySelector('.save').onclick = async () => { await act(); toast('Saved — future ones will follow'); loadActivity(); };
    tr.querySelector('.ok').onclick = async () => { await act(); loadActivity(); }; });
  badges(rows.length);
}
$('#okall').onclick = async () => { await api('/api/review/ok', { method: 'POST', body: {} }); loadActivity(); };
async function loadTx() {
  const p = new URLSearchParams();
  if (!$('#f-allm').checked) p.set('month', month());
  [['q', '#f-q'], ['category', '#f-cat'], ['account_id', '#f-acct'], ['kind', '#f-kind']].forEach(([k, s]) => { if ($(s).value) p.set(k, $(s).value); });
  const rows = await api('/api/transactions?' + p);
  $('#tx-count').textContent = `${rows.length} shown · net ${fmt2(rows.reduce((a, t) => a + t.amount, 0))}`;
  $('#txtable').innerHTML = '<tr><th>Date</th><th>Merchant</th><th class="acct">Account</th><th>Category</th><th class="num">Amount</th><th>House</th><th>Note</th></tr>' + (rows.map(t => {
    const who = t.counterparty ? 'everyone from ' + title(t.counterparty) : 'all ' + (t.merchant || '');
    const badge = t.kind === 'transfer' ? `<span class="tag">${t.link_id ? 'transfer ⇄' : 'transfer'}</span>` : ['refund', 'reimbursement'].includes(t.kind) ? `<span class="tag">${t.kind}</span>` : '';
    const trip = (t.tags || '').includes('trip:') ? `<span class="tag">✈ ${esc(t.tags.split('trip:')[1].split(',')[0])}</span>` : '';
    return `<tr data-id="${t.id}"><td>${dshort(t.date)}</td>
      <td><div>${esc(t.merchant || t.description)} ${badge} ${trip} ${t.status === 'pending' ? '<span class="tag" title="From an alert; confirmed when a statement arrives">alert</span>' : ''}</div>
        <div class="desc" title="${esc(t.description)}">${esc(t.description)}${t.memo ? ' · “' + esc(t.memo) + '”' : ''}</div></td>
      <td class="acct sec" style="font-size:12px;white-space:nowrap">${esc(t.account_name || t.account_id)}</td>
      <td>${catSelect(t.category)}<div class="applybar hidden"><button class="btn primary small one">Just this</button><button class="btn small all">${esc(who.length > 30 ? who.slice(0, 29) + '…' : who)}</button></div></td>
      <td class="num ${t.kind === 'transfer' ? 'muted' : t.amount > 0 ? 'pos' : ''}" style="font-weight:600" title="${t.kind === 'transfer' ? 'Money moved between your own accounts: not income, not spending' : ''}">${t.kind === 'transfer' ? '⇄ ' + fmt2(Math.abs(t.amount)) : (t.amount > 0 ? '+' : '') + fmt2(t.amount)}</td>
      <td>${['expense', 'refund'].includes(t.kind) && !ASIDE.includes(t.category) ? (sh => `<button class="chip ${sh ? 'on' : ''}" data-split="${t.id}" data-v="${sh ? 1 : 0}">${sh ? 'Split ½' : 'Just me'}</button>`)(t.shared == null ? SPLIT.includes(t.category) : !!t.shared) : ''}</td>
      <td><input class="note" placeholder="note" value="${esc(t.note || '')}" style="width:110px;font-size:12px;padding:4px 6px"></td></tr>`; }).join('') || '<tr><td colspan=7 class="empty">Nothing matches.</td></tr>');
  wireSplits($('#txtable'), loadTx);
  $$('#txtable tr[data-id]').forEach(tr => { const id = tr.dataset.id, sel = tr.querySelector('.catsel'), bar = tr.querySelector('.applybar');
    sel.onchange = () => bar.classList.remove('hidden');
    const save = async all => { const r = await api('/api/tx/' + id, { method: 'POST', body: { category: sel.value, apply_all: all } });
      toast(all ? `Rule saved · ${r.recategorized} others updated` : 'Saved'); loadTx(); };
    bar.querySelector('.one').onclick = () => save(false); bar.querySelector('.all').onclick = () => save(true);
    const note = tr.querySelector('.note'); note.onchange = () => api('/api/tx/' + id, { method: 'POST', body: { note: note.value, category: sel.value } }).then(() => toast('Note saved')); });
}
let qt; $('#f-q').oninput = () => { clearTimeout(qt); qt = setTimeout(loadTx, 250); };
['#f-cat', '#f-acct', '#f-kind', '#f-allm'].forEach(s => $(s).onchange = loadTx);


// ───────── SYSTEM ─────────
async function loadSystem() {
  const D = await api('/api/system');
  VERSION = D.version;
  const ph = D.phone, up = D.updates;
  $('#y-phone').innerHTML = !ph.installed
    ? `<p>Not set up yet. Install <b>Tailscale</b> on this laptop and on your phone, and sign in to both with the same account. Ledger notices within a couple of minutes and gives you the link here.</p>`
    : !ph.running ? `<p>Tailscale is installed but not signed in on this laptop. Open Tailscale from the system tray and sign in.</p>`
    : ph.enable_url ? `<p>One last step, once: Tailscale needs HTTPS switched on for your account.</p><p><a class="btn primary" href="${esc(ph.enable_url)}" target="_blank" rel="noopener">Switch on HTTPS</a></p><p class="muted">Ledger finishes the rest by itself a minute or two after.</p>`
    : ph.serving ? `<p class="pos" style="font-weight:650">On</p><p>Open this on your phone (with Tailscale on):</p><p><a class="link" style="font-size:16px;word-break:break-all" href="${esc(ph.url)}">${esc(ph.url)}</a></p><p class="muted">Then Share → Add to Home Screen to get it as an app.</p>`
    : `<p>Tailscale is signed in, but Ledger couldn't turn on its link yet.</p><p class="muted">${esc(ph.error || 'Trying again in a couple of minutes.')}</p>`;
  const v = up.current || {};
  $('#y-update').innerHTML = `<p>Running <b>${esc(v.sha || '?')}</b>${v.date ? ' from ' + dshort(v.date) : ''}${v.subject ? `<br><span class="muted">${esc(v.subject)}</span>` : ''}</p>
    <p class="sec">${up.auto ? `Checks every ${up.every} minutes (${up.method === 'git' ? 'with git' : 'by download'}).` : 'Automatic updates are off.'}
    ${up.checked ? `Last check ${ago(up.checked)}: ${esc(up.status)}.` : 'First check runs a few minutes after Ledger starts.'}</p>
    ${up.error ? `<p class="neg">${esc(up.error)}</p>` : ''}<button class="btn small" id="upnow">Check now</button>`;
  $('#upnow').onclick = async () => { $('#upnow').disabled = true; $('#upnow').textContent = 'Checking…';
    await api('/api/update', { method: 'POST' }); setTimeout(() => go('system'), 20000); };
  const src = (name, ok, detail, state) => `<div class="src"><div class="nm"><span class="st ${state || (ok ? 'ok' : 'bad')}">${state === 'off' ? 'off' : ok ? 'ok' : 'problem'}</span>${esc(name)}</div><div class="sec" style="margin-top:4px">${detail}</div></div>`;
  const bykey = Object.fromEntries(D.sources.map(s => [s.key, s]));
  $('#y-sources').innerHTML = [
    ...D.inboxes.map(i => { const s = bykey['inbox:' + i.address] || {}; const ok = i.has_password && !(s.fail_streak > 0);
      return src(i.address, ok, !i.has_password ? 'No app password in .env yet' : s.fail_streak ? esc(s.last_error) : `Last check ${ago(s.last_ok)} · ${s.items || 0} new so far`); }),
    src('Downloads watcher', true, D.watch.length ? `Watching ${D.watch.map(esc).join(', ')} for bank exports` : 'Off', D.watch.length ? null : 'off'),
    src('Local AI (reads unknown emails & merchants)', D.ai !== 'none', D.ai !== 'none' ? `Using ${D.ai}` : ({
      'no-model': D.ai_pull?.error ? `Model download failed: ${esc(D.ai_pull.error)}. Ledger will try again later.` : 'Ollama is running. Ledger is about to download the model.',
      'pulling': D.ai_pull?.total ? `Downloading the AI model: ${Math.round(D.ai_pull.done / D.ai_pull.total * 100)}% of ${(D.ai_pull.total / 1e9).toFixed(1)} GB` : 'Downloading the AI model…',
      'stopped': 'Ollama is installed — starting it…',
      'missing': 'Not installed yet. In PowerShell: irm https://ollama.com/install.ps1 | iex',
    }[D.ai_state] || 'Off — unknown emails wait in the list below'), D.ai === 'none' ? 'off' : null),
    src('Telegram', D.telegram, D.telegram ? 'Alerts, morning brief + chat active' : 'Run `python -m ledger setup` to link your bot', D.telegram ? null : 'off'),
    src('Apple Pay shortcut', D.applepay, D.applepay ? 'Ready — taps appear instantly' : 'Run `python -m ledger setup` to create its token', D.applepay ? null : 'off'),
    src('Phone widget', D.widget, D.widget ? 'Token set — see phone/ledger-widget.js' : 'Run `python -m ledger setup`', D.widget ? null : 'off'),
    src('Secrets', true, `Stored in ${esc(D.secrets)}`),
  ].join('');
  $('#y-paths').textContent = `Data folder: ${D.home}`;
  $('#y-quality').innerHTML = (D.quality || []).map(q => `<div class="callout">${q.ok ? '✅' : '⚠️'} ${esc(q.label)}<b>${esc(q.value)}</b>${esc(q.hint || '')}</div>`).join('');
  $('#y-accts').innerHTML = '<tr><th>Account</th><th class="num">Balance</th><th>Set</th></tr>' + D.accounts.map(a => `<tr><td>${esc(a.name)}<div class="desc">${esc(a.id)}${a.source ? ' · from ' + esc(a.source) : ''}</div></td>
    <td class="num">${a.balance == null ? '<span class="muted">unknown</span>' : fmt2(a.balance) + (a.approx ? ' ≈' : '')}</td>
    <td><form class="row balf" data-a="${esc(a.id)}"><input placeholder="${a.type === 'credit' ? 'owed, e.g. 320' : 'e.g. 1250'}" style="width:110px"><button class="btn small">Set</button></form></td></tr>`).join('');
  $$('.balf').forEach(f => f.onsubmit = async e => { e.preventDefault(); const v = parseFloat(f.querySelector('input').value); if (isNaN(v)) return;
    const acct = D.accounts.find(a => a.id === f.dataset.a); await api('/api/balance', { method: 'POST', body: { account_id: f.dataset.a, balance: acct.type === 'credit' ? -Math.abs(v) : v } });
    toast('Balance saved — Ledger keeps it current from here'); loadSystem(); });
  $('#y-unparsed').innerHTML = D.unparsed.length ? '<tr><th>Email</th><th></th></tr>' + D.unparsed.map(u => `<tr><td>${esc(u.subject)}<div class="desc">${esc(u.sender)} · ${u.date}</div></td><td class="num"><button class="btn small dis" data-m="${esc(u.msg_id)}">Dismiss</button></td></tr>`).join('') : '<tr><td class="empty">None — every bank email was understood.</td></tr>';
  $$('.dis').forEach(b => b.onclick = async () => { await api('/api/unparsed/dismiss', { method: 'POST', body: { msg_id: b.dataset.m } }); loadSystem(); });
  $('#y-rules').innerHTML = '<tr><th>When</th><th>Then</th><th></th></tr>' + (D.rules.map(r => `<tr><td>${esc(r.field)} is <b>${esc(r.pattern)}</b> <span class="muted">${r.direction ? '(money ' + r.direction + ')' : ''}</span></td>
    <td><span class="tag">${esc(r.category)}</span> ${r.kind ? '<span class="muted">as ' + r.kind + '</span>' : ''} ${r.origin === 'ai' ? '<span class="muted">· AI</span>' : ''}</td><td class="num"><button class="btn small del" data-id="${r.id}">✕</button></td></tr>`).join('') || '<tr><td colspan=3 class="empty">No custom rules yet.</td></tr>');
  $$('.del').forEach(b => b.onclick = async () => { const r = await api('/api/rules/' + b.dataset.id, { method: 'DELETE' }); toast(`Rule removed · ${r.recategorized} updated`); loadSystem(); });
  $('#y-budgets').innerHTML = D.categories.filter(c => c.kind === 'expense').map(c => `<div><span>${esc(c.name)}</span><input class="bud" data-c="${esc(c.name)}" value="${c.budget ?? ''}" placeholder="auto"></div>`).join('');
  $$('.bud').forEach(i => i.onchange = () => api('/api/budget', { method: 'POST', body: { category: i.dataset.c, budget: parseFloat(i.value) || null } }).then(() => toast('Budget saved')));
  $('#y-log').innerHTML = '<tr><th>When</th><th>What happened</th></tr>' + D.sync_log.map(l => { const s = l.summary || {}; const e = s.email || {};
    return `<tr><td class="muted" style="white-space:nowrap">${ago(l.at)}</td><td>${[e.new ? `${e.new} new from email` : '', e.merged ? `${e.merged} merged` : '', s.transfers_linked ? `${s.transfers_linked} transfers paired` : '', e.errors ? `${e.errors} inbox error(s)` : '', s.demo ? 'demo data' : ''].filter(Boolean).join(' · ') || 'nothing new'}</td></tr>`; }).join('');
}

// ───────── shared ─────────
function fillMonths(list) { const sel = $('#month'), cur = sel.value || thisMonth, ms = [...new Set([thisMonth, ...list])].sort().reverse();
  sel.innerHTML = ms.map(m => `<option value="${m}">${mname(m, true)}</option>`).join(''); sel.value = ms.includes(cur) ? cur : thisMonth; }
function setSync(at) { $('#lastsync').textContent = 'Synced ' + ago(at); const stale = !at || (Date.now() - new Date(at.replace(' ', 'T') + 'Z')) > 40 * 60000; $('#pulse').classList.toggle('stale', stale); $('#pulse2')?.classList.toggle('stale', stale); }
function badges(review, health) {
  if (review != null) { $('#rbadge').textContent = review; $('#rbadge').classList.toggle('hidden', !review); }
  if (health) $('#hbadge').classList.toggle('hidden', health.ok);
}
$('#syncbtn').onclick = async () => { const b = $('#syncbtn'); b.disabled = true; $('#lastsync').textContent = 'Checking…';
  try { const r = await api('/api/sync', { method: 'POST' }); toast((r.log || []).filter(l => l.trim()).slice(-1)[0]?.trim() || 'Synced'); } finally { b.disabled = false; load(); } };

// live: refresh the open page when new data lands (sync, Apple Pay tap, edits on another device)
setInterval(async () => { if (document.hidden) return; try { const v = (await api('/api/version')).version;
  if (VERSION != null && v !== VERSION) { VERSION = v; await load(); toast('Updated'); } } catch (e) { } }, 15000);
setInterval(() => { if (!document.hidden) api('/api/version').then(v => setSync(v.last_sync)).catch(() => {}); }, 60000);

document.addEventListener('toggle', e => { if (e.target.matches?.('details.more') && e.target.open) Object.values(charts).forEach(c => c.resize()); }, true);
window.addEventListener('hashchange', () => { const h = location.hash.slice(1); if (h && h !== page && $('#p-' + h)) go(h); });

(async function init() {
  const M = await api('/api/meta');
  CATS = M.categories; ACCTS = M.accounts; SPLIT = M.split_default || []; ASIDE = M.set_aside || [];
  $('#f-cat').innerHTML += CATS.map(c => `<option>${esc(c.name)}</option>`).join('');
  $('#f-acct').innerHTML += ACCTS.map(a => `<option value="${esc(a.id)}">${esc(a.name)}</option>`).join('');
  const h = location.hash.slice(1); await go(['week', 'month', 'house', 'activity', 'system'].includes(h) ? h : 'week');
})();
