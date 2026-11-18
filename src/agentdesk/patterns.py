# -*- coding: utf-8 -*-
"""失败模式库：把「真发踩过的坑」变成可复用、可自动体检的条目。

借鉴云匠案例库的**模式卡**（`case_pattern`）：一条模式不是故事，而是
`定义 / 适用 / 不适用 / 怎么查 / 怎么修`。本模块把 2026-11-17 真发 13 个站点
踩出来的 10 类坑固化成 `PAT-xx`，其中 5 类能做**只读 DOM 体检**，
在真发之前就拦住「看起来能用、实际发不出去」的执行体。

体检只做读取（querySelectorAll / getBoundingClientRect / elementFromPoint），
**不点击、不输入、不滚动、不发送**。
"""
import json

from . import paths

#: 体检级别：warn=会导致发不出去或收错；info=已知差异，已有对策
LEVELS = ("warn", "info")

#: 内置模式（code 一旦发布不再改语义，只追加）
PATTERNS = [
    {
        "code": "PAT-01",
        "test": "test_generic_send_rejects_false_success",
        "name": "发送键假成功",
        "symptom": "点了发送键但输入框仍有原文，旧逻辑直接返回成功",
        "check": "发送后必须校验输入框清空；清不空报 stuck",
        "fix": "按钮 → 单次真实回车 → 再点按钮，三步都校验清空",
        "auto": False,
        "sites": ["yuanbao"],
    },
    {
        "code": "PAT-02",
        "name": "双回车终止生成",
        "symptom": "合成事件 + CDP 真按键各发一次回车，第二次把生成停掉",
        "check": "回车只能发一次真实按键",
        "fix": "统一 `_press_enter_once`，不做合成事件回退",
        "auto": False,
        "sites": ["zhipu"],
    },
    {
        "code": "PAT-03",
        "test": "test_send_ok_when_only_placeholder_left",
        "name": "占位文本被当成残留",
        "symptom": "Slate/ProseMirror 把 placeholder 渲染成真实子节点，读 innerText 误判「没发出去」",
        "check": "输入框内是否存在 `[data-slate-placeholder]` / `[class*=placeholder]` 子节点",
        "fix": "读取前剔除占位子树；只剩占位即视为已清空",
        "auto": True,
        "sites": ["tongyi"],
    },
    {
        "code": "PAT-04",
        "name": "输入框被遮挡",
        "symptom": "输入框可见，但中心点被登录弹层/头部覆盖，点不到、写入被重置",
        "check": "输入框中心点 `elementFromPoint` 命中的是不是输入框本身或其子节点",
        "fix": "判定「可见 ≠ 可用」；需人工登录或关弹层后再验",
        "auto": True,
        "sites": ["yi"],
    },
    {
        "code": "PAT-05",
        "name": "编辑器拒写 textContent",
        "symptom": "contenteditable 忽略 `textContent`/`value` 写入，输入框看起来还是空的",
        "check": "写入后读回是否与待发文本一致",
        "fix": "改用 CDP `Input.insertText`，先 Ctrl+A 再输入",
        "auto": False,
        "sites": ["kimi"],
    },
    {
        "code": "PAT-06",
        "test": "test_send_ok_when_only_placeholder_left",
        "name": "发送键不是按钮",
        "symptom": "发送控件是 div/span，JS `.click()` 不触发",
        "check": "发送选择器命中的元素 tagName 是否为 BUTTON 或 role=button",
        "fix": "按坐标真实鼠标点击，再退回 JS 点击",
        "auto": True,
        "sites": ["kimi"],
    },
    {
        "code": "PAT-07",
        "name": "重连期误报失败",
        "symptom": "发送瞬间应用重连，输入框暂时消失，消息其实已送达",
        "check": "失败后隔几秒再看会话里是否已出现该问题",
        "fix": "不要立刻重发；按站点 note 记录「可能误报」",
        "auto": False,
        "sites": ["tiangong"],
    },
    {
        "code": "PAT-08",
        "name": "配额/会员墙重定向",
        "symptom": "发送后被跳到 /membership 或 pricing，实际没答",
        "check": "发送前后 URL 是否跑到 members*/pricing*/upgrade*",
        "fix": "判为不可用，置 paused，不当成发送失败重试",
        "auto": False,
        "sites": ["kimi"],
    },
    {
        "code": "PAT-09",
        "test": "test_archive_records_actual_site",
        "name": "回复选择器命中用户消息",
        "symptom": "收件把用户自己那条当成助手回复，归档里「答」其实是「问」",
        "check": "回复容器是否只匹配助手侧（`receive_message` 等）",
        "fix": "收紧到助手容器；禁止用通用的 `message_text_content` 兜底",
        "auto": False,
        "sites": ["doubao"],
    },
    {
        "code": "PAT-10",
        "name": "首页覆盖层输入框",
        "symptom": "页面上有两个 textarea，第一个是欢迎页/覆盖层的，填进去等于没填",
        "check": "textarea 数量 > 1 且首个宽高异常/不可见",
        "fix": "在站点解析配置里指定真输入框（如 `textarea.ant-input`）",
        "auto": True,
        "sites": ["xinghuo"],
    },
    {
        "code": "PAT-11",
        "name": "回复不在通用容器里",
        "symptom": "页面确实答了，但通用 reply 选择器一个都不命中，收件为空",
        "check": "reply 选择器命中数为 0，而页面正文明显有答案",
        "fix": "按站点补 reply（如秘塔的 markdown-body），不靠通用兜底",
        "auto": False,
        "sites": ["metaso"],
    },
    {
        "code": "PAT-12",
        "name": "落地页没有对话入口",
        "symptom": "站点域名打开的是产品介绍页，没有任何输入框，纳管后永远发不出去",
        "check": "页面无输入框且正文是功能介绍/下载引导",
        "fix": "先确认真正的对话 URL 再纳管；查不到就保持 standby，不写选择器",
        "auto": False,
        "sites": ["nami"],
    },
    {
        "code": "PAT-13",
        "name": "受控发送键的 disabled 是假信号（insertText+Enter 可真发）",
        "symptom": "文字进了 Slate 编辑区，但发送按钮 disabled=true；据此判定『发不出去』，页面其实已经收到内容",
        "check": "别用 disabled/aria-disabled 当发送成功判据。CDP Input.insertText 写入的是编辑器内部 state，按钮外观仍 disabled，但补一个 Input.dispatchKeyEvent(Enter, keyDown+keyUp) 就能真发。判据应为『页面上出现用户消息 + 回复块 + 已完成标记』",
        "fix": "正确发送序列：focus → Ctrl+A/Backspace 清空 → Input.insertText(文本) → 真实 Enter(CDP 键盘事件)。正确抓取：读全部 [data-markdown-content=true] 块（回复是流式的，会分正文/画图/补充多块），等『已完成 Ns』确认结束。注意页面可能自动切到新 conversation，计数器归零不等于失败，要直接读 DOM 核实。完整可复跑步骤见 docs/WebBuddy-操作方法.md。webbuddy(id 无 web- 前缀)亦属此模式，但不作 sites 引用以免触发 web-<site> 约定",
        "auto": False,
        "sites": ["yi"],
    },
]

DEFAULT_FILE = "patterns.json"


def _custom_path():
    return paths.data() / DEFAULT_FILE


def all_patterns() -> list:
    """内置 + 用户追加（`data/patterns.json`，按 code 覆盖同号模式）。"""
    out = [dict(p) for p in PATTERNS]
    p = _custom_path()
    if not p.is_file():
        return out
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    extra = raw.get("patterns") if isinstance(raw, dict) else raw
    if not isinstance(extra, list):
        return out
    by_code = {x["code"]: x for x in out}
    for item in extra:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        base = by_code.get(code, {"code": code})
        base.update({k: v for k, v in item.items() if k != "code"})
        base.setdefault("auto", False)
        base.setdefault("sites", [])
        by_code[code] = base
    return [by_code[k] for k in sorted(by_code)]


def by_code(code: str) -> dict:
    for p in all_patterns():
        if p["code"] == code:
            return p
    return {}


#: 只读体检脚本：一次取回输入框几何、遮挡、占位、发送键形态、登录层、多输入框
_JS_CHECK = r"""(() => {
  const ins = %s, snd = %s;
  const out = {href: location.href, found: [], send_tags: [],
               covered: [], placeholder_child: false,
               textareas: [], login_layer: false, multi_input: 0};
  const pick = (sels) => {
    for (const s of sels) {
      let el = null;
      try { el = document.querySelector(s); } catch (e) { el = null; }
      if (el) return [s, el];
    }
    return [null, null];
  };
  const [isel, iel] = pick(ins);
  out.input_sel = isel || '';
  if (iel) {
    const r = iel.getBoundingClientRect();
    const cx = Math.round(r.x + r.width / 2), cy = Math.round(r.y + r.height / 2);
    out.input_box = {x: Math.round(r.x), y: Math.round(r.y),
                     w: Math.round(r.width), h: Math.round(r.height)};
    try {
      const hit = document.elementFromPoint(cx, cy);
      if (hit && hit !== iel && !iel.contains(hit)) {
        out.covered.push(hit.tagName + '.' + (hit.className || '').toString().slice(0, 60));
      }
    } catch (e) {}
    try {
      out.placeholder_child = !!iel.querySelector(
        '[data-slate-placeholder],[class*="placeholder"],[class*="Placeholder"],[data-placeholder]');
    } catch (e) {}
  }
  for (const s of snd) {
    let els = [];
    try { els = [...document.querySelectorAll(s)]; } catch (e) { els = []; }
    for (const e of els.slice(0, 3)) {
      out.send_tags.push({sel: s, tag: e.tagName,
                          role: e.getAttribute('role') || '',
                          w: Math.round(e.getBoundingClientRect().width),
                          h: Math.round(e.getBoundingClientRect().height)});
    }
  }
  out.textareas = [...document.querySelectorAll('textarea')].map(e => {
    const r = e.getBoundingClientRect();
    return {w: Math.round(r.width), h: Math.round(r.height),
            vis: getComputedStyle(e).visibility,
            cls: (e.className || '').toString().slice(0, 50)};
  });
  out.multi_input = out.textareas.length;
  const txt = document.body.innerText || '';
  out.login_layer = /请登录|立即登录|扫码登录|发送验证码|登录后使用/.test(txt);
  return JSON.stringify(out);
})()"""


def dom_check(sess, site_id: str) -> list:
    """对当前页面做只读体检，返回风险列表（不点、不输入、不发送）。

    读不到页面不抛栈：返回单条 `warn`，说明体检没做成——「没查」不能当成「没问题」。
    """
    from . import parsers          # 延迟导入，避免循环
    sel = parsers.load(site_id)["selectors"]
    try:
        raw = sess.eval(_JS_CHECK % (json.dumps(sel["input"]), json.dumps(sel["send"])), 12)
        data = json.loads(raw) if raw else {}
    except Exception as exc:  # noqa: BLE001 - 体检失败要如实报
        return [{"code": "PAT-00", "name": "体检未完成", "level": "warn",
                 "why": "读不到页面：%s" % str(exc)[:120], "evidence": ""}]
    if not isinstance(data, dict) or not data.get("href"):
        return [{"code": "PAT-00", "name": "体检未完成", "level": "warn",
                 "why": "页面没有返回可读数据", "evidence": ""}]

    risks = []
    href = str(data.get("href") or "")
    if any(k in href.lower() for k in ("membership", "pricing", "upgrade", "quota")):
        risks.append({"code": "PAT-08", "name": by_code("PAT-08")["name"],
                      "level": "warn", "why": "当前已落在会员/配额页，不是对话页",
                      "evidence": href[:160]})
    if data.get("login_layer"):
        risks.append({"code": "PAT-04", "name": "疑似游客态/登录层",
                      "level": "warn", "why": "页面出现登录/验证码文案，可能盖住输入框",
                      "evidence": "请登录/验证码"})
    box = data.get("input_box") or {}
    if data.get("covered"):
        risks.append({"code": "PAT-04", "name": by_code("PAT-04")["name"],
                      "level": "warn",
                      "why": "输入框中心被其它元素盖住，点击/写入可能落空",
                      "evidence": " | ".join(data["covered"])[:160]})
    elif box and (box.get("w") or 0) <= 0:
        risks.append({"code": "PAT-04", "name": by_code("PAT-04")["name"],
                      "level": "warn", "why": "输入框尺寸为 0，视为不可用",
                      "evidence": json.dumps(box, ensure_ascii=False)})
    if data.get("placeholder_child"):
        risks.append({"code": "PAT-03", "name": by_code("PAT-03")["name"],
                      "level": "info",
                      "why": "占位是真实子节点，读取残留时会被误判；本产品已剔除",
                      "evidence": "data-slate-placeholder / class*=placeholder"})
    tas = data.get("textareas") or []
    if len(tas) > 1:
        first = tas[0] or {}
        if (first.get("w") or 0) <= 1 or first.get("vis") == "hidden":
            risks.append({"code": "PAT-10", "name": by_code("PAT-10")["name"],
                          "level": "warn",
                          "why": "页面有多个 textarea，首个是覆盖层/隐藏输入，需指定真输入框",
                          "evidence": json.dumps(tas[:3], ensure_ascii=False)[:160]})
    for t in data.get("send_tags") or []:
        if (t.get("w") or 0) <= 0:
            continue
        if t.get("tag") != "BUTTON" and (t.get("role") or "") != "button":
            risks.append({"code": "PAT-06", "name": by_code("PAT-06")["name"],
                          "level": "info",
                          "why": "发送控件不是 button，JS click 可能无效；本产品会按坐标点击",
                          "evidence": "%s → %s" % (t.get("sel"), t.get("tag"))})
            break
    return risks


def selfcheck() -> int:
    """离线自检：模式库完整性 + 合并覆盖 + 体检失败的诚实性。"""
    fails = []

    def ck(cond, name, extra=""):
        print(("  [PASS] " if cond else "  [FAIL] ") + name + (("：" + extra) if extra and not cond else ""))
        if not cond:
            fails.append(name)

    pats = all_patterns()
    codes = [p["code"] for p in pats]
    ck(len(pats) >= 10, "内置模式至少 10 条", str(len(pats)))
    ck(len(set(codes)) == len(codes), "模式 code 不重复")
    ck(all(p.get("name") and p.get("check") and p.get("fix") for p in pats),
       "每条模式都有 name/check/fix")
    ck(any(p.get("auto") for p in pats), "至少一条可自动体检")
    ck(by_code("PAT-03").get("name") == "占位文本被当成残留", "by_code 可取单条")

    class Dead:
        def eval(self, *a, **k):
            raise RuntimeError("页面不可达")

    r = dom_check(Dead(), "deepseek")
    ck(len(r) == 1 and r[0]["code"] == "PAT-00" and r[0]["level"] == "warn",
       "体检读不到页面 → 必须报 warn（不能当没问题）")

    class Guest:
        def eval(self, *a, **k):
            return json.dumps({"href": "https://x/membership/pricing",
                               "login_layer": True,
                               "input_box": {"x": 1, "y": 2, "w": 0, "h": 0},
                               "covered": ["DIV.g2-view-header"],
                               "placeholder_child": True,
                               "textareas": [{"w": 0, "h": 0, "vis": "hidden"}, {"w": 700, "h": 30, "vis": "visible"}],
                               "send_tags": [{"sel": "button", "tag": "DIV", "role": "", "w": 32, "h": 32}]})

    codes2 = {x["code"] for x in dom_check(Guest(), "deepseek")}
    ck({"PAT-08", "PAT-04", "PAT-03", "PAT-10", "PAT-06"} <= codes2,
       "坏页面能同时报出 5 类风险", ",".join(sorted(codes2)))
    print("模式库自检：%d 项，失败 %d 项" % (8, len(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(selfcheck())
