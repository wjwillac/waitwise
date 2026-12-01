const config = require('../config');

function baseUrl() {
  return String(config.apiBaseUrl || '').trim().replace(/\/+$/, '');
}

function hasBaseUrl() {
  return /^https:\/\//.test(baseUrl());
}

function request(path, method = 'GET', data, pin) {
  const base = baseUrl();
  if (!hasBaseUrl()) {
    return Promise.reject(new Error('请先在 config.js 配置 HTTPS 服务地址'));
  }
  return new Promise((resolve, reject) => {
    wx.request({
      url: base + '/api' + path,
      method,
      data,
      header: {
        'Content-Type': 'application/json',
        ...(pin ? {'X-Admin-Pin': pin} : {})
      },
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data);
          return;
        }
        const detail = res.data && res.data.detail;
        const message = typeof detail === 'string' ? detail
          : Array.isArray(detail) ? detail.map(item => item.msg).join('；')
          : '请求失败（' + res.statusCode + '）';
        reject(new Error(message));
      },
      fail(err) {
        reject(new Error(err.errMsg || '网络连接失败'));
      }
    });
  });
}

function requestId() {
  return 'wx-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
}

module.exports = {baseUrl, hasBaseUrl, request, requestId};
