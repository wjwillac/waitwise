// 演示门店与后端默认时区一致：Asia/Shanghai (UTC+8)。
const CHINA_OFFSET = 8 * 60 * 60 * 1000;

function chinaParts(value) {
  const date = new Date(new Date(value).getTime() + CHINA_OFFSET);
  const iso = date.toISOString();
  return {date: iso.slice(0, 10), time: iso.slice(11, 16)};
}

function initialArrival() {
  return chinaParts(Date.now() + 70 * 60 * 1000);
}

function fromPicker(date, time) {
  const parsed = new Date(date + 'T' + time + ':00+08:00');
  if (Number.isNaN(parsed.getTime())) {
    throw new Error('请选择有效的到店日期和时间');
  }
  return parsed.toISOString();
}

function displayTime(value) {
  return value ? chinaParts(value).time : '--:--';
}

function displayDateTime(value) {
  if (!value) return '--';
  const part = chinaParts(value);
  return part.date.slice(5) + ' ' + part.time;
}

function graceCutoff(arrival, minutes) {
  return displayTime(new Date(new Date(arrival).getTime() + minutes * 60000));
}

module.exports = {chinaParts, initialArrival, fromPicker, displayTime, displayDateTime, graceCutoff};
