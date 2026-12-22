# MCP 服务 · 马维斯接入（2026-12-23）

AgentDesk 现在自带一个零依赖的 **MCP stdio 服务**，让马维斯（Marvis）等支持 MCP 的客户端
直接调用受管单元的管理能力。它与管控页、CLI 共用同一份真值（名册 `status` 与
`data/lifecycle.json`），不另起一套状态。

## 1. 启动方式

```bash
cd L:\githubworkspace\rhgc-projects\agent-desk
set PYTHONPATH=src
python -m agentdesk --mcp
```

- 协议：MCP over stdio（一行一条 JSON-RPC 2.0）；`stdout` 只输出协议行，日志只走 `stderr`。
- 启动后 stderr 会打一行：`[agentdesk-mcp] ready root=... version=0.1.0`。
- 它通常由 MCP 客户端（如下面的马维斯配置）自动拉起，不需要手动常驻；也可以手测。

## 2. 马维斯里怎么接

入口：**技能广场 → 工具箱 → 连接 → 我的连接 → 自定义连接 → 自定义配置 MCP**，粘贴下面的
配置并保存，打开开关；成功时卡片上会显示工具数量（本服务为 **8 tools**）。

```json
{
  "mcpServers": {
    "agentdesk": {
      "command": "C:\\Users\\guo\\AppData\\Local\\Programs\\Python\\Python312\\python.exe",
      "args": ["-m", "agentdesk", "--mcp"],
      "env": {
        "PYTHONPATH": "L:\\githubworkspace\\rhgc-projects\\agent-desk\\src",
        "AGENTDESK_ROOT": "L:\\githubworkspace\\rhgc-projects\\agent-desk",
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

- 机器不同就改 `command` 的 Python 路径；`PYTHONPATH` 必须指向 `agent-desk\src`，
  `AGENTDESK_ROOT` 指向 `agent-desk` 工程根（不然会读错 `data/`）。
- 腾讯云机器看不到 L 盘：不能照抄上面配置，需要把 `agent-desk` 拷到该机（或在能访问的机器上
  另起服务）；马维斯 MCP 只对同一台机器的 stdio 生效。
- 移动云电脑上的马维斯：同样要在该机有 `agent-desk` 代码与 Python 环境。
- 接上后可以直接说：「列出受管单元状态」「验证 mavis-1」「停用 workbuddy-2」
  「把 workbuddy-3 的启动提示词给我」「把 mavis-4 的规则改成……」。

## 3. 工具清单（8 个）

| 工具 | 类型 | 参数 | 作用 |
|---|---|---|---|
| `lifecycle_list` | 只读 | `probe?`（默认 true）、`full?` | 列出 10 个单元的状态、宿主、批次、最近验证；`full=true` 返回完整投影 |
| `lifecycle_verify` | 写（记验证） | `id?`（留空/all=全部） | 运行验证并追加 `kind=verify` 证据；含 DeepSeek API 真调用，可能 10~60 秒 |
| `lifecycle_start` | 写 | `id` | 槽位置在岗；本机客户端未运行则尝试拉起；`deepseek-api` 先校验 Key |
| `lifecycle_stop` | 写 | `id` | 槽位置暂停（`paused`），不结束宿主客户端进程；API 停止后 `api_chat` 被拒 |
| `lifecycle_restart` | 写 | `id` | `stop → start` |
| `lifecycle_prompt` | 只读 | `id` | 返回启动提示词（管理路径 → 智能体名称 + 能力规则 → 工作包/交付路径） |
| `lifecycle_set_rules` | 写 | `id`、`rules?`、`reset?` | 保存该单元能力规则（上限 4000 字）或 `reset=true` 恢复默认 |
| `host_control` | 写 | `vendor`（mavis/workbuddy）、`action`（start/stop）、`force?` | 本机宿主客户端进程控制；**stop 必须 `force=true`**，会中断该机全部对话 |

`id` 取值：`mavis-1..6`、`workbuddy-1..3`、`deepseek-api`（也认成员 `api-chat` / `api-reasoner`）。

## 4. 协议手测（不经马维斯）

PowerShell 里可以直接喂 JSON 行：

```powershell
$env:PYTHONPATH = "L:\githubworkspace\rhgc-projects\agent-desk\src"
$env:AGENTDESK_ROOT = "L:\githubworkspace\rhgc-projects\agent-desk"
@(
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"t","version":"1"}}}'
  '{"jsonrpc":"2.0","method":"notifications/initialized"}'
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"lifecycle_list","arguments":{"probe":false}}}'
) | "C:\Users\guo\AppData\Local\Programs\Python\Python312\python.exe" -m agentdesk --mcp
```

预期：`stdout` 恰好 3 行 JSON-RPC（通知不回应），`id=1` 回 `protocolVersion` 与
`serverInfo.name=agentdesk`；`id=2` 返回 8 个工具；`id=3` 返回 `counts.total=10`。
`stderr` 只有一行 `[agentdesk-mcp] ready ...`。

## 5. 安全与边界

- **不提供任意命令执行**：8 个工具都只调用 `lifecycle` 的既有函数，参数受校验；
  不开放 shell、文件读写、网络代理。
- **写动作可追溯**：每次调用（成功/失败）追加一行到 `data/mcp_calls.jsonl`：时间、工具、
  目标、耗时、ok、错误摘要；**不记规则正文与提示词正文**；审计文件不入 git（`data/` 已忽略）。
- **保留守卫**：`host_control` 的 stop 没有 `force=true` 会被拒绝（会中断该机全部对话）；
  `deepseek-api` 缺 Key 拒绝启动；停止 API 后 `api_chat` 被拒。
- **能力规则不是权限**：规则只是写进提示词的文字，真正的边界是工具白名单与守卫。
- **不代 owner 决策**（OD-01~OD-12 留白）、不改产品代码/模式卡：MCP 不提供这类工具。
- **密钥不入画面/对话**：`lifecycle_list` 只返回 `api.configured` 与 `api.source`，不返回
  任何 Key、掩码或长度。

## 6. 故障排查

| 现象 | 检查 |
|---|---|
| 马维斯卡片显示 0 tools / 连接失败 | `command` 的 Python 路径是否存在；`PYTHONPATH` 是否指向 `agent-desk\src`；手动执行 `python -m agentdesk --mcp` 看 stderr 的 ready 行 |
| 状态/名册不是本工程的 | `AGENTDESK_ROOT` 是否指向 `L:\githubworkspace\rhgc-projects\agent-desk` |
| 调用成功但没痕迹 | 看 `data/mcp_calls.jsonl` 是否有新行；本机真实根是工程根下 `data/` |
| 验证很久 | `lifecycle_verify all` 含 2 个真实 API 调用，等 10~60 秒；单验用 `id` |
| 提示词里出现 `未探测` | 移动云电脑/腾讯云的进程本机探测不到，属如实标注；验证时由对应机器或 SSH 复核 |

## 7. 实测记录（2026-12-23）

- 离线测试：`pytest -k mcp_` 4 passed；完整离线套件见当次审计输出（原 119 + 4 = 123）。
- 协议实测：stdio 子进程 `initialize` → `tools/list`（8 个）→ `lifecycle_list`（10 单元）
  → `lifecycle_prompt workbuddy-3`（管理路径 `C:\rhgc\w3`，无 `L:`）→ `host_control`
  无 force 返回 `isError` 并提示 force → 未知方法 `-32601`。
- 守卫实测：`lifecycle_stop mavis-1` 后名册 `paused`；`lifecycle_set_rules` 后提示词同步；
  `reset` 回默认；`lifecycle_start` 回 `active`。

## 8. .sh 启动脚本（Git Bash，可直跑）

工程根已有 `agentdesk-mcp.sh`，封装了环境变量与 Python 路径，可在 Git Bash 直接运行：

```bash
cd /l/githubworkspace/rhgc-projects/agent-desk
bash agentdesk-mcp.sh config   # 打印马维斯「自定义配置 MCP」要粘贴的 JSON（command=Git Bash，args=本脚本）
bash agentdesk-mcp.sh test     # 自测 initialize / tools/list(8) / lifecycle_list(10 单元)
bash agentdesk-mcp.sh list     # 打印 10 个受管单元当前状态
bash agentdesk-mcp.sh          # 前台启动 MCP stdio 服务（马维斯等客户端会以子进程方式调用它）
```

- 组件：`command` 用 `C:\Program Files\Git\bin\bash.exe`，`args` 指向本脚本绝对路径，
  `env` 只需 `AGENTDESK_ROOT` 与 `PYTHONIOENCODING`（脚本自行设置 `PYTHONPATH`）。
- Python 可用环境变量 `AGENTDESK_PYTHON` 覆盖，默认指向本机 Python 3.12。
- 脚本必须保持 LF 换行；如从 Windows 编辑器改过导致报 `$'\r': command not found`，用
  `sed -i 's/\r$//' agentdesk-mcp.sh` 复原。
