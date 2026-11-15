---
id: AD-03
title: API 通道与受围栏 agent loop
layer: L2
ports: []
depends_on:
  - AD-01
paths:
  - src/agentdesk/api_channel.py
  - src/agentdesk/agentloop.py
budget: 1800 行 / 2 文件
prompt_ref: null
prompt_hash: null
out_of_scope: 不发真实 chat/completions；不落密钥；不代签 agent 产出
owner: workbuddy
lease_until: null
status: review
delivered_by: workbuddy
rework_count: 0
last_reject_reason: null
reviewed_by: null
reviewed_at: null
review_ref: null
---
## 目标

把 V1.0 `tools/apiagent.py`（1229 行）与 `adminconsole.py` 的 `api_*` 段提取为 API 通道：
状态 / 激活 / 退回网页版 / 同步对话 / 带围栏的工具循环。

## 硬约束（缺一不可）

1. 路径围栏：作业根只能在 `data/work/<agent>/` 之内，越界立即拒绝。
2. 命令白名单、写入白名单、步数与超时上限。
3. 每步留痕落 `collab/agent-runs/`。
4. **不代签**：agent 产出是草稿，签收权在人。
5. 密钥只从 `DEEPSEEK_API_KEY` 或工程根 `.env` 读；页面与痕迹不含明文、掩码、长度。

## 验收标准（每项可机器判定）

- [x] `run_loop(..., root="C:/Windows")` 抛 `ValueError` 且消息含「之内」
- [x] 默认作业根落在 `data/work/` 内且目录可建（agentloop.run 打桩，不联网）
- [x] `api_status` 字段齐全且顶层无 `key`；投影里连 `key_mask` / `key_len` 也剥掉
- [x] 切到 API 通道前备份网页绑定 `prev_web`，`restore_web` 可原样切回；无备份时明确报错
- [x] `ACTIONS` 全表 18 个动作逐个走 `apply_action`，只有业务异常、无编码错误、不联网
      → `pytest -k "api_ or loop_ or every_action"`

## 实测（2026-11-15）

上述 5 组用例全绿；`ACTIONS` 全表用例断言集合与注册表严格相等，新增动作必须同步该用例。

## 边界

**未接真实密钥**，真实模型名、额度、超时行为未验证；只验状态机、通道切换与围栏。
**停在 review，待 human-owner 签收。**
