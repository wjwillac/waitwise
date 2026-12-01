const {request, requestId, hasBaseUrl} = require('../../utils/api');
const {connect} = require('../../utils/realtime');
const {initialArrival, fromPicker, displayTime, displayDateTime, graceCutoff, chinaParts} = require('../../utils/time');

const initial = initialArrival();
const ACTIVE = ['WAITING', 'DEFERRED', 'CALLED', 'SEATED'];
const LABELS = {
  WAITING: '排队中', DEFERRED: '暂缓候位', CALLED: '正在叫号',
  SEATED: '已入座', COMPLETED: '已完成', CANCELLED: '已取消', EXPIRED: '已过期'
};
const RESERVATION_LABELS = {
  PENDING: '待商家确认', CONFIRMED: '门店已确认',
  REJECTED: '门店未接受', CANCELLED: '已取消'
};

function ticketView(raw, dashboard) {
  if (!raw) return null;
  const waiting = raw.status === 'WAITING' || raw.status === 'DEFERRED';
  return {
    ...raw,
    statusLabel: raw.status === 'WAITING' && raw.checked_in_at
      ? (raw.priority ? '已到店 · 优先' : '已到店') : (LABELS[raw.status] || raw.status),
    arrivalLabel: displayDateTime(raw.arrival_at),
    checkedInLabel: raw.checked_in_at ? '已到店 · ' + displayTime(raw.checked_in_at) : '尚未到店',
    cutoffLabel: graceCutoff(raw.arrival_at, dashboard.grace_minutes || 30),
    aheadLabel: waiting ? '前方约 ' + raw.ahead + ' 桌' : LABELS[raw.status],
    canArrive: waiting && !raw.checked_in_at,
    canCancel: waiting || raw.status === 'CALLED',
    canEdit: waiting && !raw.checked_in_at,
    canForget: !ACTIVE.includes(raw.status),
    phonePrompt: waiting && !raw.checked_in_at && raw.phone_requested_at && !raw.phone_response,
    notices: (raw.notifications || []).map(item => ({
      ...item, timeLabel: displayTime(item.created_at)
    }))
  };
}

function showError(error) {
  wx.showToast({title: (error.message || '操作失败').slice(0, 24), icon: 'none'});
}

function confirm(message) {
  return new Promise(resolve => wx.showModal({
    title: '请确认', content: message, success: res => resolve(Boolean(res.confirm)),
    fail: () => resolve(false)
  }));
}

Page({
  data: {
    setupNeeded: !hasBaseUrl(),
    networkError: '',
    busy: false,
    realtimeLabel: '连接中',
    nowLabel: '--:--',
    stats: {waiting: '--', free_tables: '--', called: '--'},
    graceMinutes: 30,
    confirmMinutes: 10,
    name: '', party: 2, phone: '',
    arrivalDate: initial.date, arrivalTime: initial.time,
    editArrival: false, newDate: initial.date, newTime: initial.time,
    ticket: null, ticketActive: false, stores: [], storeNames: [], storeIndex: 0, storeId: 1, myTickets: [],
    reservationName: '', reservationParty: 2, reservationPartyIndex: 1,
    reservationPartyOptions: ['1 人', '2 人', '3 人', '4 人', '5 人', '6 人'],
    reservationPhone: '', reservationDate: initial.date, reservationSlots: [],
    selectedSlot: '', reservations: []
  },

  onLoad() {
    this.ticketId = Number(wx.getStorageSync('waitwise_ticket_id')) || null;
    this.storeId = Number(wx.getStorageSync('waitwise_store_id')) || 1;
  },
  onShow() {
    this.refresh();
    this.channel = connect({
      scope: 'public',
      onChange: () => this.refresh(),
      onMode: label => this.setData({realtimeLabel: label})
    });
  },
  onHide() { if (this.channel) this.channel.stop(); this.channel = null; },
  onUnload() { if (this.channel) this.channel.stop(); },
  onPullDownRefresh() {
    this.refresh().then(() => wx.stopPullDownRefresh(), () => wx.stopPullDownRefresh());
  },

  refresh() {
    if (!hasBaseUrl()) {
      this.setData({setupNeeded: true, realtimeLabel: '待配置服务器'});
      return Promise.resolve();
    }
    if (this.refreshing) return this.refreshing;
    const old = wx.getStorageSync('waitwise_ticket_ids');
    const ids = [...new Set([...(Array.isArray(old) ? old : []), this.ticketId].map(Number).filter(id => id > 0))];
    this.refreshing = Promise.all([
      request('/stores'),
      ...ids.map(id => request('/tickets/' + id).catch(() => null))
    ]).then(async ([stores, ...records]) => {
      const store = stores.find(item => item.id === this.storeId) || stores[0];
      if (!store) throw new Error('暂无可预约门店');
      this.storeId = store.id;
      const dashboard = await request('/dashboard?store_id=' + this.storeId);
      const oldReservations = wx.getStorageSync('waitwise_reservation_ids');
      const reservationIds = Array.isArray(oldReservations) ? oldReservations : [];
      const [reservationSlots, savedReservations] = await Promise.all([
        request('/reservation-slots?store_id=' + this.storeId + '&date=' + this.data.reservationDate + '&party_size=' + this.data.reservationParty),
        Promise.all(reservationIds.map(id => request('/reservations/' + id).catch(() => null)))
      ]);
      const selectedSlot = reservationSlots.some(slot => slot.slot_time === this.data.selectedSlot && slot.available)
        ? this.data.selectedSlot : '';
      const tickets = records.filter(Boolean);
      const raw = tickets.find(item => item.id === this.ticketId) || null;
      this.setData({
        setupNeeded: false,
        networkError: '',
        nowLabel: displayTime(dashboard.now),
        stats: dashboard.stats,
        graceMinutes: dashboard.grace_minutes,
        confirmMinutes: dashboard.phone_minutes,
        stores, storeNames: stores.map(item => item.name),
        storeIndex: stores.findIndex(item => item.id === this.storeId), storeId: this.storeId,
        reservationSlots: reservationSlots.map(item => ({...item, selected: item.slot_time === selectedSlot})),
        selectedSlot,
        reservations: savedReservations.filter(Boolean).map(item => ({...item,
          statusLabel: RESERVATION_LABELS[item.status],
          canCancel: ['PENDING', 'CONFIRMED'].includes(item.status)
        })),
        myTickets: tickets.map(item => ({...item,
          arrivalLabel: displayDateTime(item.arrival_at),
          statusLabel: item.checked_in_at ? '已到店' : '未到店',
          aheadLabel: ['WAITING','DEFERRED'].includes(item.status) ? '前方 ' + item.ahead + ' 桌' : LABELS[item.status]
        })),
        ticket: ticketView(raw, dashboard),
        ticketActive: Boolean(raw && ACTIVE.includes(raw.status))
      });
    }).catch(error => this.setData({networkError: error.message || '服务器连接失败'}))
      .then(() => { this.refreshing = null; });
    return this.refreshing;
  },

  onStoreChange(event) {
    const index = Number(event.detail.value);
    this.storeId = this.data.stores[index].id;
    wx.setStorageSync('waitwise_store_id', this.storeId);
    this.setData({storeIndex: index, storeId: this.storeId, selectedSlot: ''});
    if (this.refreshing) this.refreshing.then(() => this.refresh());
    else this.refresh();
  },
  onSelectTicket(event) {
    this.ticketId = Number(event.currentTarget.dataset.id);
    wx.setStorageSync('waitwise_ticket_id', this.ticketId);
    if (this.refreshing) this.refreshing.then(() => this.refresh());
    else this.refresh();
  },
  onNameInput(event) { this.setData({name: event.detail.value}); },
  onPhoneInput(event) { this.setData({phone: event.detail.value}); },
  onReservationNameInput(event) { this.setData({reservationName: event.detail.value}); },
  onReservationPhoneInput(event) { this.setData({reservationPhone: event.detail.value}); },
  onReservationPartyChange(event) {
    const index = Number(event.detail.value);
    this.setData({reservationPartyIndex: index, reservationParty: index + 1, selectedSlot: ''});
    if (this.refreshing) this.refreshing.then(() => this.refresh()); else this.refresh();
  },
  onReservationDateChange(event) {
    this.setData({reservationDate: event.detail.value, selectedSlot: ''});
    if (this.refreshing) this.refreshing.then(() => this.refresh()); else this.refresh();
  },
  onSelectSlot(event) {
    const selectedSlot = event.currentTarget.dataset.time;
    this.setData({selectedSlot, reservationSlots: this.data.reservationSlots.map(item => ({
      ...item, selected: item.slot_time === selectedSlot
    }))});
  },
  onPartyTap(event) {
    const next = Math.max(1, Math.min(6, this.data.party + Number(event.currentTarget.dataset.delta)));
    this.setData({party: next});
  },
  onDateChange(event) { this.setData({arrivalDate: event.detail.value}); },
  onTimeChange(event) { this.setData({arrivalTime: event.detail.value}); },
  onNewDateChange(event) { this.setData({newDate: event.detail.value}); },
  onNewTimeChange(event) { this.setData({newTime: event.detail.value}); },
  onEditArrival() {
    const part = chinaParts(this.data.ticket.arrival_at);
    this.setData({editArrival: !this.data.editArrival, newDate: part.date, newTime: part.time});
  },

  async run(action, successText) {
    if (this.data.busy) return;
    this.setData({busy: true});
    try {
      await action();
      if (this.refreshing) await this.refreshing;
      await this.refresh();
      if (successText) wx.showToast({title: successText, icon: 'success'});
    } catch (error) { showError(error); }
    this.setData({busy: false});
  },

  onTake() {
    if (!this.data.name.trim()) return showError(new Error('请填写称呼'));
    this.run(async () => {
      const raw = await request('/tickets', 'POST', {
        name: this.data.name.trim(),
        party_size: this.data.party,
        store_id: this.storeId,
        phone: this.data.phone,
        arrival_at: fromPicker(this.data.arrivalDate, this.data.arrivalTime),
        request_id: requestId()
      });
      this.ticketId = raw.id;
      wx.setStorageSync('waitwise_ticket_id', raw.id);
      const old = wx.getStorageSync('waitwise_ticket_ids');
      wx.setStorageSync('waitwise_ticket_ids', [raw.id, ...(Array.isArray(old) ? old.filter(id => id !== raw.id) : [])]);
    }, '取号成功');
  },
  onReserve() {
    if (!this.data.reservationName.trim()) return showError(new Error('请填写预约称呼'));
    if (!this.data.selectedSlot) return showError(new Error('请选择预约时段'));
    this.run(async () => {
      const booking = await request('/reservations', 'POST', {
        name: this.data.reservationName.trim(), party_size: this.data.reservationParty,
        phone: this.data.reservationPhone, store_id: this.storeId,
        slot_date: this.data.reservationDate, slot_time: this.data.selectedSlot,
        request_id: requestId()
      });
      const old = wx.getStorageSync('waitwise_reservation_ids');
      wx.setStorageSync('waitwise_reservation_ids', [booking.id, ...(Array.isArray(old) ? old : [])]);
      this.setData({selectedSlot: ''});
    }, '预约申请已提交');
  },
  async onCancelReservation(event) {
    if (await confirm('确定取消这次预约吗？')) {
      this.run(() => request('/reservations/' + event.currentTarget.dataset.id + '/cancel', 'POST'), '预约已取消');
    }
  },
  onArrive() {
    this.run(() => request('/tickets/' + this.ticketId + '/arrive', 'POST'), '到店登记成功');
  },
  async onCancel() {
    if (await confirm('确定取消这次候位吗？')) {
      this.run(() => request('/tickets/' + this.ticketId + '/cancel', 'POST'), '已取消候位');
    }
  },
  onPhoneReply(event) {
    const response = event.currentTarget.dataset.response;
    this.run(() => request('/tickets/' + this.ticketId + '/phone-reply', 'POST', {response}), '已记录模拟回复');
  },
  onSaveArrival() {
    this.run(async () => {
      await request('/tickets/' + this.ticketId + '/arrival', 'POST', {
        arrival_at: fromPicker(this.data.newDate, this.data.newTime)
      });
      this.setData({editArrival: false});
    }, '到店时间已更新');
  },
  onForget() {
    this.ticketId = null;
    wx.removeStorageSync('waitwise_ticket_id');
    this.setData({ticket: null, ticketActive: false});
  }
});

module.exports = {ticketView};
