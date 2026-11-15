# -*- coding: utf-8 -*-
"""网页版通道 —— 用 CDP 接管浏览器里的网页版 AI 会话。

血缘：V1.0 `adminconsole.py` 的 `ds_*` / `chat_*` 组（约 1040 行，散落在 L888–L2060）。
提取时剥离了三样东西，保留了两样：

    剥离：项目根、卡四态、项目 profile 文件格式（这些不属于「通道」）
    保留：① 发件的三套兜底  ② 收件的「看起来写完没有 + 双档静默窗口」
          这两处是 2026-11-09 / 第 90 轮实测踩出来的，简化必然复发。

不可省的两条判断（写在这里，避免后人「优化」掉）：
    1. 发件只认一个事实：输入框是否清空。键盘事件在 DeepSeek 上曾完全失效，
       合成 KeyboardEvent 也在站点改版后失效，只有真实点击按钮才发得出去。
    2. 收件不能只数「连续不变秒数」。流式输出中途会停顿数秒，
       按固定 3 秒判稳定会把半截回答当结论（实测只拿到 35 字）。
       故按「代码块是否闭合 / 结尾是否停在标点」分 10s 与 4s 两档，再做二次确认。

对外动作（与 server 的 action 一一对应）：
    activate / bind_manual / unbind / send / send_wait / pull / full_pull
    / rebuild / to_artifact / health / send_many / send_many_status
"""

from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import paths, registry

#: 站点前缀（目前只有 DeepSeek 网页版；换站点改这里 + 三个选择器）
SITE = "deepseek"
HOME = "https://chat.deepseek.com/"
CHAT_URL = "https://chat.deepseek.com/a/chat/s/%s"

#: 收件默认预算（秒）。网页版没有完成信号，只能给窗口 + 如实回报 stable。
DEFAULT_WAIT = 150.0

_cdp_override = None


def set_cdp(mod) -> None:
    """测试注入点：替换 cdp 模块（离线测试用假会话，不碰浏览器）。"""
    global _cdp_override
    _cdp_override = mod


def cdp_mod():
    if _cdp_override is not None:
        return _cdp_override
    from . import cdp as real
    return real


# ── 页面侧脚本（原样搬自 V1.0，选择器随站点改版而变，勿凭直觉改写）──

_JS_FILL = r"""(txt => {
  let el = document.querySelector('textarea');
  if (el) {
    el.focus();
    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
    setter.call(el, txt);
    el.dispatchEvent(new Event('input', {bubbles: true}));
    return 'textarea';
  }
  el = document.querySelector('[contenteditable="true"]');
  if (!el) return 'no-el';
  el.focus();
  el.innerText = txt;
  el.dispatchEvent(new InputEvent('input', {bubbles: true}));
  return 'editable';
})(%s)"""

_JS_LAST = r"""(() => {
  // 只取「最后一条助手消息」，不滚动、不重排，用于轮询判定是否出现新回复。
  const vis = document.querySelectorAll('div.ds-virtual-list-visible-items');
  if (vis.length) {
    let last = '';
    for (const v of vis) {
      for (const e of Array.from(v.children)) {
        const t = (e.innerText || '').trim();
        if (t.length > 0 && e.querySelector('pre, [class*="markdown"]')) last = t;
      }
    }
    if (last) return last;
  }
  const els = document.querySelectorAll('[data-message-author-role="assistant"], div.ds-markdown');
  if (els.length) return (els[els.length - 1].innerText || '').trim();
  return '';
})()"""

_JS_LAST_MD = r"""(() => {
  // innerText 是「渲染后文本」，会丢 ## 标题与 ** 强调。这里把最后一条助手消息
  // 的 DOM 重新序列化成 Markdown：标题补 #、列表补 -、代码块还原 ```。
  const vis = document.querySelectorAll('div.ds-virtual-list-visible-items');
  let el = null;
  for (const v of vis) {
    for (const e of Array.from(v.children)) {
      if (e.querySelector('pre, [class*="markdown"]')) el = e;
    }
  }
  if (!el) {
    const els = document.querySelectorAll('[data-message-author-role="assistant"]');
    if (els.length) el = els[els.length - 1];
  }
  if (!el) return '';
  const out = [];
  const walk = (n) => {
    if (n.nodeType === 3) { out.push(n.textContent); return; }
    if (n.nodeType !== 1) return;
    const tag = n.tagName.toLowerCase();
    if (tag === 'pre') {
      out.push('\n```\n' + ((n.textContent || '').trim()) + '\n```\n'); return;
    }
    if (/^h[1-6]$/.test(tag)) {
      out.push('\n' + '#'.repeat(Number(tag[1])) + ' '
        + ((n.innerText || n.textContent || '').trim()) + '\n'); return;
    }
    if (tag === 'li') { out.push('\n- ' + ((n.innerText || n.textContent || '').trim())); return; }
    if (tag === 'br') { out.push('\n'); return; }
    if (tag === 'table') {
      const rows = Array.from(n.querySelectorAll('tr'));
      const cells = rows.map(r => Array.from(r.children).map(c =>
        ((c.innerText || '').trim().replace(/\s*\n\s*/g, ' ').replace(/\|/g, '\\|'))));
      const body = cells.filter(r => r.length);
      if (body.length) {
        out.push('\n| ' + body[0].join(' | ') + ' |\n');
        out.push('| ' + body[0].map(() => '---').join(' | ') + ' |\n');
        for (let i = 1; i < body.length; i++) out.push('| ' + body[i].join(' | ') + ' |\n');
        out.push('\n');
      }
      return;
    }
    for (const c of n.childNodes) walk(c);
    if (tag === 'p') out.push('\n');
  };
  walk(el);
  return out.join('').replace(/\n{3,}/g, '\n\n').trim();
})()"""

_JS_PULL = r"""(async () => {
  // DeepSeek 用虚拟滚动列表：DOM 里只保留视口内的消息，旧选择器一律抓不到。
  // 做法：滚动容器从头到尾走一遍，每段收集可见项，按文本去重拼回完整顺序，最后复原视口。
  const sc = document.querySelector('div.ds-virtual-list.ds-scroll-area');
  const vis = document.querySelectorAll('div.ds-virtual-list-visible-items');
  if (sc && vis.length) {
    const oldTop = sc.scrollTop;
    const seen = new Map();
    const H = sc.scrollHeight, C = sc.clientHeight;
    const maxTop = Math.max(0, H - C);
    const step = Math.max(180, Math.floor(C * 0.55));
    const pos = [];
    for (let y = 0; y <= maxTop; y += step) pos.push(y);
    if (pos[pos.length - 1] !== maxTop) pos.push(maxTop);
    for (const y of pos) {
      sc.scrollTop = y;
      await new Promise(r => setTimeout(r, 150));
      for (const v of document.querySelectorAll('div.ds-virtual-list-visible-items')) {
        for (const e of Array.from(v.children)) {
          const t = (e.innerText || '').trim();
          if (t.length < 2) continue;
          const role = e.querySelector('pre, [class*="markdown"]') ? 'assistant' : 'user';
          const key = t.slice(0, 120) + '|' + t.length;
          if (!seen.has(key)) seen.set(key, {role: role, text: t});
        }
      }
    }
    sc.scrollTop = oldTop;
    const items = Array.from(seen.values()).slice(-120);
    if (items.length) {
      return JSON.stringify({mode: 'virtual', selector: 'ds-virtual-list', items: items});
    }
  }
  const sels = ['[data-message-author-role]', 'div.ds-markdown',
                '[class*="message-content"]', 'div[class*="message"]'];
  for (const sel of sels) {
    const els = Array.from(document.querySelectorAll(sel))
      .filter(e => ((e.innerText || '').trim().length > 10));
    if (els.length) {
      const items = els.slice(-60).map(e => ({
        role: (e.getAttribute('data-message-author-role') || ''),
        text: (e.innerText || '').trim()
      }));
      return JSON.stringify({mode: 'structured', selector: sel, items: items});
    }
  }
  return JSON.stringify({mode: 'raw', selector: 'body',
    items: [{role: '', text: (document.body.innerText || '').slice(0, 40000)}]});
})()"""

_JS_HEALTH = r"""(() => {
  return JSON.stringify({
    md: document.querySelectorAll('[class*="markdown"]').length,
    pre: document.querySelectorAll('pre').length,
    body: (document.body.innerText || '').length,
    ta: document.querySelectorAll('textarea').length
  });
})()"""

_JS_SENDING = r"""(() => {
  // 「生成中」残留态：发送按钮转圈且禁用。空输入框时按钮也会 disabled，
  // 所以必须同时要求 spin 图标，否则会把正常空闲误判成卡死。
  const b = document.querySelector('div.ds-button--primary.ds-button--circle');
  if (!b) return false;
  const spin = !!b.querySelector('[data-icon="spin"]');
  return spin && String(b.className).includes('disabled');
})()"""


# ── 回执清洗（网页版专属 UI 噪声）────────────────────────

_CHROME_INLINE = re.compile(
    r"^(?:(?:python|py|markdown|md|text|plaintext|json|bash|sh|yaml|js|javascript|html|css)"
    r"\s*)?复制\s*下载$", re.I)

_AI_TAIL = re.compile(
    r"\s*本(?:回答|内容|文)由\s*AI\s*生成[，,、]?\s*(?:内容)?仅供参考[，,]?\s*请?仔细甄别[。.]?\s*$",
    re.M)

_OPEN_TAIL = "（(：:，,、-—/「『【[《“\"'`"


def clean_reply(text: str) -> str:
    """去掉代码块工具栏与 AI 免责声明。对 API 通道幂等。"""
    raw = _AI_TAIL.sub("", str(text or ""))
    lines = raw.splitlines()
    out = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        prv = lines[i - 1].strip() if i > 0 else ""
        if s in ("复制", "下载"):
            continue
        if s in ("markdown", "Markdown", "text", "plaintext") and nxt == "复制":
            continue
        if s in ("markdown", "Markdown", "text", "plaintext") and prv == "下载":
            continue
        if _CHROME_INLINE.match(s):
            continue
        out.append(ln)
    return "\n".join(out).strip()


def looks_open(text: str) -> bool:
    """看起来还没写完：代码块未闭合，或结尾停在括号/冒号/逗号等。

    已闭合的代码块（结尾是 ```）不能因为最后字符是反引号就被判成「没写完」——
    V1.0 原实现有这个边界问题，这里显式剥掉结尾围栏再判。
    """
    t = (text or "").rstrip()
    if not t:
        return True
    if t.count("```") % 2 == 1:
        return True
    s = t[:-3].rstrip() if t.endswith("```") else t
    if not s:
        return False
    return s[-1] in _OPEN_TAIL


def chat_id_of(href: str) -> str:
    m = re.search(r"/chat/s/([A-Za-z0-9_-]+)", str(href or ""))
    return m.group(1) if m else ""


# ── 连接层 ───────────────────────────────────────────────

def _port() -> int:
    return paths.cdp_port()


def require_browser() -> None:
    mod = cdp_mod()
    if not mod.port_open(_port(), 0.8):
        raise ValueError(
            "CDP %d 没开。先启动带 --remote-debugging-port=%d 的浏览器并登录 %s，再试。"
            % (_port(), _port(), SITE))


def session_for(chat_id: str):
    """连到某个会话的标签页；没开就按 chat_id 补开一个（只读导航，不发消息）。

    V1.0 曾因「找不到标签页直接报错」让用户以为关联失效，这是主要卡点；
    这里保留自动补开，但补开失败必须给出可执行的原因。
    """
    mod = cdp_mod()
    require_browser()
    if not chat_id:
        raise ValueError("没有 chat_id，无法定位会话")
    try:
        return mod.Session(_port(), match=chat_id, timeout=10)
    except Exception:  # noqa: BLE001 - 没开就补开
        pass
    try:
        mod.new_tab(_port(), CHAT_URL % chat_id, timeout=10)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("打不开该会话的标签页（chat_id=%s）：%s" % (chat_id, exc))
    deadline = time.time() + 12
    while time.time() < deadline:
        time.sleep(1.0)
        try:
            return mod.Session(_port(), match=chat_id, timeout=6)
        except Exception:  # noqa: BLE001 - 页面还在加载
            continue
    raise ValueError("会话标签页已打开但连不上（chat_id=%s）：确认浏览器已登录 %s" % (chat_id, SITE))


def new_home_session():
    """开一个干净的首页标签页：不动用户当前正在看的那个对话。"""
    mod = cdp_mod()
    require_browser()
    try:
        tab = mod.new_tab(_port(), HOME, timeout=8)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("无法新开标签页：%s" % exc)
    ws = str((tab or {}).get("webSocketDebuggerUrl") or "")
    if not ws:
        time.sleep(1.5)
        try:
            pages = [t for t in mod.list_targets(_port(), 3)
                     if t.get("type") == "page" and SITE in (t.get("url") or "")
                     and t.get("webSocketDebuggerUrl")]
            ws = pages[-1]["webSocketDebuggerUrl"] if pages else ""
        except Exception:  # noqa: BLE001
            ws = ""
    if not ws:
        raise ValueError("新标签页没拿到调试地址：确认浏览器以 --remote-debugging-port=%d 启动" % _port())
    return mod.Session(_port(), ws_url=ws, timeout=12)


def _wait_chat_id(sess, timeout: float = 25.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            cid = chat_id_of(str(sess.eval("location.href", 5) or ""))
        except Exception:  # noqa: BLE001
            cid = ""
        if cid:
            return cid
        time.sleep(1.0)
    return ""


def _last_reply_text(sess) -> str:
    """优先 DOM→Markdown 序列化（保留标题/列表/代码块），失败再退回 innerText。"""
    for js, to in ((_JS_LAST_MD, 12), (_JS_LAST, 8)):
        try:
            t = clean_reply(sess.eval(js, to) or "")
            if t:
                return t
        except Exception:  # noqa: BLE001 - 换下一个读法
            continue
    return ""


def wait_reply(sess, before: str = "", timeout: float = DEFAULT_WAIT,
               poll: float = 1.0, stable_need: int = 2,
               quiet_open: float = 10.0, quiet_closed: float = 4.0,
               confirm: float = 1.2, no_progress_after: float = 60.0) -> dict:
    """等网页版回复稳定；超时如实返回 stable=False，不假装拿到结论。"""
    t0 = time.time()
    prev, quiet = "", 0.0
    deadline = t0 + max(1.0, min(float(timeout), 300.0))
    while time.time() < deadline:
        cur = _last_reply_text(sess)
        if cur and cur != before:
            if cur == prev:
                quiet += poll
                need = quiet_open if looks_open(cur) else quiet_closed
                enough = (quiet / max(poll, 0.01)) >= stable_need
                if quiet >= need and enough:
                    if confirm > 0:
                        time.sleep(confirm)
                        again = _last_reply_text(sess)
                        if again and again != cur:
                            prev, quiet = again, 0.0
                            continue
                    return {"reply": cur, "stable": True, "waited": round(time.time() - t0, 1)}
            else:
                prev, quiet = cur, 0.0
        elif not prev and (time.time() - t0) >= no_progress_after:
            return {"reply": "", "stable": False, "no_progress": True,
                    "waited": round(time.time() - t0, 1)}
        time.sleep(poll)
    return {"reply": prev, "stable": False, "waited": round(time.time() - t0, 1)}


# ── 落盘 ─────────────────────────────────────────────────

def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _slug(text: str, limit: int = 48) -> str:
    s = re.sub(r"[\\/:*?\"<>|\s]+", "-", str(text or "").strip())
    return (re.sub(r"-+", "-", s).strip("-") or "untitled")[:limit]


def archive(agent_id: str, question: str, reply: str, chat_id: str, waited: float,
            stable: bool) -> str:
    """一轮问答落 data/sessions/<agent>-<时间>.md，返回相对路径。"""
    paths.ensure()
    rel = Path("sessions") / ("%s-%s.md" % (agent_id, _stamp()))
    full = paths.data() / rel
    head = ("---\nschema: agentdesk-session/1\nagent: %s\nsite: %s\nchat_id: %s\n"
            "asked_at: %s\nwaited: %s\nstable: %s\n---\n\n"
            % (agent_id, SITE, chat_id, registry.now(), waited, str(bool(stable)).lower()))
    body = "## 问\n\n%s\n\n## 答（未经评审，不是结论）\n\n%s\n" % (question.strip(), reply.strip())
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(head + body, encoding="utf-8", newline="\n")
    return str(rel).replace("\\", "/")


def to_artifact(agent_id: str, title: str = "", text: str = "", dry: bool = True) -> dict:
    """把已回收的回复落成产物文件。默认 dry：只报路径与预览，不写盘。"""
    ch = registry.get_channel(agent_id)
    body = (text or ch.get("last_reply") or "").strip()
    if not body:
        raise ValueError("执行体 %s 还没有可用回复：先 send_wait 或在页面上问一句" % agent_id)
    name = title.strip() or ("%s·%s产出" % (agent_id, registry.role_name(ch.get("role_key") or "")))
    rel = Path("artifacts") / ("%s-%s.md" % (_slug(name), _stamp()))
    content = ("---\nschema: agentdesk-artifact/1\nagent: %s\nsource: %s\nchat_id: %s\n"
               "generated_at: %s\nreviewed: false\n---\n\n"
               "> 由执行体「%s」的网页版回复生成，**未经评审，不是结论**；引用前请自行核对。\n\n%s\n"
               % (agent_id, SITE, ch.get("chat_id") or "", registry.now(),
                  registry.role_name(ch.get("role_key") or agent_id), body))
    if dry:
        return {"ok": True, "mode": "dry", "path": str(rel).replace("\\", "/"),
                "chars": len(body), "preview": content[:1200]}
    paths.ensure()
    full = paths.data() / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    if full.exists():
        raise ValueError("目标已存在：%s" % rel)
    full.write_text(content, encoding="utf-8", newline="\n")
    return {"ok": True, "mode": "written", "path": str(rel).replace("\\", "/"), "chars": len(body)}


# ── 对外动作 ─────────────────────────────────────────────

def activate(agent_id: str, prompt: str = "", role_key: str = "", dry: bool = False,
             wait: float = 0) -> dict:
    """新开一个网页版会话并回绑 chat_id。

    这是唯一会往网页发消息的动作（dry=True 只返回开场白）。已绑定直接短路，不重复建会话。
    """
    agent = registry.get_agent(agent_id)
    ch = registry.get_channel(agent_id)
    if ch.get("chat_id") and ch.get("mode") == "web-real" and not dry:
        return {"ok": True, "mode": "already", "id": agent_id, "chat_id": ch["chat_id"],
                "note": "已绑定网页版会话；要重建请用 rebuild"}
    rk = role_key or agent.get("role_key") or "gm"
    opener = prompt.strip() or (
        "你是 AgentDesk 接管的执行体「%s」（角色：%s）。\n"
        "回答要求：具体、可执行；不声称跑过任何东西；不确定就说不确定。\n"
        "请回复一句「已就绪」并复述你理解的职责。"
        % (agent.get("name") or agent_id, registry.role_name(rk)))
    if dry:
        return {"ok": True, "mode": "dry", "id": agent_id, "role_key": rk,
                "opener": opener, "chars": len(opener)}

    sess = new_home_session()
    try:
        filled = sess.eval(_JS_FILL % json.dumps(opener, ensure_ascii=False), 20)
        if filled == "no-el":
            raise ValueError("首页找不到输入框（可能被登录页拦住，先在浏览器里登录）")
        press = sess.press_enter(expect=opener)
        if press == "stuck":
            raise ValueError("开场白填进去了但没发出去（输入框仍留着原文）")
        cid = _wait_chat_id(sess, 25)
        if not cid:
            raise ValueError("消息发出了但没拿到 chat_id：确认页面已跳转到 /a/chat/s/…")
        got = {"reply": "", "stable": False, "waited": 0.0}
        if wait:
            got = wait_reply(sess, timeout=wait)
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass

    row = registry.bind(agent_id, site=SITE, mode="web-real", chat_id=cid,
                        url=CHAT_URL % cid, title=agent.get("name") or agent_id,
                        role_key=rk, prompt=opener, activated=True,
                        last_reply=got.get("reply") or "")
    return {"ok": True, "mode": "active", "id": agent_id, "chat_id": cid,
            "role_key": rk, "press": press, "chars": len(opener),
            "reply": (got.get("reply") or "")[:1200], "stable": got.get("stable"),
            "waited": got.get("waited"), "bound_at": row.get("bound_at")}


def bind_manual(agent_id: str, chat_id: str, url: str = "", title: str = "",
                role_key: str = "", prompt: str = "") -> dict:
    """人已有会话时手工挂接：只写绑定，不碰浏览器。"""
    registry.get_agent(agent_id)
    cid = chat_id_of(chat_id) or str(chat_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", cid):
        raise ValueError("chat_id 形态不对（应为 /a/chat/s/ 后面那段）")
    return {"ok": True, "channel": registry.bind(
        agent_id, site=SITE, mode="web-real", chat_id=cid,
        url=url or (CHAT_URL % cid), title=title or agent_id,
        role_key=role_key, prompt=prompt, activated=True)}


def unbind(agent_id: str) -> dict:
    return registry.unbind(agent_id)


def send(agent_id: str, text: str) -> dict:
    """往已绑定会话发一条消息（真发）。返回 fill / press 两个事实。"""
    body = str(text or "").strip()
    if not body:
        raise ValueError("没有内容要发")
    ch = registry.get_channel(agent_id)
    if not ch.get("chat_id"):
        raise ValueError("执行体 %s 还没绑定会话：先 activate 或 bind_manual" % agent_id)
    sess = session_for(ch["chat_id"])
    try:
        filled = sess.eval(_JS_FILL % json.dumps(body, ensure_ascii=False), 20)
        if filled == "no-el":
            raise ValueError("页面上找不到输入框（可能没进对话页）")
        press = sess.press_enter(expect=body)
        if press == "stuck":
            raise ValueError("消息填进去了但没发出去（点发送按钮后原文仍在输入框）")
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    registry.touch(agent_id, last_question=body[:500])
    return {"ok": True, "id": agent_id, "chat_id": ch["chat_id"],
            "filled": filled, "press": press,
            "note": "已发送；回复请用 send_wait（同步取）或 pull（只读拉全文）"}


def send_wait(agent_id: str, text: str, wait: float = DEFAULT_WAIT) -> dict:
    """发一条并等回复落盘。网页版没有完成信号，stable=False 必须如实回报。"""
    body = str(text or "").strip()
    if not body:
        raise ValueError("没有内容要发")
    ch = registry.get_channel(agent_id)
    if not ch.get("chat_id"):
        raise ValueError("执行体 %s 还没绑定会话" % agent_id)
    sess = session_for(ch["chat_id"])
    t0 = time.time()
    try:
        before = _last_reply_text(sess)
        filled = sess.eval(_JS_FILL % json.dumps(body, ensure_ascii=False), 20)
        if filled == "no-el":
            raise ValueError("页面上找不到输入框（可能没进对话页）")
        press = sess.press_enter(expect=body)
        if press == "stuck":
            raise ValueError("消息填进去了但没发出去")
        got = wait_reply(sess, before=before, timeout=wait)
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    reply = got.get("reply") or ""
    rel = ""
    if reply:
        rel = archive(agent_id, body, reply, ch["chat_id"], got.get("waited") or 0,
                      bool(got.get("stable")))
        registry.touch(agent_id, last_reply=reply[:4000])
    return {"ok": True, "id": agent_id, "chat_id": ch["chat_id"], "filled": filled,
            "press": press, "reply": reply[:20000], "chars": len(reply),
            "stable": bool(got.get("stable")), "waited": got.get("waited"),
            "no_progress": bool(got.get("no_progress")), "archived": rel,
            "elapsed": round(time.time() - t0, 1)}


def pull(agent_id: str, limit: int = 20000) -> dict:
    """只读拉取会话全文（会滚动采样，不改用户视口，不发任何消息）。"""
    ch = registry.get_channel(agent_id)
    if not ch.get("chat_id"):
        raise ValueError("执行体 %s 还没绑定会话" % agent_id)
    sess = session_for(ch["chat_id"])
    try:
        raw = sess.eval(_JS_PULL, 25)
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        data = json.loads(raw) if raw else {"items": []}
    except ValueError:
        data = {"mode": "raw", "items": [{"role": "", "text": str(raw or "")}]}
    items = [x for x in (data.get("items") or []) if str(x.get("text") or "").strip()]
    parts = []
    for it in items:
        role = str(it.get("role") or "")
        tag = "用户" if role == "user" else ("助手" if role else "")
        parts.append(("## %s\n" % tag if tag else "") + str(it["text"]))
    text = "\n\n".join(parts).strip()
    return {"ok": True, "id": agent_id, "chat_id": ch["chat_id"],
            "mode": data.get("mode", ""), "count": len(items),
            "chars": len(text), "text": text[:limit]}


def rebuild(agent_id: str) -> dict:
    """会话失联后重建：新开一个会话、发同一个开场白、回绑。旧 chat_id 进 prev_chat。"""
    ch = registry.get_channel(agent_id)
    old = ch.get("chat_id") or ""
    prompt = ch.get("prompt") or ""
    res = activate(agent_id, prompt=prompt or "", role_key=ch.get("role_key") or "",
                   dry=False, wait=0)
    if old:
        registry.bind(agent_id, prev_chat=old)
    res["prev_chat"] = old
    return res


def health(agent_id: str) -> dict:
    """页面健康度：有没有输入框、有没有消息体。判不出就明说，不编造 online。"""
    ch = registry.get_channel(agent_id)
    if not ch.get("chat_id"):
        return {"ok": False, "id": agent_id, "why": "未绑定"}
    try:
        sess = session_for(ch["chat_id"])
    except ValueError as exc:
        registry.touch(agent_id, health={"state": "unreachable", "at": registry.now(),
                                         "why": str(exc)[:160]})
        return {"ok": False, "id": agent_id, "why": str(exc)[:200]}
    try:
        raw = sess.eval(_JS_HEALTH, 10)
        sending = bool(sess.eval(_JS_SENDING, 8))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "id": agent_id, "why": str(exc)[:200]}
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        h = json.loads(raw or "{}")
    except ValueError:
        h = {}
    ok = bool(h.get("ta") or h.get("md") or h.get("pre"))
    row = {"ok": ok, "id": agent_id, "chat_id": ch["chat_id"], "page": h,
           "sending": sending, "at": registry.now()}
    registry.touch(agent_id, health={"state": "ok" if ok else "unknown",
                                     "at": row["at"], "page": h, "sending": sending})
    return row


# ── 批量派发（后台跑，页面轮询）──────────────────────────

_MANY = {"running": False, "total": 0, "done": 0, "items": [], "question": "",
         "ids": [], "started_at": "", "finished_at": "", "error": ""}
_MANY_LOCK = threading.Lock()


def send_many(ids: list, text: str, wait: float = DEFAULT_WAIT, dry: bool = False) -> dict:
    """并行问多个已绑定执行体同一个问题（最多 3 并发）。"""
    body = str(text or "").strip()
    if not body:
        raise ValueError("没有问题要问")
    if len(body) > 4000:
        raise ValueError("问题过长（<= 4000 字符）")
    if isinstance(ids, str):
        ids = [x.strip() for x in ids.split(",") if x.strip()]
    bound = registry.bound_ids("web-real")
    want = list(dict.fromkeys([x for x in (ids or bound) if x in bound]))[:5]
    if not want:
        raise ValueError("没有已绑定网页版会话的执行体可问：先 activate")
    if dry:
        return {"ok": True, "mode": "dry", "ids": want,
                "note": "会并行真发到这些执行体，并把回复各自落盘"}
    with _MANY_LOCK:
        if _MANY["running"]:
            raise ValueError("已有一批并行提问在跑：等它完成再看结果")
        _MANY.update({"running": True, "total": len(want), "done": 0, "items": [],
                      "question": body[:500], "ids": want, "error": "",
                      "started_at": registry.now(), "finished_at": ""})

    def one(aid):
        try:
            r = send_wait(aid, body, wait=wait)
            return {"agent": aid, "ok": True, "chars": r["chars"], "stable": r["stable"],
                    "waited": r["waited"], "archived": r["archived"],
                    "reply": (r["reply"] or "")[:4000]}
        except Exception as exc:  # noqa: BLE001 - 单个失败不拖垮整批
            return {"agent": aid, "ok": False, "why": str(exc)[:300]}

    def runner():
        try:
            with ThreadPoolExecutor(max_workers=min(3, max(1, len(want)))) as ex:
                for r in ex.map(one, want):
                    with _MANY_LOCK:
                        _MANY["items"].append(r)
                        _MANY["done"] += 1
        except Exception as exc:  # noqa: BLE001
            with _MANY_LOCK:
                _MANY["error"] = str(exc)[:300]
        with _MANY_LOCK:
            _MANY["running"] = False
            _MANY["finished_at"] = registry.now()

    threading.Thread(target=runner, daemon=True).start()
    return {"ok": True, "mode": "started", "ids": want, "total": len(want)}


def send_many_status() -> dict:
    with _MANY_LOCK:
        st = json.loads(json.dumps(_MANY, ensure_ascii=False))
    st["ok"] = True
    return st
