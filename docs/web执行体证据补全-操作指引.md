# web 类执行体：怎么补证据（操作指引）

> 面向 19 个 `kind=web` 执行体（deepseek / ai360 / doubao / kimi / metaso / nami /
> tiangong / tongyi / xinghuo / yi / yiyan / yuanbao / zhipu / webbuddy）。
> 它们的共同点是：没有 API，只有网页版对话界面。要留下「能干活」的证据，
> 唯一的路是**真的发一条消息、真的收到回复**——不是点一下按钮就算数。

---

## 0. 一句话原理

证据 = `evidence.state=verified`，它由 agent-desk 的 **web 通道**产生：
用 CDP（Chrome DevTools Protocol）接管一个**已登录**的浏览器标签页，
填字、发送、等回复。收到了回复 → `last_kind=send`、`last_ok=true` → 记为 verified。

反面例子（`web-kimi` 现在是 rejected）说明它不是走过场：
真发之后被重定向到 `/membership/pricing?from=quota_exceeded_unknown`（配额用尽），
于是如实记为失败——**证据链宁可空着，也不许写成许愿池**。

---

## 1. 前置条件（三件事缺一不可）

1. **端口**：agent-desk 通过 CDP 端口连浏览器（默认见 `paths.cdp_port()`）。
2. **浏览器**：一个**带远程调试端口启动**的 Chrome/Edge，且**已在该站点登录**。
   启动示例（端口以 `cdp_port()` 实际值为准，下例取 9222）：
   ```
   "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" ^
     --remote-debugging-port=9222 ^
     --user-data-dir="C:\Users\guo\AppData\Local\Temp\edge_agentdesk" ^
     https://chat.deepseek.com
   ```
   > 不要用日常主 profile 直接开调试口；用独立 `--user-data-dir` 更干净，
   > 代价是新 profile 要重新登录一次。
3. **agent-desk 在跑**：`http://127.0.0.1:8791`（`service_ctl` 里登记为 agentdesk）。

---

## 2. 三个动作（都走 `POST /api/action`）

agent-desk 的写动作统一入口是 `POST http://127.0.0.1:8791/api/action`，
body 形如 `{"action": "<动作名>", "params": {...}}`。补证据只用到其中三个：

### 2.1 `web_activate` —— 给执行体绑定/新建一个会话
```json
{"action": "web_activate", "params": {
  "id": "web-tongyi", "prompt": "你好，做个连通性测试，回一句『收到』即可"
}}
```
作用：打开站点 → 填第一句 → 发送 → 拿到 `chat_id` 并记住绑定。
`dry=true` 只预演不真发。

### 2.2 `web_send_wait` —— 发一条并**同步等回复**（最常用）
```json
{"action": "web_send_wait", "params": {
  "id": "web-tongyi", "text": "请回复数字 2", "wait": 60
}}
```
`wait` 是等回复的秒数。它返回 `reply`（或超时原因）。
**收到回复后，这次 send 会自动写入一条 evidence**——这就是你要的那条证据。

### 2.3 `evidence_add` —— 人工补一条（在页面上看到回复、但没走通道时）
```json
{"action": "evidence_add", "params": {
  "id": "web-tongyi", "kind": "manual", "ok": true,
  "locator": "https://chat.tongyi.aliyun.com/...", "quote": "2"
}}
```
**`ok` 必须显式写 true/false**——系统不接受「默认成功」，否则证据就失去意义。
只有在**确实看到回复**时才写 `ok:true`，并把原文摘进 `quote`。

---

## 3. 标准操作顺序（以 DeepSeek 系执行体为例）

DeepSeek 站点有专门的会话机制（`chat_id` + `CHAT_URL`），流程最完整：

1. 启动 Edge（带调试口）并登录 `chat.deepseek.com`。
2. `web_activate`：`{"id":"ds-arch-1","prompt":"连通性测试，回『收到』"}` → 得到 `chat_id`。
3. `web_send_wait`：`{"id":"ds-arch-1","text":"请回复数字 2","wait":60}` → 拿到 reply。
4. 查证据：`{"action":"evidence_list","params":{"id":"ds-arch-1"}}`
   → `summary.state` 应从 `seed` 变 `verified`。

对于**非 DeepSeek 的通用站点**（tongyi / doubao / yuanbao …），
agent-desk 走 `generic_web` 通道：打开站点 → 通用填字/发送 → **按站点绑定
`chat_id=site`**。操作命令相同，只是第一步建议先用 `web_bind` 显式绑定一次：
```json
{"action": "web_bind", "params": {
  "id": "web-tongyi", "chat_id": "tongyi",
  "url": "https://chat.tongyi.aliyun.com", "prompt": "你好"
}}
```

---

## 4. 批量体检：先 `web_preflight` 再逐个补

一次探所有 web 执行体「够不够得着」（只读预检，不发消息）：
```json
{"action": "web_preflight", "params": {"ids": ["web-tongyi","web-doubao","web-yuanbao"]}}
```
- 返回 `ok:true` 的：浏览器已登录、页面结构可识别 → 直接 `web_send_wait` 补证据。
- 返回失败且提示「CDP 端口没开 / 未登录」的：先解决前置条件，别硬发。
- 提示「配额受限 / 需会员」的（像 kimi）：**这不是 bug，是事实**，如实记 manual
  `ok:false` 并写清原因，不要伪造成功。

---

## 5. 常见失败与对策

| 现象 | 原因 | 对策 |
|---|---|---|
| `CDP <port> 没开` | 浏览器没带调试口启动 | 按 §1 重启浏览器 |
| `未登录 / 停在入口 URL` | 该 profile 没登录站点 | 在浏览器里手动登录一次 |
| `配额受限 / 重定向到 pricing` | 账号额度用尽 | 换账号或等额度；记 manual `ok:false` 说明原因 |
| `没有 chat_id，无法定位会话` | 还没 activate/bind | 先 `web_activate` 或 `web_bind` |
| 发送成功但没等到回复 | 站点响应慢 | 加大 `wait`（如 90~120 秒）或改用 `web_pull` 取最后一条 |

---

## 6. 边界（不做的事）

- **不伪造**：没看到回复就绝不写 `ok:true`。空着的 `unknown/seed` 比假证据好。
- **不猜**：站点结构识别不了就报错，不硬点。
- **不动账号**：不在页面上做登录、充值、改设置等操作；登录由人手动完成。

---

## 附：当前 19 个 web 执行体的现状（2026-12-13）

- 已验证 2：`web-doubao`（quote「收到 2」）、`webbuddy`（preflight 15 条）
- 已驳回 1：`web-kimi`（配额受限，真发被拒）
- 仅种子 9、无证据 7：待按本指引逐个补
