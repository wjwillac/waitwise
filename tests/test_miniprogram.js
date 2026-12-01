const test = require('node:test');
const assert = require('node:assert/strict');

global.Page = definition => definition;
const config = require('../miniprogram/config');
const api = require('../miniprogram/utils/api');
const time = require('../miniprogram/utils/time');
const realtime = require('../miniprogram/utils/realtime');
const customer = require('../miniprogram/pages/customer/index');
const staff = require('../miniprogram/pages/staff/index');

test('picker converts China local time to the backend UTC timestamp', () => {
  assert.equal(time.fromPicker('2026-12-01', '18:30'), '2026-12-01T10:30:00.000Z');
  assert.equal(time.displayTime('2026-12-01T10:30:00+00:00'), '18:30');
  assert.equal(time.graceCutoff('2026-12-01T10:30:00+00:00', 30), '19:00');
});

test('API requires HTTPS and sends the merchant PIN in a header', async () => {
  assert.equal(api.hasBaseUrl(), false);
  await assert.rejects(api.request('/dashboard'), /HTTPS/);
  config.apiBaseUrl = 'https://waitwise.example/';
  let call;
  global.wx = {
    request(options) {
      call = options;
      options.success({statusCode: 200, data: {ok: true}});
    }
  };
  assert.deepEqual(await api.request('/admin/rules', 'GET', null, '123456'), {ok: true});
  assert.equal(call.url, 'https://waitwise.example/api/admin/rules');
  assert.equal(call.header['X-Admin-Pin'], '123456');
});

test('customer ticket view respects merchant grace, reminder and recovery state', () => {
  const raw = {
    id: 1, status: 'WAITING', number: 'A001', party_size: 2, name: '测试',
    arrival_at: '2026-12-01T10:30:00+00:00', checked_in_at: null,
    phone_requested_at: '2026-12-01T10:30:00+00:00', phone_response: null,
    ahead: 2, priority: 0, calls_remaining: 3, notifications: []
  };
  const view = customer.ticketView(raw, {grace_minutes: 45});
  assert.equal(view.cutoffLabel, '19:15');
  assert.equal(view.aheadLabel, '前方约 2 桌');
  assert.equal(view.phonePrompt, true);
  assert.equal(view.canArrive, true);
  assert.equal(view.calls_remaining, 3);
});

test('staff mappings expose database metrics and identical simulation outputs', () => {
  const report = staff.analyticsView({
    issued: 6, average_wait_minutes: 12.5, table_utilization: 0.5,
    cancellation_rate: 0.25, hourly: [{hour: 18, issued: 3}, {hour: 19, issued: 0}]
  });
  assert.equal(report.utilizationLabel, '50.0%');
  assert.equal(report.hourly[0].height, 100);
  assert.equal(staff.queueRows([{status: 'WAITING', checked_in_at: 'x'}], 1).length, 1);
  const rows = staff.simulationView({metrics: {
    fifo: {served: 2, average_wait_minutes: 10, table_utilization: 0.5, idle_table_minutes: 50},
    dynamic: {served: 3, average_wait_minutes: 8, table_utilization: 0.6, idle_table_minutes: 40}
  }});
  assert.equal(rows[0].dynamic, '3 桌');
});

test('WebSocket sends staff authentication and switches to polling on disconnect', () => {
  config.apiBaseUrl = 'https://waitwise.example';
  const sockets = [];
  let sent;
  let poll;
  let retry;
  const actual = {
    setInterval: global.setInterval, clearInterval: global.clearInterval,
    setTimeout: global.setTimeout, clearTimeout: global.clearTimeout
  };
  global.setInterval = fn => { poll = fn; return 1; };
  global.clearInterval = () => {};
  global.setTimeout = fn => { retry = fn; return 2; };
  global.clearTimeout = () => { retry = null; };
  global.wx = {
    connectSocket({url}) {
      assert.equal(url, 'wss://waitwise.example/ws/updates');
      const handlers = {};
      sockets.push(handlers);
      return {
        onOpen(fn) { handlers.open = fn; },
        onMessage(fn) { handlers.message = fn; },
        onError(fn) { handlers.error = fn; },
        onClose(fn) { handlers.close = fn; },
        send({data}) { sent = JSON.parse(data); },
        close() {}
      };
    }
  };
  const modes = [];
  let changes = 0;
  const channel = realtime.connect({
    scope: 'staff', pin: '123456',
    onChange: () => { changes += 1; },
    onMode: mode => modes.push(mode)
  });
  sockets[0].open();
  assert.equal(sent.pin, '123456');
  assert.equal(sent.last_id, 0);
  sockets[0].message({data: JSON.stringify({type: 'ready', last_id: 7})});
  sockets[0].message({data: JSON.stringify({type: 'changed', last_id: 8})});
  assert.equal(changes, 2);
  assert.ok(modes.includes('实时连接'));
  sockets[0].close();
  assert.equal(modes[modes.length - 1], '轮询回退');
  poll();
  assert.equal(changes, 3);
  retry();
  sockets[1].open();
  assert.equal(sent.last_id, 8);
  channel.stop();
  Object.assign(global, actual);
});
