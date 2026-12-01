const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const {randomUUID} = require('node:crypto');

test('web guest and merchant reservation views use the same reservation record', async () => {
  const listeners = {};
  const values = new Map();
  const storage = {
    getItem: key => values.get(key) || null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: key => values.delete(key)
  };
  const app = {innerHTML: ''};
  const toast = {textContent: '', classList: {add() {}, remove() {}}};
  const record = {id: 8, store_id: 1, store_name: '拾味餐厅', name: '林小姐',
    party_size: 2, slot_date: '2027-01-15', slot_time: '17:30', status: 'PENDING'};
  const calls = [];
  const fetch = async (url, options = {}) => {
    calls.push({url, method: options.method || 'GET', body: options.body});
    let data;
    if (url === '/api/stores') data = [{id: 1, name: '拾味餐厅'}];
    else if (url.startsWith('/api/dashboard')) data = {now: '2026-12-01T08:00:00+00:00',
      stats: {waiting: 0, arrived: 0, free_tables: 1, seated: 0, called: 0},
      tickets: [], tables: [], events: [], grace_minutes: 30, phone_minutes: 10};
    else if (url.startsWith('/api/reservation-slots')) data = [{slot_time: '17:30',
      capacity: 3, booked: 0, remaining: 3, available: true}];
    else if (url === '/api/reservations' && options.method === 'POST') {
      Object.assign(record, JSON.parse(options.body));
      data = {...record};
    } else if (url === '/api/reservations/8') data = {...record};
    else if (url.startsWith('/api/admin/reservations?')) data = [{...record}];
    else if (url === '/api/admin/reservations/8/confirm') {
      record.status = 'CONFIRMED'; data = {...record};
    } else if (url.startsWith('/api/admin/analytics?')) data = {issued: 0, seated: 0,
      cancelled: 0, cancellation_rate: 0, average_wait_minutes: 0,
      table_utilization: 0, hourly: []};
    else if (url === '/api/admin/rules') data = {grace_minutes: 30,
      confirmation_minutes: 10, recovery_strategy: 'priority', reminders_enabled: true};
    else throw new Error('unexpected fetch: ' + url);
    return {ok: true, json: async () => data};
  };
  const context = vm.createContext({
    document: {querySelector: selector => selector === '#app' ? app : toast,
      addEventListener: (name, fn) => {listeners[name] = fn;},
      getElementById: () => null, activeElement: null},
    window: {addEventListener() {}, scrollTo() {}},
    localStorage: storage, sessionStorage: storage,
    location: {pathname: '/', protocol: 'http:', host: 'localhost'},
    history: {pushState() {}}, fetch, crypto: {randomUUID},
    WebSocket: class {constructor() {this.readyState = 0;} send() {} close() {}},
    setTimeout: () => 1, clearTimeout() {}, setInterval() {},
    URL, Blob, Date, console, confirm: () => true
  });
  const source = fs.readFileSync(path.join(__dirname, '../frontend/app.js'), 'utf8');
  vm.runInContext(source, context);
  await vm.runInContext('refresh()', context);
  assert.match(app.innerHTML, /提前预订餐桌/);
  assert.match(app.innerHTML, /17:30/);

  const click = async dataset => {
    const button = {dataset, disabled: false};
    await listeners.click({target: {closest: selector =>
      selector === '[data-action],[data-filter]' ? button : null}});
  };
  await click({action: 'choose-slot', time: '17:30'});
  vm.runInContext("state.reservationDraft.name='林小姐';state.reservationDraft.date='2027-01-15'", context);
  await click({action: 'reserve'});
  assert.equal(JSON.parse(values.get('waitwise_reservation_ids'))[0], 8);
  assert.match(app.innerHTML, /待商家确认/);
  assert.ok(calls.some(call => call.url === '/api/reservations' && call.method === 'POST'));

  vm.runInContext("state.route='staff';state.pin='123456'", context);
  await vm.runInContext('refresh()', context);
  assert.match(app.innerHTML, /提前预约管理/);
  await click({action: 'confirm-reservation', id: '8'});
  assert.equal(record.status, 'CONFIRMED');
});
