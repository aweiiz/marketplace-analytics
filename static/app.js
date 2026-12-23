'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const rubFmt = d => new Intl.NumberFormat('ru-RU', { minimumFractionDigits: d, maximumFractionDigits: 2 });
const num = k => rubFmt(k % 100 ? 2 : 0).format((k || 0) / 100).replace('-', '−');
const rub = k => num(k) + '\u00a0₽';
const pct = x => x == null ? '—' : (x * 100).toLocaleString('ru-RU', { maximumFractionDigits: 1 }).replace('-', '−') + '\u00a0%';
const day = iso => iso.split('-').reverse().join('.');
const isoDay = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

const COSTS = { commission: 'Комиссия', logistics: 'Логистика', ads: 'Реклама' };
const int = n => String(n).replace('-', '−');
const plus = parts => parts.join(' + ').replaceAll('+ −', '− ');
const isReturn = o => o.kind === 'return';
const lotsText = o => plus(o.lots.map(l => `${int(l.qty)} × ${num(l.unit_cost)}`)) || 'брак, не вернулся на склад';
const fee = (sale, ret) => o => isReturn(o) ? ret : sale;
// Каждый показатель: название, правило и расчёт по одной операции (продаже или возврату).
const METRICS = {
  revenue: ['Выручка', 'Количество × цена продажи, минус возвраты', s => `${int(s.qty)} × ${num(s.unit_price)}`],
  cogs: ['Себестоимость', 'FIFO: сначала списываются самые ранние партии. Годный возврат приходит в свою партию', s => plus(s.lots.map(l => `${int(l.qty)} × ${num(l.unit_cost)} (партия от ${day(l.date)})`)) || 'брак, не вернулся на склад'],
  commission: ['Комиссия', 'Комиссия площадки по каждой продаже, минус возвращённая', fee('из продажи', 'возврат комиссии')],
  logistics: ['Логистика', 'Логистика по каждой продаже и возврату', fee('из продажи', 'обратная логистика')],
  ads: ['Реклама', 'Реклама по каждой продаже', fee('из продажи', '—')],
  expenses: ['Расходы площадок', 'Комиссия + логистика + реклама', s => plus([num(s.commission), num(s.logistics), num(s.ads)])],
  profit: ['Прибыль', 'Выручка − себестоимость − расходы площадок', s => `${num(s.revenue)} − ${paren(s.cogs)} − ${paren(s.expenses)}`],
};

const paren = k => k < 0 ? `(${num(k)})` : num(k);

let data, tab = 'sales', requestNo = 0;
const filters = $('#filters');

function query() {
  return new URLSearchParams([...new FormData(filters)].filter(([, v]) => v));
}

async function load() {
  const mine = ++requestNo;
  $('#main').classList.add('busy');
  try {
    const r = await fetch('/api/report?' + query());
    if (!r.ok) throw new Error();
    const fresh = await r.json();
    if (mine !== requestNo) return; // пришёл ответ на устаревший фильтр
    data = fresh;
    fillRefs();
    render();
  } catch {
    if (mine === requestNo) $('#main').innerHTML = '<p class="empty">Не удалось загрузить отчёт. Проверьте, что сервер запущен, и обновите страницу.</p>';
  } finally {
    if (mine === requestNo) $('#main').classList.remove('busy');
  }
}

function fillRefs() {
  const opts = (rows, v) => rows.map(r => `<option value="${esc(r[v])}">${esc(r.name)}</option>`).join('');
  const { products, marketplaces } = data.refs;
  const set = (el, html) => { const v = el.value; el.innerHTML = html; if (v) el.value = v; };
  set(filters.product_id, '<option value="">Все</option>' + opts(products, 'id'));
  set(filters.marketplace, '<option value="">Все</option>' + opts(marketplaces, 'code'));
  set($('#sale [name=product]'), opts(products, 'name'));
  set($('#sale [name=marketplace]'), opts(marketplaces, 'code'));
  $('#productList').innerHTML = opts(products, 'name');
}

const share = (part, whole) => whole > 0 ? pct(part / whole) : '—';
const signed = k => `<span class="${k < 0 ? 'neg' : ''}">${rub(k)}</span>`;
// Минус у себестоимости и расходов - это возврат денег, красным его не показываем.
const tone = (metric, k) => metric === 'profit' || metric === 'revenue' ? signed(k) : rub(k);
// Кликабельное число: открывает операции, из которых оно сложилось.
const drill = (metric, value, scope = {}) =>
  `<button data-metric="${metric}" data-scope="${esc(JSON.stringify(scope))}" title="Показать расчёт">${tone(metric, value)}</button>`;

function render() {
  const t = data.totals;
  $('#main').innerHTML = syncCard() + (data.operations.length ? summary(t) + productTable() + marketTable() + expenseBars() :
    '<section class="card"><h2>За выбранный период продаж нет</h2><p class="note">Измените фильтры или добавьте продажу.</p></section>')
    + stockCard() + operations();
}

function syncCard() {
  const { last, pending } = data.sync;
  if (!last && !pending.length) return '';
  const time = last && new Date(last.finished_at).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
  const options = data.refs.products.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join('');
  const seen = new Set();
  const row = p => {
    const where = `<b>${esc(p.marketplace_name)}, ${p.kind === 'sale' ? 'продажа' : 'возврат'} ${esc(p.external_id)}.</b> ${esc(p.error)}`;
    const key = p.marketplace + p.unknown_sku;
    if (!p.unknown_sku || seen.has(key)) return `<li>${where}</li>`;
    seen.add(key);
    return `<li>${where} <form class="link-form" data-market="${esc(p.marketplace)}" data-sku="${esc(p.unknown_sku)}">
      <select name="product_id" aria-label="Товар для карточки ${esc(p.unknown_sku)}" required><option value="">Какой это товар?</option>${options}</select>
      <button class="btn">Связать</button></form></li>`;
  };
  return `<section class="card sync">
    ${last ? `<p><b>Загрузка с площадок ${time}</b> <span class="note">(имитация API)</span>: новых ${last.created}, изменено ${last.updated}, без изменений ${last.unchanged}.</p>` : ''}
    ${last && last.changes.length ? `<ul>${last.changes.map(c => `<li>${esc(c)}</li>`).join('')}</ul>` : ''}
    ${pending.length ? `<p class="warn"><b>⚠ Не вошло в отчёт: ${pending.length}</b></p><ul>${pending.map(row).join('')}</ul>` : ''}
  </section>`;
}

function summary(t) {
  const best = data.products[0], worst = data.products.at(-1);
  const topCost = Object.keys(COSTS).reduce((a, b) => t[b] > t[a] ? b : a);
  let say = best.profit > 0 ? `Больше всего прибыли принёс ${esc(best.product)}: ${rub(best.profit)}.` : 'Прибыльных товаров за период нет.';
  if (worst.profit < 0) say += ` В убытке ${esc(worst.product)}: ${rub(worst.profit)}.`;
  if (t[topCost] > 0) say += ` Крупнейший расход площадок: ${COSTS[topCost].toLowerCase()}, ${rub(t[topCost])}.`;

  // Водопад: каждый вычет начинается там, где закончился предыдущий.
  // Комиссия бывает отрицательной (возвраты), поэтому шкала строится по всем точкам.
  const points = [0, t.revenue];
  for (const m of ['cogs', ...Object.keys(COSTS)]) points.push(points.at(-1) - t[m]);
  const min = Math.min(...points), span = Math.max(...points) - min || 1;
  const x = v => (v - min) / span * 100;
  let at = t.revenue;
  const row = (metric, from, to, color, cls = '') => `
    <button class="${cls}" data-metric="${metric}" data-scope="{}">
      <span>${METRICS[metric][0]}</span>
      <span class="track">${from === to ? '' : `<i style="left:${x(Math.min(from, to))}%;width:${Math.abs(to - from) / span * 100}%;background:var(--${color})"></i>`}</span>
      <span class="num">${cls || !t[metric] ? rub(t[metric]) : rub(-t[metric])}</span><span class="num pct">${share(t[metric], t.revenue)}</span>
    </button>`;
  const steps = ['cogs', ...Object.keys(COSTS)].map(m => { const from = at; at -= t[m]; return row(m, from, at, m); }).join('');

  return `<section class="card summary">
    <div class="hero">
      <h2>Прибыль за период</h2>
      ${drill('profit', t.profit)}
      <p>Маржинальность ${pct(t.margin)}</p>
      <p class="say">${say}</p>
      <dl><div><dt>Выручка</dt><dd>${drill('revenue', t.revenue)}</dd></div>
          <div><dt>Расходы площадок</dt><dd>${drill('expenses', t.expenses)}</dd></div>
          <div><dt>В остатках</dt><dd>${drill('stock', data.stock.value)}</dd></div></dl>
    </div>
    <div><div class="head"><h2>Из выручки в прибыль</h2><span class="note">% от выручки. Нажмите на строку, чтобы увидеть операции</span></div>
      <div class="flow">${row('revenue', 0, t.revenue, 'blue', 'total')}${steps}${row('profit', 0, t.profit, t.profit < 0 ? 'loss' : 'blue', 'total')}</div>
    </div></section>`;
}

const HEAD = '<th class="num">Продано</th><th class="num">Выручка</th><th class="num">Себестоимость</th><th class="num">Расходы</th><th class="num">Прибыль</th><th class="num">Маржа</th>';
const cellsOf = (r, scope) => `<td class="num">${int(r.qty)}\u00a0шт.</td>` +
  ['revenue', 'cogs', 'expenses', 'profit'].map(m => `<td class="num">${drill(m, r[m], scope)}</td>`).join('') + `<td class="num">${pct(r.margin)}</td>`;

function productTable() {
  return `<section class="card"><h2>Товары</h2><div class="scroll"><table>
    <thead><tr><th>Товар</th>${HEAD}</tr></thead><tbody>
    ${data.products.map(r => `<tr><td>${esc(r.product)}</td>${cellsOf(r, { product_id: r.product_id })}</tr>`).join('')}
    <tr class="sum"><td>Итого</td>${cellsOf(data.totals, {})}</tr></tbody></table></div></section>`;
}

function marketTable() {
  return `<section class="card"><h2>Площадки</h2><div class="scroll"><table>
    <thead><tr><th>Площадка и товар</th>${HEAD}</tr></thead><tbody>
    ${data.marketplaces.map(m => `<tr class="sum"><td>${esc(m.marketplace_name)}</td>${cellsOf(m, { marketplace: m.marketplace })}</tr>` +
      data.cells.filter(c => c.marketplace === m.marketplace).map(c =>
        `<tr><td class="note">${esc(c.product)}</td>${cellsOf(c, { marketplace: c.marketplace, product_id: c.product_id })}</tr>`).join('')).join('')}
    </tbody></table></div></section>`;
}

function expenseBars() {
  const rows = [...data.cells].sort((a, b) => b.expenses - a.expenses);
  const max = Math.max(1, ...rows.map(r => r.expenses));
  return `<section class="card half"><h2>Где самые высокие расходы</h2>
    <div class="legend">${Object.entries(COSTS).map(([k, v]) => `<span><i style="background:var(--${k})"></i>${v}</span>`).join('')}</div>
    <div class="bars">${rows.map(r => {
      const parts = Object.entries(COSTS).filter(([k]) => r[k] > 0);
      return `<button data-metric="expenses" data-scope="${esc(JSON.stringify({ marketplace: r.marketplace, product_id: r.product_id }))}"
        title="${Object.entries(COSTS).map(([k, v]) => `${v}: ${rub(r[k])}`).join('\n')}">
        <span class="row"><span>${esc(r.product)}, ${esc(r.marketplace_name)}</span><span class="num">${rub(r.expenses)} <span class="note">${r.revenue > 0 ? pct(r.expenses / r.revenue) + ' выручки' : 'без выручки'}</span></span></span>
        ${r.expenses > 0 ? `<span class="stack" style="width:${r.expenses / max * 100}%">${parts.map(([k]) => `<i style="flex:${r[k]};background:var(--${k})"></i>`).join('')}</span>` : ''}
      </button>`; }).join('')}</div></section>`;
}

function stockCard() {
  const s = data.stock, by = new Map();
  for (const l of data.lots) {
    const g = by.get(l.product_id) || { product: l.product, qty: 0, value: 0 };
    g.qty += l.remaining; g.value += l.remaining * l.unit_cost;
    by.set(l.product_id, g);
  }
  const to = filters.date_to.value;
  return `<section class="card half"><div class="head"><h2>Деньги в остатках</h2><span class="note">${to ? 'на конец ' + day(to) : 'сейчас'}${filters.marketplace.value ? ', общий склад' : ''}</span></div>
    <div class="scroll"><table><thead><tr><th>Товар</th><th class="num">Остаток</th><th class="num">По закупке</th></tr></thead><tbody>
    ${[...by].sort((a, b) => b[1].value - a[1].value).map(([id, g]) =>
      `<tr><td>${esc(g.product)}</td><td class="num">${g.qty}\u00a0шт.</td><td class="num">${drill('stock', g.value, { product_id: id })}</td></tr>`).join('')}
    <tr class="sum"><td>Итого</td><td class="num">${s.qty}\u00a0шт.</td><td class="num">${drill('stock', s.value)}</td></tr></tbody></table></div>
    <p class="note check"><span class="${s.balanced ? 'pos' : 'neg'}">${s.balanced ? '✓ Сходится' : '✗ Не сходится'}</span>: закуплено ${rub(s.purchased)}, списано за вычетом возвратов ${rub(s.cogs)}, осталось ${rub(s.value)}</p></section>`;
}

function operations() {
  const from = filters.date_from.value;
  const lots = data.lots.filter(l => !from || l.date >= from);
  const sales = `<thead><tr><th>Дата</th><th>Площадка</th><th>Товар</th><th class="num">Кол-во</th><th class="num">Цена</th><th class="num">Себестоимость по FIFO</th><th class="num">Расходы</th><th class="num">Прибыль</th></tr></thead><tbody>
    ${data.operations.map(s => `<tr><td>${day(s.date)}</td><td>${esc(s.marketplace_name)}</td><td>${esc(s.product)}${isReturn(s) ? `<br><span class="note">возврат продажи от ${day(s.sale_date)}</span>` : ''}</td><td class="num">${int(s.qty)}</td><td class="num">${rub(s.unit_price)}</td>
      <td class="num">${rub(s.cogs)}<br><span class="note">${lotsText(s)}</span></td><td class="num">${rub(s.expenses)}</td><td class="num">${drill('profit', s.profit, { key: s.key })}</td></tr>`).join('')}</tbody>`;
  const purchases = `<thead><tr><th>Дата</th><th>Товар</th><th class="num">Поступило</th><th class="num">Цена закупки</th><th class="num">Сумма</th><th class="num">Осталось</th></tr></thead><tbody>
    ${lots.map(l => `<tr><td>${day(l.date)}</td><td>${esc(l.product)}</td><td class="num">${l.qty}</td><td class="num">${rub(l.unit_cost)}</td><td class="num">${rub(l.qty * l.unit_cost)}</td><td class="num">${l.remaining}</td></tr>`).join('')}</tbody>`;
  const has = tab === 'sales' ? data.operations.length : lots.length;
  return `<section class="card"><div class="tabs" role="tablist">
      <button role="tab" data-tab="sales" aria-selected="${tab === 'sales'}">Продажи и возвраты (${data.operations.length})</button>
      <button role="tab" data-tab="purchases" aria-selected="${tab === 'purchases'}">Поступления (${lots.length})</button></div>
    ${has ? `<div class="scroll"><table>${tab === 'sales' ? sales : purchases}</table></div>` : '<p class="empty">За период операций нет.</p>'}</section>`;
}

function openDetail(metric, scope) {
  const match = r => Object.entries(scope).every(([k, v]) => r[k] === v);
  let title, rule, value, body;
  if (metric === 'stock') {
    const lots = data.lots.filter(l => match(l) && l.remaining);
    value = lots.reduce((a, l) => a + l.remaining * l.unit_cost, 0);
    [title, rule] = ['Деньги в остатках', 'Непроданные единицы каждой партии × цена закупки'];
    body = `<thead><tr><th>Партия</th><th>Товар</th><th>Расчёт</th><th class="num">Сумма</th></tr></thead><tbody>
      ${lots.map(l => `<tr><td>${day(l.date)}</td><td>${esc(l.product)}</td><td>${l.remaining} из ${l.qty}\u00a0шт. × ${num(l.unit_cost)}</td><td class="num">${rub(l.remaining * l.unit_cost)}</td></tr>`).join('')}`;
  } else {
    const rows = data.operations.filter(match);
    value = rows.reduce((a, s) => a + s[metric], 0);
    let calc;
    [title, rule, calc] = METRICS[metric];
    body = `<thead><tr><th>Дата</th><th>Операция</th><th>Расчёт</th><th class="num">Сумма</th></tr></thead><tbody>
      ${rows.map(s => `<tr><td>${day(s.date)}</td><td>${esc(s.product)}<br><span class="note">${isReturn(s) ? 'возврат, ' : ''}${esc(s.marketplace_name)}, ${Math.abs(s.qty)}\u00a0шт.</span></td><td>${calc(s)}</td><td class="num">${tone(metric, s[metric])}</td></tr>`).join('')}`;
    if (metric === 'profit' && scope.key) {
      const s = rows[0];
      const line = (name, how, v) => `<tr><td>${name}</td><td>${how}</td><td class="num">${v}</td></tr>`;
      body = `<thead><tr><th>Показатель</th><th>Расчёт</th><th class="num">Сумма</th></tr></thead><tbody>` +
        line('Выручка', METRICS.revenue[2](s), rub(s.revenue)) + line('Себестоимость', METRICS.cogs[2](s), rub(-s.cogs)) +
        Object.entries(COSTS).map(([k, v]) => line(v, METRICS[k][2](s), rub(-s[k]))).join('');
    }
  }
  const first = data.operations.find(match) || {};
  const where = scope.key ? `${isReturn(first) ? 'возврат, ' : ''}${first.product}, ${first.marketplace_name}, ${day(first.date)}` : [
    scope.product_id && data.refs.products.find(p => p.id === scope.product_id).name,
    scope.marketplace && data.refs.marketplaces.find(m => m.code === scope.marketplace).name].filter(Boolean).join(', ');
  const cols = metric === 'profit' && scope.key ? 2 : 3;
  $('#detail').innerHTML = `<div class="head"><h2 id="detailTitle">${title}${where ? ': ' + esc(where) : ''}</h2><button class="btn" data-close>Закрыть</button></div>
    <p class="value">${tone(metric, value)}</p><p class="note">${rule}</p>
    <div class="scroll"><table>${body}<tr class="sum"><td colspan="${cols}">Итого</td><td class="num">${tone(metric, value)}</td></tr></tbody></table></div>
    ${scope.key && !isReturn(first) && first.returned < first.qty ? `<p class="check"><button class="btn" data-return="${first.key}">Оформить возврат</button></p>` : ''}`;
  $('#detail').showModal();
}

async function send(url, body) {
  let r;
  try {
    r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) });
  } catch { throw new Error('Нет связи с сервером. Операция могла не сохраниться, проверьте список.'); }
  if (r.ok) return;
  const { detail } = await r.json().catch(() => ({}));
  throw new Error(typeof detail === 'string' ? detail : r.status === 422
    ? 'Проверьте поля: дата не позже сегодняшней, количество и цена больше нуля.' : 'Ошибка сервера. Операция не сохранена.');
}

// Форма «Связать» перерисовывается вместе с отчётом, поэтому слушаем контейнер.
$('#main').addEventListener('submit', async e => {
  e.preventDefault();
  const f = e.target;
  try {
    await send('/api/listings', { marketplace: f.dataset.market, external_id: f.dataset.sku, product_id: +f.product_id.value });
    toast('Карточка связана, отложенные операции проведены');
    await load();
  } catch (err) { toast(err.message); }
});

function toast(text) {
  $('#toast').textContent = text;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { $('#toast').textContent = ''; }, 4000);
}

function markPreset(name) {
  $$('[data-preset]').forEach(b => b.setAttribute('aria-pressed', b.dataset.preset === name));
}

document.addEventListener('click', e => {
  if (e.target instanceof HTMLDialogElement && e.target.id === 'detail') {
    if (e.clientX < e.target.getBoundingClientRect().left) e.target.close(); // клик по подложке
    return;
  }
  const b = e.target.closest('button');
  if (!b) return;
  const d = b.dataset;
  if (d.metric) openDetail(d.metric, JSON.parse(d.scope));
  else if (d.tab) { tab = d.tab; render(); $(`[data-tab=${tab}]`).focus(); }
  else if ('close' in d) b.closest('dialog').close();
  else if (d.return) {
    const s = data.operations.find(o => o.key === d.return), form = $('#return form');
    $('#detail').close();
    form.reset(); $('.error', form).textContent = '';
    form.sale_id.value = s.sale_id;
    form.date.min = s.date; form.date.max = form.date.value = isoDay(new Date());
    form.qty.max = s.qty - s.returned; form.qty.value = 1;
    $('#returnSale').textContent = `${s.product}, ${s.marketplace_name}, продажа от ${day(s.date)}. Можно вернуть до ${s.qty - s.returned} шт.`;
    $('#return').showModal();
  } else if (b.id === 'sync') {
    b.disabled = true;
    send('/api/sync').then(() => { toast('Данные площадок загружены'); return load(); })
      .catch(err => toast(err.message)).finally(() => { b.disabled = false; });
  } else if (d.open) {
    const dlg = $('#' + d.open), form = $('form', dlg);
    form.reset(); $('.error', form).textContent = '';
    form.date.max = form.date.value = isoDay(new Date());
    dlg.showModal();
  } else if (d.preset) {
    const now = new Date();
    filters.date_to.value = d.preset === 'all' ? '' : isoDay(now);
    filters.date_from.value = d.preset === 'all' ? '' : isoDay(d.preset === 'month'
      ? new Date(now.getFullYear(), now.getMonth(), 1) : new Date(now.getFullYear(), now.getMonth(), now.getDate() - 6));
    markPreset(d.preset); load();
  } else if (b.id === 'reset') {
    $('#resetBox').innerHTML = 'Все добавленные операции удалятся. <button class="link" id="resetYes">Удалить и вернуть</button> <button class="link" id="resetNo">Отмена</button>';
  } else if (b.id === 'resetYes' || b.id === 'resetNo') {
    const yes = b.id === 'resetYes';
    $('#resetBox').innerHTML = '<button class="link" id="reset">Вернуть данные из задания</button>';
    if (yes) fetch('/api/reset', { method: 'POST' }).then(r => {
      if (!r.ok) throw new Error();
      filters.reset(); markPreset('all'); toast('Данные из задания восстановлены'); return load();
    }).catch(() => toast('Не удалось восстановить данные'));
  }
});

filters.addEventListener('submit', e => e.preventDefault());
filters.addEventListener('change', e => { if (e.target.type === 'date') markPreset(null); load(); });

$$('.modal form').forEach(form => form.addEventListener('submit', async e => {
  e.preventDefault();
  const err = $('.error', form), btn = $('.primary', form);
  err.textContent = ''; btn.disabled = true;
  try {
    await send(form.dataset.url, Object.fromEntries(new FormData(form)));
    form.closest('dialog').close();
    toast({ sale: 'Продажа добавлена', purchase: 'Поступление добавлено', return: 'Возврат оформлен' }[form.closest('dialog').id] + ', показатели пересчитаны');
    await load();
  } catch (error) { err.textContent = error.message; }
  finally { btn.disabled = false; }
}));

markPreset('all');
load();
