const {request, hasBaseUrl} = require('../../utils/api');
const {connect} = require('../../utils/realtime');
const {displayTime, displayDateTime, chinaParts} = require('../../utils/time');

const STRATEGIES = ['priority', 'defer3', 'requeue'];
const STRATEGY_LABELS = ['优先', '顺延 3 桌', '重新排队'];
const TICKET_LABELS = {
  WAITING: '排队中', DEFERRED: '暂缓', CALLED: '已叫号',
  SEATED: '已入座', COMPLETED: '已完成', CANCELLED: '已取消', EXPIRED: '已过期'
};
const TABLE_LABELS = {FREE: '可安排', HELD: '等待入座', OCCUPIED: '正在用餐'};
const FILTERS = ['全部', '已到店', '未到店', '已叫号'];
const RESERVATION_LABELS = {PENDING:'待确认', CONFIRMED:'已确认', REJECTED:'已拒绝', CANCELLED:'已取消'};

function showError(error) {
  wx.showToast({title: (error.message || '操作失败').slice(0, 24), icon: 'none'});
}

function confirm(message) {
  return new Promise(resolve => wx.showModal({
    title: '请确认', content: message, success: result => resolve(Boolean(result.confirm)),
    fail: () => resolve(false)
  }));
}

function queueRows(tickets, filterIndex) {
  return (tickets || []).filter(item => {
    if (filterIndex === 1) return item.status === 'WAITING' && item.checked_in_at;
    if (filterIndex === 2) return ['WAITING', 'DEFERRED'].includes(item.status) && !item.checked_in_at;
    if (filterIndex === 3) return item.status === 'CALLED';
    return true;
  }).map(item => ({
    ...item,
    arrivalLabel: displayDateTime(item.arrival_at),
    createdLabel: displayTime(item.created_at),
    statusLabel: item.status === 'WAITING' && item.checked_in_at
      ? (item.priority ? '已到店 · 优先' : '已到店')
      : TICKET_LABELS[item.status]
  }));
}

function tableRows(tables) {
  return (tables || []).map(item => ({
    ...item,
    shortName: (item.name || '').split(' · ')[0],
    statusLabel: TABLE_LABELS[item.status] || item.status,
    ticketLabel: item.ticket ? item.ticket.number + ' · ' + item.ticket.name : '暂无占用'
  }));
}

function eventRows(events) {
  return (events || []).slice(0, 7).map(item => {
    let payload;
    try { payload = JSON.parse(item.payload); } catch (_) { payload = {}; }
    return {...item, message: payload.message || item.type, timeLabel: displayTime(item.created_at)};
  });
}

function analyticsView(report) {
  const max = Math.max(1, ...(report.hourly || []).map(item => item.issued));
  return {
    ...report,
    waitLabel: report.average_wait_minutes + ' 分钟',
    utilizationLabel: (report.table_utilization * 100).toFixed(1) + '%',
    cancellationLabel: (report.cancellation_rate * 100).toFixed(1) + '%',
    hourly: (report.hourly || []).map(item => ({
      ...item,
      height: Math.max(2, Math.round(item.issued / max * 100)),
      label: item.hour % 3 === 0 ? String(item.hour) : ''
    }))
  };
}

function simulationView(result) {
  const f = result.metrics.fifo;
  const d = result.metrics.dynamic;
  return [
    {label: '入座顾客', fifo: f.served + ' 桌', dynamic: d.served + ' 桌'},
    {label: '平均等待', fifo: f.average_wait_minutes + ' 分钟', dynamic: d.average_wait_minutes + ' 分钟'},
    {label: '餐桌利用率', fifo: (f.table_utilization * 100).toFixed(1) + '%', dynamic: (d.table_utilization * 100).toFixed(1) + '%'},
    {label: '空桌时间', fifo: f.idle_table_minutes + ' 桌分钟', dynamic: d.idle_table_minutes + ' 桌分钟'}
  ];
}

Page({
  data: {
    setupNeeded: !hasBaseUrl(),
    networkError: '',
    authenticated: false,
    pinInput: '',
    busy: false,
    realtimeLabel: '连接中',
    nowLabel: '--:--',
    stats: {waiting: '--', arrived: '--', free_tables: '--', seated: '--'},
    filterIndex: 0, filters: FILTERS,
    queue: [], tables: [], events: [], stores: [], storeNames: [], storeIndex: 0, storeId: 1,
    reservationDate: chinaParts(Date.now()).date, reservationSlots: [], reservations: [],
    analytics: null,
    ruleDraft: null, ruleDirty: false,
    strategyLabels: STRATEGY_LABELS, strategyIndex: 0,
    simSeed: '42', simGuests: '60', simHorizon: '240',
    simulation: null
  },

  onShow() {
    this.storeId = Number(wx.getStorageSync('waitwise_store_id')) || 1;
    this.pin = getApp().globalData.adminPin || '';
    if (this.pin) {
      this.setData({authenticated: true});
      this.startConnection();
      this.refresh();
    }
  },
  onHide() { this.stopConnection(); },
  onUnload() { this.stopConnection(); },
  onPullDownRefresh() {
    this.refresh().then(() => wx.stopPullDownRefresh(), () => wx.stopPullDownRefresh());
  },

  startConnection() {
    this.stopConnection();
    if (!this.pin) return;
    this.channel = connect({
      scope: 'staff', pin: this.pin,
      onChange: () => this.refresh(),
      onMode: label => this.setData({realtimeLabel: label})
    });
  },
  stopConnection() {
    if (this.channel) this.channel.stop();
    this.channel = null;
  },

  refresh() {
    if (!this.pin || !hasBaseUrl()) {
      this.setData({setupNeeded: !hasBaseUrl()});
      return Promise.resolve();
    }
    if (this.refreshing) return this.refreshing;
    this.refreshing = Promise.all([
      request('/stores'),
      request('/dashboard?store_id=' + this.storeId, 'GET', null, this.pin),
      request('/admin/analytics?store_id=' + this.storeId, 'GET', null, this.pin),
      request('/admin/rules', 'GET', null, this.pin),
      request('/admin/reservations?store_id=' + this.storeId, 'GET', null, this.pin),
      request('/reservation-slots?store_id=' + this.storeId + '&date=' + this.data.reservationDate)
    ]).then(([stores, dashboard, analytics, rules, reservations, slots]) => {
      const data = {
        setupNeeded: false,
        networkError: '',
        nowLabel: displayTime(dashboard.now),
        stats: dashboard.stats,
        stores, storeNames: stores.map(item => item.name),
        storeIndex: stores.findIndex(item => item.id === this.storeId), storeId: this.storeId,
        reservations: reservations.map(item => ({...item,
          statusLabel: RESERVATION_LABELS[item.status], canConfirm: item.status === 'PENDING'
        })),
        reservationSlots: slots.map(item => ({...item, draftCapacity:
          this.data.reservationSlots.find(old => old.slot_time === item.slot_time)?.draftCapacity ?? String(item.capacity)})),
        queue: queueRows(dashboard.tickets, this.data.filterIndex),
        tables: tableRows(dashboard.tables),
        events: eventRows(dashboard.events),
        analytics: analyticsView(analytics)
      };
      this.allTickets = dashboard.tickets;
      if (!this.data.ruleDirty) {
        data.ruleDraft = {
          grace_minutes: rules.grace_minutes,
          confirmation_minutes: rules.confirmation_minutes,
          recovery_strategy: rules.recovery_strategy,
          reminders_enabled: Boolean(rules.reminders_enabled)
        };
        data.strategyIndex = STRATEGIES.indexOf(rules.recovery_strategy);
      }
      this.setData(data);
    }).catch(error => {
      if (error.message.indexOf('PIN') >= 0) {
        this.onLogout();
        showError(error);
      } else {
        this.setData({networkError: error.message || '服务器连接失败'});
      }
    }).then(() => { this.refreshing = null; });
    return this.refreshing;
  },

  onStoreChange(event) {
    const index = Number(event.detail.value);
    this.storeId = this.data.stores[index].id;
    wx.setStorageSync('waitwise_store_id', this.storeId);
    this.setData({storeIndex: index, storeId: this.storeId, reservationSlots: []});
    if (this.refreshing) this.refreshing.then(() => this.refresh());
    else this.refresh();
  },
  onPinInput(event) { this.setData({pinInput: event.detail.value}); },
  onReservationDateChange(event) {
    this.setData({reservationDate: event.detail.value, reservationSlots: []});
    if (this.refreshing) this.refreshing.then(() => this.refresh()); else this.refresh();
  },
  onSlotCapacityInput(event) {
    const slot_time = event.currentTarget.dataset.time;
    this.setData({reservationSlots: this.data.reservationSlots.map(item =>
      item.slot_time === slot_time ? {...item, draftCapacity: event.detail.value} : item)});
  },
  onSaveSlot(event) {
    const slot_time = event.currentTarget.dataset.time;
    const slot = this.data.reservationSlots.find(item => item.slot_time === slot_time);
    const capacity = Number(slot.draftCapacity);
    if (!Number.isInteger(capacity) || capacity < 0) return showError(new Error('请输入有效名额'));
    this.run(() => request('/admin/reservation-slots', 'PUT', {
      store_id: this.storeId, slot_date: this.data.reservationDate, slot_time, capacity
    }, this.pin), '名额已更新');
  },
  async onReservationAction(event) {
    const id = Number(event.currentTarget.dataset.id);
    const action = event.currentTarget.dataset.action;
    if (action === 'reject' && !(await confirm('确定拒绝这次预约吗？'))) return;
    this.run(() => request('/admin/reservations/' + id + '/' + action, 'POST', null, this.pin),
      action === 'confirm' ? '预约已确认' : '预约已拒绝');
  },
  async onLogin() {
    if (this.data.busy) return;
    this.setData({busy: true});
    try {
      const pin = this.data.pinInput.trim();
      await request('/admin/verify', 'POST', null, pin);
      this.pin = pin;
      getApp().globalData.adminPin = pin;
      this.setData({authenticated: true, pinInput: ''});
      this.startConnection();
      await this.refresh();
    } catch (error) { showError(error); }
    this.setData({busy: false});
  },
  onLogout() {
    this.stopConnection();
    this.pin = '';
    getApp().globalData.adminPin = '';
    this.setData({authenticated: false, queue: [], tables: [], events: [], analytics: null, ruleDraft: null});
  },
  onFilterTap(event) {
    const filterIndex = Number(event.currentTarget.dataset.index);
    this.setData({filterIndex, queue: queueRows(this.allTickets, filterIndex)});
  },

  async run(action, message) {
    if (this.data.busy) return;
    this.setData({busy: true});
    try {
      await action();
      if (this.refreshing) await this.refreshing;
      await this.refresh();
      if (message) wx.showToast({title: message, icon: 'success'});
    } catch (error) { showError(error); }
    this.setData({busy: false});
  },
  onTableAction(event) {
    const action = event.currentTarget.dataset.action;
    const id = Number(event.currentTarget.dataset.id);
    if (action === 'call') {
      this.run(async () => {
        const result = await request('/admin/call-next', 'POST', {table_id: id}, this.pin);
        wx.showToast({title: result.ticket ? '已叫号 ' + result.ticket.number : '暂无合适顾客', icon: 'none'});
      });
    } else if (action === 'seat') {
      this.run(() => request('/admin/seat/' + id, 'POST', null, this.pin), '已确认入座');
    } else if (action === 'skip') {
      this.run(() => request('/admin/skip/' + id, 'POST', null, this.pin), '已暂缓候位');
    } else if (action === 'finish') {
      this.run(() => request('/admin/finish', 'POST', {table_id: id}, this.pin), '餐桌已释放');
    }
  },
  onAdvance(event) {
    const minutes = Number(event.currentTarget.dataset.minutes);
    this.run(() => request('/admin/time-travel', 'POST', {minutes}, this.pin), '已快进 ' + minutes + ' 分钟');
  },
  async onReset() {
    if (!(await confirm('重置会删除候位与预约记录并重新生成样例顾客，确定吗？'))) return;
    this.run(async () => {
      await request('/admin/reset-demo', 'POST', null, this.pin);
      wx.removeStorageSync('waitwise_ticket_id');
      wx.removeStorageSync('waitwise_ticket_ids');
      wx.removeStorageSync('waitwise_reservation_ids');
    }, '演示数据已重置');
  },

  onRuleNumber(event) {
    const key = event.currentTarget.dataset.key;
    const draft = {...this.data.ruleDraft, [key]: Number(event.detail.value)};
    this.setData({ruleDraft: draft, ruleDirty: true});
  },
  onStrategyChange(event) {
    const strategyIndex = Number(event.detail.value);
    this.setData({
      strategyIndex, ruleDirty: true,
      ruleDraft: {...this.data.ruleDraft, recovery_strategy: STRATEGIES[strategyIndex]}
    });
  },
  onReminderChange(event) {
    this.setData({
      ruleDirty: true,
      ruleDraft: {...this.data.ruleDraft, reminders_enabled: Boolean(event.detail.value)}
    });
  },
  onSaveRules() {
    this.run(async () => {
      const saved = await request('/admin/rules', 'PUT', this.data.ruleDraft, this.pin);
      this.setData({
        ruleDirty: false,
        ruleDraft: {...saved, reminders_enabled: Boolean(saved.reminders_enabled)},
        strategyIndex: STRATEGIES.indexOf(saved.recovery_strategy)
      });
    }, '规则已保存');
  },
  onSimulationInput(event) {
    const key = event.currentTarget.dataset.key;
    this.setData({[key]: event.detail.value});
  },
  onRunSimulation() {
    this.run(async () => {
      const result = await request('/admin/simulations', 'POST', {
        seed: Number(this.data.simSeed),
        guests: Number(this.data.simGuests),
        horizon_minutes: Number(this.data.simHorizon)
      }, this.pin);
      this.simulationRaw = result;
      this.setData({simulation: simulationView(result)});
    }, '模拟实验完成');
  },
  onCopySimulation() {
    if (!this.simulationRaw) return;
    wx.setClipboardData({data: JSON.stringify(this.simulationRaw, null, 2)});
  }
});

module.exports = {queueRows, tableRows, analyticsView, simulationView};
