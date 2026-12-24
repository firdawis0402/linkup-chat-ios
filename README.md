# LinkUp · 聊天与联机 MVP

LinkUp 是一个可自行部署的社交聊天 MVP，包含：

- 手机号 + 验证码注册/登录（默认开发验证码，可切换 Twilio / Webhook 短信）
- 搜索用户、好友申请、接受/拒绝好友
- 实时私聊、在线状态、输入状态
- 朋友圈文字/图片发布、点赞、评论
- 好友 1 对 1 WebRTC 视频通话（前台运行）
- 好友联机井字棋
- iPhone SwiftUI + WKWebView 外壳与无签名 IPA

## 快速启动后端

后端仅使用 Python 3.11+ 标准库，无需安装第三方包：

```bash
cd server
python app.py
```

默认监听 `http://0.0.0.0:8787`，浏览器打开 `http://127.0.0.1:8787` 即可使用。数据库与上传图片保存在 `data/`。

Windows 也可以直接双击 `start_server.cmd`。

## 开发验证码

默认 `SMS_PROVIDER=dev`：发送验证码时，服务器控制台会打印验证码，网页也会显示开发验证码。适合本地测试，不可用于正式运营。

## 接入真实短信

### Twilio

```bash
SMS_PROVIDER=twilio
TWILIO_ACCOUNT_SID=...
TWILIO_AUTH_TOKEN=...
TWILIO_FROM_NUMBER=+1...
```

### 自有短信网关 Webhook

服务器会向 `SMS_WEBHOOK_URL` POST：

```json
{"phone":"13800138000","code":"123456","text":"【LinkUp】你的验证码是 123456，5 分钟内有效。"}
```

可选用 `SMS_WEBHOOK_TOKEN` 作为 Bearer Token。阿里云/腾讯云短信可先通过你自己的网关适配，或者继续扩展 `server/app.py` 中的 `send_sms()`。

## 视频通话与公网部署

浏览器/WebView 的摄像头与麦克风通常要求 **HTTPS**（`localhost` 例外）。正式部署请把后端放在公网 HTTPS 域名后，建议设置 TURN：

```bash
LINKUP_ICE_SERVERS="stun:stun.l.google.com:19302,turn:turn.example.com:3478|username|password"
```

没有 TURN 时部分移动网络可能无法建立点对点通话。当前 MVP 的通话只在 App 打开且收到 WebSocket 来电时工作；App 关闭后的离线推送/来电需要付费 Apple Developer 账号、APNs、PushKit 与 CallKit。

## iPhone IPA

`ios/` 是 SwiftUI + WKWebView 外壳。首次启动显示服务器地址页面，填写已部署的 LinkUp 地址（本地测试可填 `http://电脑局域网IP:8787`）后进入应用。外壳已添加相机、麦克风与图片权限说明。

GitHub Actions 的 `Build unsigned LinkUp IPA` 工作流会生成 `LinkUp-unsigned.ipa`。下载后用 Sideloadly 或 AltStore 配合自己的 Apple ID 重签安装。

## 安全与上线限制

- 开发验证码只用于测试，不能用于公开运营。
- 公开运营前请配置 HTTPS、真实短信、TURN、备份与日志脱敏。
- 聊天/朋友圈属于用户生成内容，需要用户协议、隐私政策、举报、拉黑、内容审核和删除机制。
- 中国大陆公网服务通常需要 ICP 备案并遵守相关实名与内容安全要求。
- 本项目是 MVP 源码，不包含任何短信密钥、服务器或 Apple 签名证书。
