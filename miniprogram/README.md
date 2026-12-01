# WaitWise 微信小程序开发版

本目录是原生微信小程序项目，可直接导入微信开发者工具。界面沿用 WaitWise 的绿色与橙色风格，后端继续使用仓库里的 FastAPI 和 SQLite。无需安装前端依赖。

## 目前能做什么

- **顾客端**：取号、查看排队和站内通知、到店登记、修改预计到店时间、取消取号、模拟电话确认。
- **商家端**：演示 PIN 登录、查看队列和桌位、叫号、入座、结束用餐、数据库经营统计、可复现 FIFO 对比实验、保存自定义规则、演示时钟。
- **实时更新**：WebSocket 收到业务事件后刷新页面；断线时每 5 秒轮询，并自动重连。

演示数据仍来自后端首次启动时生成的 6 条候位记录。真实电话和短信没有接入。

## 导入开发者工具

1. 将 GitHub 仓库下载或克隆到自己的电脑。在微信开发者工具中选择“导入项目”，项目目录选仓库下的 `miniprogram/`。
2. 项目配置中暂用 `touristappid`，用于开发者工具内查看界面。拿到自己的小程序 AppID 后，在开发者工具中替换；不要使用别人的 AppID。
3. 打开 `miniprogram/config.js`，把 `apiBaseUrl` 改成你部署的 WaitWise 后端 HTTPS 地址，例如 `https://waitwise.example.com`，不要带 `/api` 或末尾斜杠。
4. 用正式 AppID 联调或发布前，在微信公众平台的小程序后台将这个域名配置为 **request 合法域名**和 **socket 合法域名**。HTTP 与 WebSocket 分别使用 HTTPS 和 WSS。
5. 启动后端，编译小程序。在“顾客候位”取号；“商家工作台”使用演示 PIN `123456`。

当前 Codespaces 的 **Private** 转发端口无法被微信小程序直接访问。`config.js` 留空时，小程序会显示配置提示，不会假装已连接。要在微信真机上联调，需要一个微信可访问的 HTTPS/WSS 后端域名；仅有 AppID 也不够。

## 文件说明

- `config.js`：后端地址。
- `pages/customer/`：顾客页面。
- `pages/staff/`：商家工作台。
- `utils/api.js`：HTTP 请求与错误处理。
- `utils/realtime.js`：WebSocket 与轮询回退。
- `utils/time.js`：默认北京时间的日期、时间转换。

## 验证与发布前事项

在仓库根目录运行：

```bash
python -m pytest -q
node --test tests/test_miniprogram.js
```

这可检查后端 API 和小程序 JavaScript 逻辑。微信开发者工具编译、真机网络及发布审核仍需在取得 AppID 和公开后端地址后执行。

现有演示 PIN 与按票据 ID 查询顾客资料的方式只适合课程演示。若要对外发布，先实现商家账号鉴权、顾客身份绑定与数据隔离，再配置正式域名和提交审核。
