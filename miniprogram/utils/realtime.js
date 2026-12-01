const {baseUrl, hasBaseUrl} = require('./api');

// Event cursor is kept per page session. While disconnected, HTTP polling continues.
function connect({scope, pin, onChange, onMode}) {
  if (!hasBaseUrl()) {
    onMode('待配置服务器');
    return {stop() {}};
  }
  let task = null;
  let closed = false;
  let connected = false;
  let cursor = 0;
  let lastMessage = Date.now();
  let retryDelay = 1000;
  let retryTimer = null;

  function notifyMode() {
    onMode(connected ? '实时连接' : '轮询回退');
  }

  function open() {
    if (closed || !hasBaseUrl()) return;
    const url = baseUrl().replace(/^https:/, 'wss:') + '/ws/updates';
    let socket;
    try {
      socket = wx.connectSocket({url});
      task = socket;
    } catch (_) {
      scheduleRetry();
      return;
    }
    socket.onOpen(() => {
      if (closed || task !== socket) return;
      socket.send({data: JSON.stringify({scope, pin: scope === 'staff' ? pin : undefined, last_id: cursor})});
    });
    socket.onMessage(message => {
      if (closed || task !== socket) return;
      let data;
      try { data = JSON.parse(message.data); } catch (_) { return; }
      lastMessage = Date.now();
      cursor = data.last_id || cursor;
      if (data.type === 'ready') {
        connected = true;
        retryDelay = 1000;
        notifyMode();
        onChange();
      } else if (data.type === 'changed') {
        onChange();
      }
    });
    socket.onError(() => {
      if (closed || task !== socket) return;
      connected = false;
      notifyMode();
      scheduleRetry();
      socket.close();
    });
    socket.onClose(() => {
      if (closed || task !== socket) return;
      connected = false;
      notifyMode();
      scheduleRetry();
    });
  }

  function scheduleRetry() {
    if (closed || retryTimer) return;
    retryTimer = setTimeout(() => {
      retryTimer = null;
      open();
    }, retryDelay);
    retryDelay = Math.min(retryDelay * 2, 30000);
  }

  const pollTimer = setInterval(() => {
    if (connected && Date.now() - lastMessage > 30000) {
      connected = false;
      notifyMode();
      if (task) task.close();
    }
    if (!connected) onChange();
  }, 5000);

  onMode('连接中');
  open();
  return {
    stop() {
      closed = true;
      clearInterval(pollTimer);
      if (retryTimer) clearTimeout(retryTimer);
      if (task) task.close();
    }
  };
}

module.exports = {connect};
