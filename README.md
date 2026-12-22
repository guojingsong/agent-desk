# 元工具-AgentDesk

> 从「云匠矩阵 V1.0 元工具」中提取 **web 版 agent 管理**能力而成的独立产品。
> 与 `云匠矩阵 V2.0`（`rhgc-projects/v2`）同一级别：独立仓库、独立真值源、运行时不依赖 V1.0。
> 建立：2026-11-15。开发过程由 V1.0 元工具管理，交付物零 import V1.0。

---

## 1. 一句话定位

**管 agent 的，不管活。** AgentDesk 只负责把外部智能体（网页版 AI、API 模型）接进来、
派得出去、收得回来、留得下痕；项目、卡池、评审、签收、工程台账一律不在本产品内。

## 2. 与 V1.0 / V2.0 的三轴关系

| 轴 | 归属 | 说明 |
|---|---|---|
| 产物轴（运行时） | **本产品** | 零 import、零读取 V1.0 的代码、账本、事实录与路径配置 |
| 过程轴（施工期） | V1.0 元工具 | 建项、拆卡、评审、签收由 V1.0 `adminconsole` 执行，数据落本目录 |
| 数据轴 | **本产品** | `data/` 下四份真值：名册、通道、产物、痕迹，不与 V1.0 `collab/` 共用 |

与 V2.0 的区别：V2.0 是「协同开发工程底座」（管活怎么算完成），
AgentDesk 是「智能体通道管理台」（管活由谁发出、发出后回来的东西在哪）。

## 3. 能力范围

### 覆盖（用户 2026-11-15 选定：网页版 + API 双通道）

| 能力 | 实现 | 对应 V1.0 action |
|---|---|---|
| 执行体名册 | 名册文件（front-matter）+ 角色目录 | `list_agents` / `role_catalog` |
| 类型与分身 | 对齐 V1：board/gm/arch/pm/dev/doc/qa，`title`=CC-*-INST 分身码，`brain`=思/做/省；支持 `instance_of` 多分身 | — |
| 状态与设定 | 在岗/待命/暂停/离线；特殊设定、特别功能、温度、max_tokens、并发与日限额（`data/settings/`） | — |
| 全量纳管 | 现有 DeepSeek 会话、站点目录、pro5 组合体、WorkBuddy/马维斯分身，幂等登记 | — |
| 站点解析管理 | 20 站点 × 9 类选择器（input/send/reply/busy/new_chat/session_item/stop/file_input/toggle）；站点覆盖存 `data/parsers/`，只读探测命中数 | pro5 `adapters/generic.py` 同口径 |
| 通用收发通道 | 非 DeepSeek 站点按 `parsers` 选择器填字/发送/收件；发送以「输入框清空」为唯一判据（placeholder 占位不算残留），收件只取最后一条助手消息 | 已真发验证 2 站有归档硬证据（豆包、WebBuddy）；WebBuddy 用 `Input.insertText`+真实 Enter 真发 3 轮（发送键 disabled 是假信号，见 PAT-13，归档 `docs/WebBuddy-3轮讨论-2026-11-17.md`）；2026-11-19 修复：点击 disabled 发送键会让编辑器失焦、随后 Enter 失效致误判 stuck，现 Enter 前重新聚焦（回归测试 `test_send_refocus_before_enter_after_disabled_button`）；另 7 站为会话内只读确认（元宝/智谱/秘塔/天工/通义/星火/360），**不算 verified**；其余未验证 |
| 网页版会话绑定 | 新开标签页 → 发开场白 → 等 chat_id → 落绑定 | `ds_map_bind` / `project_activate` |
| 网页版发件 | 写入输入框 → 触发发送 → 回读确认 | `ds_chat` / `chat_send` |
| 网页版收件 | 定稿检测 + 稳定窗口 + 超时返回 `stable=false` | `ds_chat_wait` / `chat_pull` |
| 只读预检 | 绑定/可达/登录态/输入框/生成中，**不发送**；游客态与不可达直接挡下 | — |
| 批量派发 | 预检跳过不可用 → 多会话并发 → 瞬时错误重试 → 批次落盘可查 | `ds_chat_many` / `ds_chat_many_status` |
| 会话重建 | 标签页失联后重建并回绑 | `ds_session_rebuild` |
| 产物落盘 | 回复正文写文件，带 sha256 | `ds_to_artifact` |
| API 通道 | 通道状态 / 激活 / 退回网页版 | `api_status` / `api_activate` / `api_restore_web` |
| 受围栏 agent loop | 路径围栏 + 命令白名单 + 写入白名单 + 步数/超时上限 + 逐步留痕 | `agent_run` / `agent_runs` |
| 痕迹 | 每次收发与每步工具调用落 `data/trace/` | `tr` 页签 |
| 生命周期管理（2026-12-23） | 九个执行体槽位（`mavis-1..6`、`workbuddy-1..3`）+ `deepseek-api` 共 10 个受管单元：启动 / 停止 / 重启 / 验证；**启动提示词**（含管理路径、智能体名称、能力规则）一键复制；**能力规则**按单元在管控页设置（存储 `data/lifecycle.json` 的 `rules`，恢复默认回内置模板）；本机宿主客户端进程启停（停止需 force 二次确认）；API 单元真实调用验证；画面「管控」页签 + CLI + HTTP 动作；真值是名册 `status`，验证与事件落 `data/lifecycle.json` 并追加 `kind=verify` 证据 | `--lifecycle` / `--start` / `--stop` / `--restart` / `--verify` / `--prompt` / `--set-rules` / `--host-control`；HTTP `lifecycle_*` / `host_control`；详见 `docs/生命周期管理-启停与画面控制.md` |
| MCP 服务（2026-12-23） | `python -m agentdesk --mcp`：零依赖 MCP stdio 服务（JSON-RPC 2.0；stdout 只出协议行、日志进 stderr）；8 个工具 `lifecycle_list` / `lifecycle_verify` / `lifecycle_start` / `lifecycle_stop` / `lifecycle_restart` / `lifecycle_prompt` / `lifecycle_set_rules` / `host_control`；与画面/CLI 同源真值；每次调用追加审计 `data/mcp_calls.jsonl`（不记规则与提示词正文）；供马维斯「自定义配置 MCP」接入 | `--mcp`；详见 `docs/MCP服务-马维斯接入.md` |

### 不覆盖（保留在 V1.0 元工具）

项目 CRUD、卡四态、评审与签收、工程 13 阶段链、知识库与图谱、成本策略、入职 onboard、
生命周期与通知、专家团名册。这些与「派出去、收回来」不是同一件事，混在一起正是 V1.0
`adminconsole.py` 膨胀到 11,838 行的原因。

### 三条硬约束

1. **不代签**：agent 产出只是草稿，签收权永远在人。
2. **不读凭据**：API 密钥只从环境变量读，不落盘、不进页面、不写日志。
3. **只读投影**：页面数据由 `state.build()` 从 `data/` 现算，不存第二份状态。

## 4. 血缘（代码私有化，非 import）

| 本工程 | 来源 | 处理 |
|---|---|---|
| `src/agentdesk/cdp.py` | `V1/products/pro5-agent/pro5_agent/cdp.py`（477 行） | 整份私有化，补 `CDPError` 语义与来源归因 |
| `src/agentdesk/web_channel.py` | `V1/tools/adminconsole.py` L888–L2060（`ds_*`） | 重写为通道层，剥离项目/卡池依赖 |
| `src/agentdesk/api_channel.py` | `V1/tools/apiagent.py` + `adminconsole.py` L2047–L2440 | 保留围栏与留痕语义，去掉项目耦合 |
| `src/agentdesk/registry.py` | `adminconsole.py::fm_parse` / `list_agents` / `groups_state` | 名册与绑定改为本工程 `data/` 真值 |
| `src/agentdesk/state.py` | `adminconsole.py::build_state`（原 L344–L410） | 只保留 agent 维度的投影 |
| `src/agentdesk/server.py` | `adminconsole.py` L9250–L9400 | 保留 token / Host / LAN 只读三道闸 |

**判定「零依赖」的可跑方式**（不靠声明）：

```bash
python -c "import ast,sys;fs=list(__import__('pathlib').Path('src').rglob('*.py'));\
bad=[(f,n.names[0].name) for f in fs for n in ast.walk(ast.parse(f.read_text(encoding='utf-8'))) if isinstance(n,ast.Import) and n.names[0].name.split('.')[0] in ('adminconsole','rhgc','webgroup','apiagent','webconsole')];\
print(bad);sys.exit(1 if bad else 0)"
```

## 5. 目录

```
agent-desk/
├── README.md              本文件
├── 00-事实录.md           项目真值入口（决定 / 卡况 / 证据）
├── agentdesk.json         产品级配置（API key 文件路径引用，不存密钥）
├── project.json           元工具可识别的项目描述（rhgc-project/1）
├── src/agentdesk/
│   ├── paths.py           根目录与数据路径（唯一口径）
│   ├── registry.py        名册 + 通道绑定（V1 角色/类型/分身）
│   ├── catalog.py         网页版站点目录（20 站点，仅分类与地址）
│   ├── parsers.py         站点解析方式（9 类选择器 + 覆盖 + 只读探测）
│   ├── patterns.py        失败模式库 PAT-01..12（9 类坑 + 5 项只读 DOM 体检）
│   ├── evidence.py        执行体证据链（三态 verified/seed/rejected，由数据派生）
│   ├── generic_web.py     非 DeepSeek 通用收发（按解析配置）
│   ├── settings.py        执行体设定（特殊设定/参数/限额）
│   ├── cdp.py             纯标准库 WebSocket / CDP 客户端
│   ├── web_channel.py     网页版会话通道
│   ├── api_channel.py     API 通道 + 受围栏 agent loop
│   ├── lifecycle.py       生命周期：10 个受管单元的启停 / 验证 / 宿主客户端控制
│   ├── mcp_server.py     MCP stdio 服务（8 个工具；给马维斯自定义连接接入）
│   ├── state.py           只读投影
│   ├── server.py          HTTP 服务与三道闸
│   ├── ui.py              单页管理台（侧栏导航 + Ctrl+K 命令面板 + P0/P1/P2 驾驶舱 + 抽屉分页）
│   └── __main__.py        CLI 入口
├── tests/                 全离线测试（mock CDP，不联网）
├── tools/                 可复跑验收：audit（统一门禁）/ make_snapshot / e2e_coldstart /
│                          check_frontend / verify_selectors / backfill_evidence / enroll_agents
├── data/                  运行态真值：agents/ channels.json artifacts/ trace/ many/ settings/ parsers/
├── collab/slices/         施工期卡池（AD-01..08 全部 review，未签收）
├── deliverables/          成品与验收证据
└── docs/                  设计与迁移说明
```

## 6. 运行

```bash
cd L:\githubworkspace\rhgc-projects\agent-desk

python -m agentdesk --selftest              # 离线自检，不需要浏览器与网络
python -m agentdesk --list                  # 名册与绑定的只读视图
python -m agentdesk --state                 # 完整状态 JSON（页面同源数据）
python -m agentdesk --bind dev-1 --chat-id abc-123_XY   # 手工挂接已有会话
python -m agentdesk --lifecycle              # 受管单元（6 马维斯 + 3 WorkBuddy + DeepSeek API）一览
python -m agentdesk --start mavis-1          # 启动单元（槽位置在岗；deepseek-api 启用 API 成员）
python -m agentdesk --stop mavis-1           # 停止单元（槽位置暂停；API 成员 paused 后 api_chat 拒绝）
python -m agentdesk --restart mavis-1        # 重启单元
python -m agentdesk --verify all             # 验证全部 10 个单元（含 DeepSeek API 真调用）
python -m agentdesk --host-control mavis:start         # 本机宿主客户端进程控制（stop 需 :force）
python -m agentdesk --mcp                   # 以 MCP stdio 服务运行（马维斯等 MCP 客户端接入）
python -m agentdesk --prompt mavis-1         # 打印启动提示词（管理路径 + 智能体名称 + 能力规则）
python -m agentdesk --set-rules mavis-1 "只读核验；不自行提交"   # 设置能力规则（:default 恢复默认）
python -m agentdesk --preflight              # 只读预检全部已绑定执行体（不发消息）
python -m agentdesk --preflight dev-1,qa-1   # 只读预检指定执行体
python -m agentdesk --evidence                # 证据态汇总（verified/seed/rejected）
python -m agentdesk --evidence web-doubao     # 单个执行体的证据链
python -m agentdesk --patterns                # 失败模式库 PAT-xx
python tools\audit.py                        # 统一门禁：17 项，红灯非零退出
python tools\audit.py --quick                # 跳过 pytest/e2e（更快，不算全绿）
python -m agentdesk --enroll --dry           # 纳管清单（不写盘）
python -m agentdesk --enroll                 # 幂等纳管现有智能体
python -m agentdesk --unbind dev-1         # 解除绑定，不删名册
python -m agentdesk --serve --port 8791     # 管理台（默认绑 0.0.0.0，局域网可访问）
python -m agentdesk --serve --host 127.0.0.1  # 仅本机回环访问
python -m agentdesk --serve --read-only     # 只读管理台：投影 writable=false

python tools/e2e_coldstart.py               # 冷启动端到端（17 项，空临时根）
python tools/check_frontend.py              # 前端静态 + JS 语法（5 项，无需浏览器）
python tools/check_frontend.py --browser    # 追加无头浏览器实渲染（19 项）
python tools/verify_selectors.py            # 选择器与 V1.0 静态一致性（6 项）
```

`--bind` 不碰浏览器，只写 `data/channels.json`；`--chat-id` 既可传 `/a/chat/s/` 后面那段，
也可传完整 URL。`--unbind` 只解绑、不删名册。

网页版通道前置条件：浏览器以 `--remote-debugging-port=9222` 启动。
未启动时 `--selftest` 仍应通过，`activate` 返回明确错误而不挂死。

**不启动服务也能看界面**：`deliverables/管理台-离线快照.html` 是生成时的只读状态投影，
把取数改为读内嵌 JSON、写动作改为明确拒绝，双击即可打开；它不替代管理台，仅用于交付审阅。
重新生成：`PYTHONPATH=src python tools/make_snapshot.py`（脚本会检测页面补丁是否失配，失配即报错而非产出坏快照）。

## 7. 安全边界

- 服务默认监听 `0.0.0.0`（局域网可访问），页面内嵌同源写令牌，**只应在可信局域网内使用**；只给本机用传 `--host 127.0.0.1`；`--lan` 必须同时给 `--token`，否则拒绝启动。
- `POST /api/action` 校验 `X-Console-Token` 与 `Host`，失败一律 403，不回显内部错误。
- agent loop 的写盘只能落在 `--allow-write` 指定的前缀内；命令只允许白名单前缀。
- 密钥只从 `DEEPSEEK_API_KEY`、工程根 `.env` 或 `agentdesk.json [api].key_file`
  显式引用的外部 `.env` 读取；**不复制密钥**，页面与痕迹中永不出现密钥原文。

## 8. 验收判据（可跑，不写「评审通过」）

| 编号 | 判据 | 期望 |
|---|---|---|
| AC-01 | `python -m agentdesk --selftest` | 全部 PASS，退出码 0 |
| AC-02 | 零依赖扫描（见 §4 命令） | 输出 `[]`，退出码 0 |
| AC-03 | `python -m pytest tests -q` | 全绿，无网络访问 |
| AC-04 | `GET /api/state` | 200，顶层含 `product/agents/channels/roles/sessions/artifacts/trace/many/api/browser/counts/writable`；`health` 在每个 `channels[]` 元素内 |
| AC-05 | 无 token 的 `POST /api/action` | 403 |
| AC-06 | `--lan` 且未给 `--token` | 启动即报错退出，不静默放开 |
| AC-07 | `--bind` → `--list` → `--unbind` | 绑定可见、解绑不删名册；缺 `--chat-id` 时 rc=2 |
| AC-08 | `--serve --read-only` 后 `GET /api/state` | `writable=false`，且 POST 一律 403 `why=read-only` |
| AC-09 | `python tools/check_frontend.py --browser` | 服务页与快照均无 JS 运行时异常，徽章/计数/名册由 JS 填入 DOM（19 项 PASS）；另有真实交互校验：KPI 联动筛选后的计数与 `/api/state` 真值一致 |
| AC-10 | `python tools/verify_selectors.py` | 6 个 `_JS_*` 常量去注释后与 V1.0 逐字一致；常量名集合相等 |
| AC-11 | `python -m agentdesk --preflight` | 只读：返回每人的 `verdict/why`，不发送任何消息；无绑定时 `ok=false` + 明确说明，rc=1 |
| AC-12 | `python -m agentdesk --enroll --dry` → `--enroll` → 再 `--dry` | 首轮列出待建项；落盘后再跑待建为 0（幂等）；DeepSeek 会话按 chat_id 去重 |
| AC-13 | `agent_settings_save` → `agent_settings` | 特殊设定/参数/限额往返一致；温度越界、未知参数键被拒（负对照） |
| AC-14 | `parser_save` → `parser_get` → `parser_probe` | 站点覆盖与默认值合并；未知键/空选择器/`javascript:` 被拒；探测只读（不点/不发/不滚动） |
| AC-15 | `agentdesk.json [api].key_file` → `api_status` | `configured=true`、`source=file`；投影不含明文/掩码/长度；真实 `chat/completions` 返回 |
| AC-16 | `pytest -k generic_site` | 非 DeepSeek 站点按解析配置发送/收件；发不出去报 stuck，不伪装成功 |
| AC-17 | `pytest -k placeholder` | 输入框只剩 placeholder（Slate/ProseMirror 子节点）判为已清空；负向对照：声明无占位时必须判 stuck |
| AC-18 | `pytest -k evidence` | 三态派生：预检=seed、真发带原文=verified、最近失败=rejected；**真发无原文只能算 seed**（负向对照，防注水） |
| AC-19 | `python tools/audit.py` | 17 项 unified gate：名册合法 / active 有证据 / 证据不悬空 / verified 带原文 / 模式卡完整且引用不悬空 / 解析无空组 / **README 站数=证据站数** / 自检 / 零依赖 / 前端 / 选择器 / e2e / pytest / 服务指纹 |
| AC-20 | `python -m agentdesk --lifecycle` → `--verify all` | 10 个受管单元齐全；验证逐步核对 名册/通道/派工目录/工作包/交付目录/宿主客户端（或 API 真调用）；停止后 `status=paused` 且 `api_chat` 被拒；宿主停止无 `force` 被拒 |
| AC-21 | `--prompt mavis-1` / `--prompt workbuddy-3` / `--set-rules` / 管控页「启动提示词与能力规则」 | 提示词含管理路径 + 智能体名称 + 能力规则 + 工作包/交付路径（腾讯云走 `C:\rhgc\w3` 无 `L:` 路径）；改规则后提示词与投影同步，恢复默认回模板；离线测试与前端实渲染通过 |
| AC-22 | MCP stdio（`initialize` → `tools/list` → `tools/call`） | `--mcp` 回显协议版本、8 个工具齐全；`lifecycle_stop`/`start`/`prompt`/`set_rules` 与画面同源生效；`host_control` 无 `force` 拒绝；stdout 仅 JSON-RPC 行、通知不回应、坏 JSON 报 -32700；审计落 `data/mcp_calls.jsonl` |
