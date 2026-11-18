# WebBuddy 按钮功能核对（管理台，2026-11-17 22:24）

范围：管理台 `http://127.0.0.1:8791/` 里针对 WebBuddy（id=`webbuddy`）能点到的全部按钮。
方法：逐个读前端 `ui.py` onclick → JS 函数 → `post(action)` → `server.py` → `web_channel.py` 实现核对，**不是猜**。

## 约定
- 读 = 只读探测，不改数据/不发消息；写 = 改名册/通道/设定或真发消息；导航 = 只切界面。
- 所有写动作经 `post()`，只读模式（`TK` 为空）会被前端拦下并提示，不会发出。

## 一、顶部页签（导航，8 个，全局共用）
`概览 / 名册 / 通道 / 解析 / 治理 / 批量 / 产物 / 痕迹` → `go(k)`，只切页签 + 更新 URL `?tab=`，无副作用。

## 二、名册页 WebBuddy 那一行（3 个专属按钮）
| 按钮 | 动作 | 性质 | 功能 |
|---|---|---|---|
| 工作台 | `openWorkbench('webbuddy')` | 导航 | 打开单执行体抽屉：基本信息/证据态/通道/设定/5 个快捷动作 |
| 设定 | `editAgent('webbuddy')` | 导航 | 跳到"执行体设定"面板并预填 webbuddy |
| 证据 | `showEvidence('webbuddy')` | 只读 | `evidence_list` 展示证据链（状态由证据派生，此处不可改） |
| 名称文字 | `openWorkbench` | 导航 | 同"工作台" |

## 三、工作台抽屉 · 快捷动作（5 个）
| 按钮 | 动作 | 性质 | 功能 |
|---|---|---|---|
| 编辑设定 | `dwToSettings` | 导航 | 跳名册设定面板并 `fillSettings()` 读取当前值 |
| 生成分身 | `prefillClone` | 导航 | 预填 clone-base=webbuddy / clone-id=webbuddy-2，需到名册页填新 id 再点"生成分身"才真正创建（写） |
| 健康检查 | `act('web_health')` | 只读 | 检查页面有无输入框/消息体，判不出如实报 unknown，不编造 online |
| 只读预检 | `act('web_preflight')` | 只读 | `mode=read-only`：只探测可发/被挡清单，不发送、不建会话、不改页面 |
| 去发消息 | `chTarget` | 导航 | 跳通道页并把 ch-target 预填 webbuddy，聚焦输入框（不自动发送） |

另有抽屉右上角 × / 遮罩：`closeWorkbench()`，纯关闭。

## 四、通道页 WebBuddy 那一行（激活/健康/更多）
| 按钮 | 动作 | 性质 | 功能 |
|---|---|---|---|
| 激活 | `web_activate` | 写 | 新开会话、发开场白、回绑 chat_id（WebBuddy 已绑定，一般不需要） |
| 健康 | `web_health` | 只读 | 同健康检查 |
| 更多 ▾ | `toggleMore` | 导航 | 展开下面 6 个 |
| ├ 激活预览 | `web_activate{dry:true}` | 只读 | 预演激活过程，不真建会话 |
| ├ 手工绑定 | `bindManual` → `web_bind` | 写 | 输 chat_id 手工绑定会话 |
| ├ 重建 | `web_rebuild` | 写·较重 | 会话失联后新开会话、重发开场白、回绑；旧 chat_id 进 prev_chat |
| ├ 切到 API | `api_activate` | 写 | 把执行体切到 API 通道（WebBuddy 无 API key，预计会失败） |
| ├ 切回网页 | `api_restore` | 写 | 从 API 通道切回网页 |
| └ 解除绑定 | `confirmUnbind` → `web_unbind` | 写·破坏性 | 弹确认后清掉 chat_id，需重新激活或手工绑定 |

## 五、通道页"发消息"区（ch-target 选 webbuddy 后）
| 按钮 | 动作 | 性质 | 功能 |
|---|---|---|---|
| 只发 | `doSend(false)` → `web_send` | 写·真发 | 发一条消息，不等回复 |
| 发并等回复 | `doSend(true)` → `web_send_wait` | 写·真发 | 发一条并同步等回复（1-3 分钟） |
| 拉全文 | `doPull()` → `web_pull` | 只读 | 滚动采样整段会话文本（会滚动页面但不发消息） |
| 健康检查 | `doHealth()` → `web_health` | 只读 | 同健康检查 |

⚠️ 这 4 个走通用通道 `generic_web.send`。核对 pro5 `adapters/generic.py`：`send()` 用 `Input.insertText` + 兜底"点发送键→回车→Ctrl+Enter"，判据是"输入框清空"——与我 2026-11-17 真发验证成功的 insertText+Enter 机制一致，**推断可用**，但尚未在管理台按钮上实测；稳妥仍按 `docs/WebBuddy-操作方法.md` 的四步走。

## 六、设定面板（editAgent 跳过去后）
| 按钮 | 动作 | 性质 | 功能 |
|---|---|---|---|
| 读取 | `fillSettings()` | 只读 | 载入当前状态/特别功能/设定/参数/限额 |
| 保存设定 | `saveSettings()` | 写 | `agent_update`(status + functions) + `agent_settings_save`(special/params/limits) |

## 七、解析页（WebBuddy 站点选择器）
| 按钮 | 动作 | 性质 | 功能 |
|---|---|---|---|
| 保存解析 | `parser_save` | 写 | 保存 webbuddy 的 input/send/reply 选择器（改后证据指纹会过期，需重新取证） |
| 只读探测 | `parser_probe` | 只读 | 只读命中检测，不发不点不滚 |
| 读取 | `fillParser()` | 只读 | 载入当前选择器 |

## 八、名册页"新建/分身"区（需先选 webbuddy 才相关）
- 保存（`saveAgent`）：写，改 id/name/role/model/note。
- 生成分身（`cloneAgent`）：写，复制 webbuddy 的角色/类型/能力/设定生成分身，status=standby。
- 新建 API 执行体（`addApiAgent`）：写，与 webbuddy 无直接关系。

## 汇总
- **只读按钮**：证据、健康检查、只读预检、激活预览、拉全文、读取（设定/解析）、各页签导航、工作台/设定/去发消息的跳转、关闭抽屉。
- **写按钮**：激活、手工绑定、重建、切到 API、切回网页、解除绑定（破坏性）、只发、发并等回复、保存设定、保存解析、保存名册、生成分身。
- **对 WebBuddy 特别提醒**：
  1. 真发首选 `docs/WebBuddy-操作方法.md` 的 insertText+Enter 四步（已实测）；界面"只发/发并等回复"是推断可用。
  2. "切到 API"对 WebBuddy 无意义（无 API key）。
  3. "解除绑定""重建"会改/清 chat_id，操作前想清楚。
  4. "保存解析"会改指纹，改后原 verified 证据会变 stale，需重新真发取证。

---

## 九、从控制台"启动 WebBuddy"到底怎么做（22:30 核实）

**结论：WebBuddy 当前已是启动状态，无需再启动。** 实测 `/api/state` 通道投影：

```
status=active  证据=verified  bound=true  mode=web-real
chat_id=webbuddy  url=https://www.workbuddy.cn/app
```

"启动"分两种，按钮行为不同（已核实 `web_channel.activate` 实现）：

1. **点通道页「激活」按钮**（`web_activate`）→ **会被短路，什么也不做**。
   因 `activate()` 开头判定：`if ch.chat_id and ch.mode == 'web-real' and not dry: return {mode:'already'}`。
   返回 `mode=already`，提示"已绑定网页版会话；要重建请用 rebuild"。**不会重复建会话、不会重复发开场白。**

2. **真正想发消息用 WebBuddy** → 不点"激活"，而是：
   - 通道页把 `ch-target` 选 `webbuddy`（或从工作台抽屉点「去发消息」自动预填）；
   - 填内容 → 点「只发」/「发并等回复」（走 `web_send` / `web_send_wait`）；
   - 或直接用已验证的 CDP 四步（`docs/WebBuddy-操作方法.md`），这是最稳妥的。

3. **什么时候才需要动"激活/重建"**：
   - 会话失联、`chat_id` 失效 → 点「重建」（`web_rebuild`，会新开会话+重发开场白+回绑，旧 id 进 prev_chat）；
   - 被解绑过（`chat_id` 清空）→ 才需要「激活」或「手工绑定」。
   - 单纯"想开始用"不适用这两个——它已经在岗且已绑定。

⚠️ 前提：9222 上的 WorkBuddy 页面需保持登录态（同一 profile）。控制台发消息依赖那个已打开的浏览器会话，浏览器没开/没登录会失败。

---

## 十、标签页关了怎么重开（22:32 实测）

场景：9222 上的 WorkBuddy 标签页被关掉，但 Chrome 主进程还在（9222 端口通）。**不用重启浏览器**，登录态跟着 profile 走，重开标签页即可恢复。

### 情况 A：Chrome 还活着（9222 可访问）——最常见
先确认：`curl -s --noproxy '*' http://127.0.0.1:9222/json/version` 有返回。
然后新建标签页（必须用 PUT）：

```bash
curl -s --noproxy '*' -X PUT "http://127.0.0.1:9222/json/new?https://www.workbuddy.cn/app"
```

- 返回新 tab 的 `id` / `webSocketDebuggerUrl`。
- 等 2-3 秒，再 `curl -s --noproxy '*' http://127.0.0.1:9222/json/list` 确认出现 `title=WorkBuddy` 的页。
- 校验登录态：连该 tab 的 ws，读 `document.body.innerText`，出现「新建任务 / 专家·技能·连接器 / 资料库」即在岗；再验输入框 `[contenteditable=true][data-slate-editor=true]` 与发送键 `[aria-label*=发送]` 命中。
- 注意：个别时候 `/json/new` 创建的页会秒退（title 空、随后从 list 消失），**重试一次通常就好**；以 `/json/list` 里稳定存在 `title=WorkBuddy` 为准。

### 情况 B：整个 Chrome 都退出了（9222 不通）
用原 profile 重新拉起（命令行取自现有 Chrome 进程，中文目录名用实际路径）：

```
C:/Users/guo/AppData/Local/Google/Chrome/Application/chrome.exe \
  --remote-debugging-port=9222 \
  --user-data-dir=L:/githubworkspace/_运行时数据/browser-profiles/chrome-profile \
  --no-first-run --no-default-browser-check --disable-background-networking \
  https://www.workbuddy.cn/app
```

- **务必用同一个 `user-data-dir`**（唯一 profile，不另建快照），否则登录态丢失。
- 起来后按情况 A 的校验步骤确认。
- WorkBuddy 与 DeepSeek 登录态都在这一个 profile 里，重启后两个站点都在。

### 恢复后
WebBuddy 通道绑定（`chat_id=webbuddy`, `mode=web-real`）不依赖具体 tab id，标签页重开后绑定仍然有效。直接按 `docs/WebBuddy-操作方法.md` 真发即可；或在控制台通道页选 webbuddy 发消息。

---

## 十一、「点激活没启动」缺陷修复（22:45 实测）

**现象**：WebBuddy 标签页被关掉后，点通道页「激活」按钮，页面没有任何反应——用户理解为"没启动"。

**根因**：`web_channel.activate()` 旧代码只看绑定（`chat_id` + `mode=web-real`）就短路返回 `mode=already`，**从不检查页面是否还开着**。标签页关了也谎报"已绑定"，于是什么都不做。

**修复**（`web_channel.py`）：
- 新增 `_ensure_generic_ready()`：通用站点已绑定时，先用 `open_site(open_if_missing=False)` **只读探测**页面是否活着；
  - 关了 → `open_site(open_if_missing=True)` **自动补开标签页**，返回 `mode=restarted`；
  - 开着 → 返回 `mode=already`；
  - 补开后轮询最多 8 秒等 React 渲染输入框（实测 WebBuddy 约需 3 秒），首次命中零等待；
  - 页面开了但无输入框（登录失效）→ 如实 `mode=not-ready`，不谎称就绪；
  - 补开失败 → `mode=unreachable`。
- **不改 chat_id、不重建会话**——绑定没坏，坏的只是标签页被关掉。
- DeepSeek 站点保持原短路逻辑（避免破坏既有行为与测试）。
- 前端 `act()`：`web_activate` 返回带 `note` 时显示醒目中文提示（如"标签页曾关闭，已自动重开；现在就绪，可直接发消息"），仍附原始 JSON 供追溯。

**端到端实测**（真实 CDP）：关闭 WorkBuddy 标签页（0 个）→ 调 `web_activate` → 返回 `mode=restarted, input=true` → 标签页恢复（1 个）。

**测试**：新增 4 个用例（补开成功/页面在/登录失效/轮询等待）；负向对照——把修复关掉后守卫全部 FAIL，证明不是恒过。pytest 87 passed，门禁全绿。

**结论**：现在「激活」按钮对通用站点是真正的"启动/补活"按钮——页面关了点它会自动重开，不再空转。
