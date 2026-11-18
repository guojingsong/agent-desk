---
id: AD-09
title: 登录态复核与 API key 接管
layer: L2
ports: []
depends_on:
  - AD-07
  - AD-08
paths:
  - tools/check_sites.py
  - agentdesk.json
  - src/agentdesk/api_channel.py
  - src/agentdesk/paths.py
  - tests/test_offline.py
budget: 200 行 / 5 文件
prompt_ref: null
prompt_hash: null
out_of_scope: 不实现站点通用发送；不复制密钥；不因通道未接就把已登录体标离线
owner: workbuddy
lease_until: null
status: review
delivered_by: workbuddy
rework_count: 1
last_reject_reason: "首轮探测只等 1 秒，SPA 未渲染完，13 站全判落地页、输入框 0；改为 readyState 后等 5 秒，并把状态口径从「是否在对话页」改为「输入框在且无登录键」。"
reviewed_by: null
reviewed_at: null
review_ref: null
---
## 目标

两件事：

1. **评价昨天保存的已登录 Web 端**：按昨天快照同一套只读判据逐站复核，并把结果写回
   agent-desk 名册（状态 + 备注），不是只在聊天里说一句。
2. **接管已配置的 DeepSeek API key**：agent-desk 原只认环境变量/工程 `.env`，
   所以页面显示「未配置」。改为引用外部 `.env`（只存路径），并把 API 执行体纳入管理。

## 做了什么

1. `tools/check_sites.py`：逐站开标签页 → 等 `readyState=complete` 再等 5 秒（SPA）→
   只读读 DOM → `sites.assess` → 关标签页；结果落 `data/site-checks/latest.json`；
   `--dry` 只复核，默认写回 `web-<site>` 名册。
2. 状态口径修正：不再用「是否在对话页」判死活。**输入框在且无登录键 = 已登录可用**
   （active）；有登录键 = paused；无输入框 = standby；未打开 = offline。
   通道未接入写进 note，不因此把已登录体标成离线。
3. `agentdesk.json [api].key_file` 引用
   `L:/githubworkspace/云匠矩阵-V1.0/整理前/ai-browser-Pro5+/CloudCraftsman/runtime/.env`；
   `api_channel.api_key()` 优先级：环境变量/工程 `.env` > 引用文件；`status.source` 标 `env|file`。
4. 新建并绑定两个 API 执行体：`api-chat`（deepseek-chat）、`api-reasoner`（deepseek-reasoner）。

## 复核结果（2026-11-16 22:30，只读）

| 判定 | 站点 | 数量 |
|---|---|---|
| 可用（已在对话页） | doubao、yuanbao、zhipu | 3 |
| 已登录（入口页有输入框、无登录键） | deepseek、metaso、tiangong、tongyi、xinghuo、yiyan、ai360、kimi、yi | 9 |
| 待核（无输入框） | nami | 1 |
| 未打开/需登录 | 无 | 0 |

与昨天快照的差异：`kimi` 从「游客态」变为有输入框、无登录键；`yi` 从「未打开」变为
可打开；`tiangong` 从「可用」退回入口页（仍已登录）。`doubao`/`yuanbao`/`zhipu` 仍可用。

## API 实测

| 项 | 结果 |
|---|---|
| `api_status.configured` | **true**，`source=file`，key_len=35 |
| `deepseek-chat` | 返回 `OK`（total_tokens=9） |
| `deepseek-reasoner` | 返回 `正常`（total_tokens=61；首次 16 token 只出推理无正文，已复测） |
| 绑定 | `bound_api=2`；`api-chat`/`api-reasoner` 均 `api-real` |
| 投影 | 不含明文/掩码/长度 |

## 判据

| 判据 | 期望 |
|---|---|
| `pytest tests -q` | 56 passed |
| `--selftest` | 24/24 |
| `tools/check_sites.py --dry` | 13 站逐站判定，写 `latest.json` |
| `agentdesk.json` 引用 | `api_key()` 取到 key，`source=file`，不复制 |

## 边界

- 复核只证明「页面有输入框/无登录键」，**不证明能发**；站点通道仍未接入。
- 登录态可能随时过期；页面改版会让判定失真，需重跑本工具。
- API 调用计费极低但非零；只在验收时发最小请求。
