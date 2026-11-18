# WebBuddy 操作方法（可复跑）

适用：agent-desk 纳管的 WorkBuddy 官方网页版（`www.workbuddy.cn/app`，执行体 id=`webbuddy`，站点 id=`webbuddy`）。
本文件是 WebBuddy 操作方法的**唯一权威来源**；模式卡 PAT-13、解析器 note、执行体 note 只放摘要并回指本文件。

## 0. 前置条件

| 项 | 值 |
|---|---|
| 浏览器 | Chrome，CDP 端口 `9222`，唯一 profile `L:/githubworkspace/_运行时数据/browser-profiles/chrome-profile`（不另建快照） |
| 登录态 | WorkBuddy 已登录（同一 profile 内，勿清理） |
| 页面 | `https://www.workbuddy.cn/app`，标题 `WorkBuddy`；真发后会自动跳 `/app/conversation/<id>` |
| Python | `C:/Users/guo/AppData/Local/Programs/Python/Python312/python.exe`，依赖 `websocket-client` |

所有本地 HTTP 用 `curl --noproxy '*'`，避免代理劫持 127.0.0.1。

## 1. 定位标签页

```
GET http://127.0.0.1:9222/json/list
取 title == "WorkBuddy" 且 url 含 workbuddy.cn 的 tab → webSocketDebuggerUrl
```

连接参数：`websocket.create_connection(ws_url, timeout=15~20, suppress_origin=True)`。

## 2. 真发提问（核心，四步）

关键认知：**发送键 `disabled=true` 是假信号**。Slate 编辑器由 React state 控制，`Input.insertText` 已把文字写进内部 state，按钮外观仍 disabled；补一个 CDP 真实 Enter 键即发出。**不要**用 disabled 判断成败，也别点 disabled 按钮/合成 InputEvent（都无效）。

```
1. focus    : Runtime.evaluate "[contenteditable=true][data-slate-editor=true]".focus()
2. 清空     : Input.dispatchKeyEvent Ctrl+A(keyDown+up) → Backspace(keyDown+up)
3. 写入     : Input.insertText {"text": "<问题文本>"}
4. 发送     : Input.dispatchKeyEvent Enter(keyDown+up, key="Enter", code="Enter", vk=13)
              —— 必须是 CDP 真实键盘事件，不是 JS 合成事件
```

`Input.dispatchKeyEvent` 单个事件的字段：`key / code / windowsVirtualKeyCode / nativeVirtualKeyCode / modifiers / type(keyDown|keyUp)`，`keyDown` 可带 `text` + `unmodifiedText`。

## 3. 抓取回复（流式，三注意）

1. **取全部块**：回复在 `[data-markdown-content=true]`，是**流式多块**（正文 → 画图失败重试 → 画图成功 → 补充文字）。必须取该轮新增的**全部**块再拼接，只取最后一块会得到半句。
2. **等完成标记**：页面出现「已完成 Ns」才算写完。判据：`已完成` 计数增加 **且** md 块数量不再变化（连续 2 次轮询一致）。
3. **页面会切会话**：真发后 URL 从 `/app` 跳到 `/app/conversation/<id>`，页面内计数器归零。**不能用旧页的「已完成」计数判断新轮次成功**，否则会误报失败（首版脚本因此误判 Q2/Q3）。稳妥做法：每轮直接读 DOM 核对「用户问题文本是否上屏 + 是否有新回复块」，或按 URL 变化分段。

轮询模板：

```
md_js  = Array.from(document.querySelectorAll('[data-markdown-content=true]')).map(e=>e.innerText.trim())
每 2~3s 轮询：
  - 用户问题前 12 字是否出现在页面（确认上屏）
  - 新增 md 块数 / 「已完成」计数变化
  - md 内容连续 2 次不变 → 完成
超时 150~180s；超时如实记 [TIMEOUT]，不伪造。
```

## 4. 归档与证据（状态诚实）

- 讨论全文归档 `docs/WebBuddy-3轮讨论-2026-11-17.md`（真实问答，非模拟）。
- 证据链 `evidence.add('webbuddy','send',True, locator='[data-markdown-content=true]', quote=<真实回复原文>, note=<归档位置+方法>, site='webbuddy')` → 状态 `verified`。
- 硬规矩（承接第 2 轮 WebBuddy 给的建议）：**没真发不标 verified**；agent 自述只进 seed；只有带外部回执/原文的证据能升级。

## 5. 验证

```
python tools/audit.py     # 17/17 全绿（含 verified 带原文、README 站数一致）
pytest                    # 83 passed
管理台 http://127.0.0.1:8791/  →  WebBuddy 显示 active + verified
```

## 6. 相关登记位置（摘要，均回指本文件）

- `src/agentdesk/patterns.py` → PAT-13「disabled 是假信号，insertText+Enter 可真发」
- `data/parsers/webbuddy.json` → selectors + note
- `data/agents/webbuddy.md` → capabilities / functions / status / note
- `data/channels.json` → 通道绑定（activated=false 沿用所有 web 站点口径）
- `src/agentdesk/catalog.py` → 站点目录（verified=False 沿用"仅 DeepSeek 标 True"口径）
