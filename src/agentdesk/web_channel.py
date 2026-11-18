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
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import catalog, evidence, generic_web, paths, patterns, registry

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


def site_of(agent_id: str) -> str:
    """执行体所属站点：通道绑定优先，其次名册，最后 DeepSeek。"""
    ch = registry.get_channel(agent_id)
    if ch.get("site"):
        return str(ch["site"])
    try:
        return str(registry.get_agent(agent_id).get("site") or SITE)
    except ValueError:
        return SITE


def _require_supported(agent_id: str, action: str = "该动作") -> str:
    """返回站点 id；站点不在目录里才拒绝。DeepSeek 与通用站点走不同实现。"""
    s = site_of(agent_id)
    if s != SITE and not catalog.get(s):
        raise ValueError("站点 %s 不在站点目录里，%s不可用" % (s, action))
    return s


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


_JS_CHATS = r"""(() => {
  const re = /\/a\/chat\/s\/([\w-]+)/;
  const seen = new Set(), out = [];
  document.querySelectorAll('a[href*="/a/chat/s/"]').forEach(a => {
    const m = (a.getAttribute('href') || '').match(re);
    if (!m) return;
    const id = m[1];
    if (seen.has(id)) return;
    const title = (a.innerText || '').trim().split('\n')[0];
    if (!title) return;
    seen.add(id);
    out.push({id: id, title: title});
  });
  return JSON.stringify(out);
})()"""


def list_chats(limit: int = 200) -> dict:
    """只读列出当前站点侧栏会话（DeepSeek）。虚拟列表只渲染可视项，数量可能少于实际。"""
    mod = cdp_mod()
    require_browser()
    try:
        sess = mod.Session(_port(), match="deepseek.com", timeout=8)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "why": "没有可用的 DeepSeek 页面：%s" % exc, "items": []}
    try:
        raw = sess.eval(_JS_CHATS, 8)
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        items = json.loads(raw or "[]")
    except ValueError:
        return {"ok": False, "why": "会话列表解析失败", "items": []}
    return {"ok": True, "site": SITE, "count": len(items),
            "items": items[:max(1, int(limit))],
            "note": "只读；侧栏虚拟列表只渲染可视项"}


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
            % (agent_id, site_of(agent_id), chat_id, registry.now(), waited,
               str(bool(stable)).lower()))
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

def _activate_generic(agent, agent_id: str, opener: str, rk: str,
                      site: str, wait: float) -> dict:
    """非 DeepSeek：打开站点 → 通用填字/发送 → 按站点绑定（chat_id=site）。"""
    sess = generic_web.open_site(site, _port())
    try:
        before = generic_web.last_reply(sess, site)
        r = generic_web.send(sess, site, opener)
        if not r.get("ok"):
            raise ValueError(r.get("why") or "通用通道开场白发送失败")
        got = (generic_web.wait_reply(sess, site, before=before, timeout=wait)
               if wait else {"reply": "", "stable": False, "waited": 0})
        href = str(sess.eval("location.href", 5) or "")
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    cid = site
    row = registry.bind(agent_id, site=site, mode="web-real", chat_id=cid,
                        url=href, title=agent.get("name") or agent_id,
                        role_key=rk, prompt=opener, activated=True,
                        last_reply=got.get("reply") or "")
    return {"ok": True, "mode": "active-generic", "id": agent_id, "chat_id": cid,
            "site": site, "role_key": rk, "press": r.get("via"),
            "chars": len(opener), "reply": (got.get("reply") or "")[:1200],
            "stable": got.get("stable"), "waited": got.get("waited"),
            "bound_at": row.get("bound_at"),
            "note": "通用站点按站点绑定（chat_id=site）；收件只取最后一条"}


def _ensure_generic_ready(agent, agent_id: str, site: str, ch: dict) -> dict:
    """已绑定的通用站点：确认页面还活着；关了就补开，才算真正「启动就绪」。

    这里不重建会话、不改 chat_id——绑定没坏，坏的只是标签页被人关掉了。
    曾经的实现只看 chat_id 就短路返回 already，页面关了也谎报「已绑定」，
    用户点「激活」什么都没发生（2026-11-17 WebBuddy 实测）。故必须先探测页面。

    返回 mode：already（页面在）/ restarted（补开成功）/ unreachable / not-ready。
    """
    try:
        sess = generic_web.open_site(site, _port(), open_if_missing=False)
    except Exception:  # noqa: BLE001 - 页面没开，下面补开
        sess = None
    restarted = sess is None
    if restarted:
        try:
            sess = generic_web.open_site(site, _port(), open_if_missing=True)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "mode": "unreachable", "id": agent_id, "site": site,
                    "why": "标签页已关闭且重开失败：%s；确认浏览器以 --remote-debugging-port=%d 启动"
                           % (str(exc)[:160], _port())}
    # 补开的标签页 CDP 会话连上时 React 往往还没渲染出输入框（实测 WebBuddy 约需 3 秒）。
    # 只探一次会误报 not-ready；给一个短轮询，命中即退，首次就命中则零等待（测试即此路径）。
    h = {}
    try:
        deadline = time.time() + (8.0 if restarted else 0.0)
        while True:
            h = generic_web.health(sess, site)
            if h.get("input") or time.time() >= deadline:
                break
            time.sleep(0.5)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "mode": "not-ready", "id": agent_id, "site": site,
                "why": "页面健康检查失败：%s" % str(exc)[:160]}
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    name = agent.get("name") or agent_id
    if not h.get("input"):
        return {"ok": False, "mode": "not-ready", "id": agent_id, "site": site,
                "page": h,
                "why": "%s 页面打开了却找不到输入框：登录态可能失效，请先在浏览器里登录" % name}
    if restarted:
        return {"ok": True, "mode": "restarted", "id": agent_id, "chat_id": ch["chat_id"],
                "site": site, "page": h,
                "note": "%s 的标签页曾关闭，已自动重开；现在就绪，可直接发消息" % name}
    return {"ok": True, "mode": "already", "id": agent_id, "chat_id": ch["chat_id"],
            "site": site, "page": h,
            "note": "%s 已在岗且页面就绪，可直接发消息" % name}


def activate(agent_id: str, prompt: str = "", role_key: str = "", dry: bool = False,
             wait: float = 0) -> dict:
    """新开一个网页版会话并回绑 chat_id。

    这是唯一会往网页发消息的动作（dry=True 只返回开场白）。已绑定直接短路，不重复建会话。
    """
    agent = registry.get_agent(agent_id)
    site = _require_supported(agent_id, "激活")
    ch = registry.get_channel(agent_id)
    if ch.get("chat_id") and ch.get("mode") == "web-real" and not dry:
        if site != SITE:
            # 通用站点：已绑定也要确认页面还在，关了就补开（标签页会被人关掉）。
            return _ensure_generic_ready(agent, agent_id, site, ch)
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
                "site": site, "opener": opener, "chars": len(opener)}
    if site != SITE:
        return _activate_generic(agent, agent_id, opener, rk, site, wait)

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
    site = _require_supported(agent_id, "手工绑定")
    cid = chat_id_of(chat_id) or str(chat_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", cid):
        raise ValueError("chat_id 形态不对（应为 /a/chat/s/ 后面那段）")
    return {"ok": True, "channel": registry.bind(
        agent_id, site=site, mode="web-real", chat_id=cid,
        url=url or (CHAT_URL % cid if site == SITE else ""),
        title=title or agent_id,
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
    site = _require_supported(agent_id, "发送")
    if site != SITE:
        sess = generic_web.open_site(site, _port())
        try:
            r = generic_web.send(sess, site, body)
        finally:
            try:
                sess.close()
            except Exception:  # noqa: BLE001
                pass
        if not r.get("ok"):
            raise ValueError(r.get("why") or "通用通道发送失败")
        registry.touch(agent_id, last_question=body[:500])
        return {"ok": True, "id": agent_id, "chat_id": ch["chat_id"],
                "filled": "generic", "press": r.get("via") or "ok",
                "note": "通用通道已发送；回复请用 send_wait（同步取）或 pull（只读取最后一条）"}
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
    site = _require_supported(agent_id, "发送")
    if site != SITE:
        sess = generic_web.open_site(site, _port())
        t0 = time.time()
        try:
            before = generic_web.last_reply(sess, site)
            r = generic_web.send(sess, site, body)
            if not r.get("ok"):
                raise ValueError(r.get("why") or "通用通道发送失败")
            got = generic_web.wait_reply(sess, site, before=before, timeout=wait)
        finally:
            try:
                sess.close()
            except Exception:  # noqa: BLE001
                pass
        reply = got.get("reply") or ""
        rel = ""
        if reply:
            rel = archive(agent_id, body, reply, ch["chat_id"],
                          got.get("waited") or 0, bool(got.get("stable")))
            registry.touch(agent_id, last_reply=reply[:4000])
        return {"ok": True, "id": agent_id, "chat_id": ch["chat_id"],
                "filled": "generic", "press": "ok", "reply": reply[:20000],
                "chars": len(reply), "stable": bool(got.get("stable")),
                "waited": got.get("waited"), "archived": rel,
                "elapsed": round(time.time() - t0, 1),
                "note": "通用通道：只取最后一条助手消息，不重建整段会话"}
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
    site = _require_supported(agent_id, "拉取")
    if site != SITE:
        sess = generic_web.open_site(site, open_if_missing=False)
        try:
            reply = generic_web.last_reply(sess, site)
            href = str(sess.eval("location.href", 5) or "")
        finally:
            try:
                sess.close()
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "id": agent_id, "chat_id": ch["chat_id"],
                "mode": "generic-last", "count": 1 if reply else 0,
                "chars": len(reply), "text": reply[:limit], "href": href,
                "note": "通用通道只取最后一条助手消息；需要整段请用站点自身导出"}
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
    site = site_of(agent_id)
    if site != SITE:
        try:
            sess = generic_web.open_site(site, open_if_missing=False)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "id": agent_id, "why": str(exc)[:200]}
        try:
            h = generic_web.health(sess, site)
        finally:
            try:
                sess.close()
            except Exception:  # noqa: BLE001
                pass
        ok = bool(h.get("input"))
        row = {"ok": ok, "id": agent_id, "chat_id": ch.get("chat_id") or "",
               "site": site, "page": h, "sending": bool(h.get("busy")),
               "at": registry.now()}
        registry.touch(agent_id, health={"state": "ok" if ok else "unknown",
                                         "at": row["at"], "page": h,
                                         "sending": row["sending"]})
        return row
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


# ── 只读预检（不发消息、不建会话、不改页面）──────────────────
def _ev(agent_id: str, kind: str, ok: bool, locator: str = "", quote: str = "",
        note: str = "", site: str = "") -> dict:
    """留证旁路：写证据失败不能拖垮主流程（证据是记录，不是前置条件）。"""
    try:
        return evidence.add(agent_id, kind, ok, locator=locator, quote=quote,
                            note=note, site=site)
    except Exception:  # noqa: BLE001
        return {}


def _wait_ready(sess, timeout: float = 6.0) -> bool:
    """等页面 `readyState=complete` 再判。

    2026-11-17 实测：连查 4 个 DeepSeek 会话时，前几个标签页还在装载，
    DOM 读不到输入框，于是把「页面没准备好」误判成「待核」并写进了证据链。
    预检必须等就绪——**误判成失败比漏判更贵**，它会污染反例库。
    """
    deadline = time.time() + max(0.5, timeout)
    while time.time() < deadline:
        try:
            if sess.eval("document.readyState === 'complete'", 4):
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.4)
    return False


def probe_agent(agent_id: str) -> dict:
    """预检一个执行体：绑定 / 页面可达 / 登录态 / 输入框 / 是否生成中。

    与 health() 的区别：health 只回答「页面元素在不在」，本函数回答
    「现在能不能发」——复用 sites.assess 的口径，识别游客态、落地页、
    非对话页，避免把「有输入框」误判成「可发送」。
    """
    ch = registry.get_channel(agent_id)
    at = registry.now()
    base = {"id": agent_id, "at": at, "mode": "read-only"}
    site = site_of(agent_id)
    if site != SITE:
        try:
            sess = generic_web.open_site(site, open_if_missing=False)
        except Exception as exc:  # noqa: BLE001
            return dict(base, ok=False, chat_id=ch.get("chat_id", ""),
                        verdict="未打开", input=False, login_btn=False,
                        sending=False, page={}, risks=[], why=str(exc)[:200])
        try:
            h = generic_web.health(sess, site)
            from . import sites
            dom = json.loads(sess.eval(sites._PROBE_JS, 8) or "{}")
            risks = patterns.dom_check(sess, site)
        finally:
            try:
                sess.close()
            except Exception:  # noqa: BLE001
                pass
        judged = sites.assess({"url": generic_web.site_meta(site)["url"]}, dom)
        ok = bool(h.get("input")) and not h.get("busy")
        why = judged["why"] or ("生成中：等这一轮结束再发" if h.get("busy") else "")
        row = dict(base, ok=ok, chat_id=ch.get("chat_id") or "",
                   verdict=judged["verdict"],
                   input=bool(h.get("input")), login_btn=judged["login_btn"],
                   sending=bool(h.get("busy")), page=h, href=dom.get("href", ""),
                   why=why, site=site, risks=risks)
        registry.touch(agent_id, health={"state": "ok" if ok else judged["verdict"],
                                         "at": at, "page": h,
                                         "sending": row["sending"], "why": why[:160]})
        _ev(agent_id, "preflight", ok, locator=str(dom.get("href") or ""),
            quote=(judged["verdict"] + ("；" + why if why else "")), site=site,
            note="风险 %d 项：%s" % (len(risks), ",".join(r["code"] for r in risks))
                 if risks else "无风险")
        return row
    if not ch.get("chat_id"):
        return dict(base, ok=False, chat_id="", verdict="未绑定", input=False,
                    login_btn=False, sending=False, page={}, risks=[],
                    why="先 activate 或 bind_manual")
    try:
        sess = session_for(ch["chat_id"])
    except Exception as exc:  # noqa: BLE001 - 浏览器没起要给出可读原因
        return dict(base, ok=False, chat_id=ch["chat_id"], verdict="页面不可达",
                    input=False, login_btn=False, sending=False, page={}, risks=[],
                    why=str(exc)[:200])
    try:
        from . import sites          # 延迟导入：避免 web_channel ↔ sites 循环
        _wait_ready(sess)
        dom = json.loads(sess.eval(sites._PROBE_JS, 10) or "{}")
        page = json.loads(sess.eval(_JS_HEALTH, 10) or "{}")
        sending = bool(sess.eval(_JS_SENDING, 8))
        if not dom.get("hasInput") and not sending:
            # 首屏可能还没画完：给一次二次确认，避免把「没画完」判成「不可用」
            time.sleep(1.5)
            dom = json.loads(sess.eval(sites._PROBE_JS, 10) or "{}")
            page = json.loads(sess.eval(_JS_HEALTH, 10) or "{}")
    except Exception as exc:  # noqa: BLE001
        return dict(base, ok=False, chat_id=ch["chat_id"], verdict="探测失败",
                    input=False, login_btn=False, sending=False, page={}, risks=[],
                    why=str(exc)[:200])
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    # 入口锚点固定用站点首页：绑定里存的是会话 URL，拿它当 entry 会把
    # 「已在对话页」误判成「落地页」。
    judged = sites.assess({"url": HOME}, dom)
    ok = judged["verdict"] == "可用" and not sending
    why = judged["why"] or ("生成中：等这一轮结束再发" if sending else "")
    row = dict(base, ok=ok, chat_id=ch["chat_id"], verdict=judged["verdict"],
               input=judged["input"], login_btn=judged["login_btn"],
               sending=sending, why=why, page=page, href=dom.get("href", ""),
               risks=[])
    registry.touch(agent_id, health={"state": "ok" if ok else judged["verdict"],
                                     "at": at, "page": page, "sending": sending,
                                     "why": why[:160]})
    _ev(agent_id, "preflight", ok, locator=str(dom.get("href") or ""),
        quote=judged["verdict"] + ("；" + why if why else ""), site=site,
        note="DeepSeek 走专用实现，不做通用体检")
    return row


def preflight(ids: list = None) -> dict:
    """批量前置预检：只读探测，不发任何消息。返回可发/被挡两份清单。"""
    bound = registry.bound_ids("web-real")
    if isinstance(ids, str):
        ids = [x.strip() for x in ids.split(",") if x.strip()]
    want = [x for x in dict.fromkeys(ids or bound) if x in bound]
    rows = [probe_agent(i) for i in want]
    ready = [r["id"] for r in rows if r["ok"]]
    blocked = [{"id": r["id"], "verdict": r["verdict"], "why": r.get("why", "")}
               for r in rows if not r["ok"]]
    return {"ok": bool(rows) and not blocked, "mode": "read-only",
            "total": len(rows), "ready": len(ready), "ready_ids": ready,
            "blocked": blocked, "items": rows, "at": registry.now(),
            "note": "只读探测：不发送、不建会话、不改页面" if rows
                    else "没有已绑定的网页版执行体：先 activate"}



# ── 批量派发（后台跑，页面轮询）──────────────────────────

_MANY = {"running": False, "requested": 0, "total": 0, "done": 0, "items": [],
         "skipped": [], "question": "", "ids": [], "started_at": "", "finished_at": "",
         "error": "", "batch_id": "", "preflight": {}}
_MANY_LOCK = threading.Lock()
MANY_MAX_WORKERS = 3
MANY_RETRY_DELAY = 1.0     # 秒；仅瞬时错误重试，业务错误（无输入框等）不重试


def _many_file(name: str = "latest.json") -> Path:
    return paths.many_dir() / name


def _batch_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _many_save(st: dict, final: bool = False) -> None:
    """批次状态落盘：latest.json 恒为最近一批；final 时另存一份历史。"""
    d = paths.many_dir()
    d.mkdir(parents=True, exist_ok=True)
    payload = dict(st)
    payload["saved_at"] = registry.now()
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    tmp = d / ".latest.tmp"
    tmp.write_text(body, encoding="utf-8")
    os.replace(str(tmp), str(d / "latest.json"))
    if final and st.get("batch_id"):
        (d / ("%s.json" % st["batch_id"])).write_text(body, encoding="utf-8")


def _many_load() -> dict:
    try:
        return json.loads(_many_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _transient(exc: Exception) -> bool:
    """只有连接/超时类错误值得重试；「找不到输入框」重试一百次也没用。"""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    return type(exc).__name__ in ("CDPError", "WebSocketError")


def send_many(ids: list, text: str, wait: float = DEFAULT_WAIT, dry: bool = False,
              preflight_first: bool = True, retries: int = 1) -> dict:
    """并行问多个已绑定执行体同一个问题。

    2026-11-16 增强：① 默认先做只读预检，游客态/不可达的跳过并记原因；
    ② 瞬时错误重试（默认 1 次，退避）；③ 批次状态落盘，服务重启仍可查。
    """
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
                "preflight": preflight_first, "retries": retries,
                "note": "会并行真发到这些执行体，并把回复各自落盘"}

    ready, skipped, pf = list(want), [], {}
    if preflight_first:
        pf = preflight(want)
        ready, skipped = list(pf["ready_ids"]), list(pf["blocked"])
        if not ready:
            why = "；".join("%s=%s" % (b["id"], b["verdict"]) for b in skipped[:5])
            raise ValueError("预检未通过，没有可发的执行体：%s" % why)

    with _MANY_LOCK:
        if _MANY["running"]:
            raise ValueError("已有一批并行提问在跑：等它完成再看结果")
        _MANY.update({"running": True, "requested": len(want), "total": len(ready),
                      "done": 0, "items": [], "skipped": skipped,
                      "question": body[:500], "ids": ready, "error": "",
                      "started_at": registry.now(), "finished_at": "",
                      "batch_id": _batch_id(), "preflight": pf})
        _many_save(_MANY)

    def one(aid):
        attempts, last = 0, None
        while attempts <= max(0, int(retries)):
            attempts += 1
            try:
                r = send_wait(aid, body, wait=wait)
                return {"agent": aid, "ok": True, "chars": r["chars"],
                        "stable": r["stable"], "waited": r["waited"],
                        "archived": r["archived"],
                        "reply": (r["reply"] or "")[:4000], "attempts": attempts}
            except Exception as exc:  # noqa: BLE001 - 单个失败不拖垮整批
                last = exc
                if attempts <= max(0, int(retries)) and _transient(exc):
                    time.sleep(MANY_RETRY_DELAY * attempts)
                    continue
                break
        return {"agent": aid, "ok": False, "why": str(last)[:300],
                "attempts": attempts,
                "transient": bool(last and _transient(last))}

    def runner():
        try:
            with ThreadPoolExecutor(max_workers=min(MANY_MAX_WORKERS,
                                                    max(1, len(ready)))) as ex:
                for r in ex.map(one, ready):
                    with _MANY_LOCK:
                        _MANY["items"].append(r)
                        _MANY["done"] += 1
                        _many_save(_MANY)
        except Exception as exc:  # noqa: BLE001
            with _MANY_LOCK:
                _MANY["error"] = str(exc)[:300]
        with _MANY_LOCK:
            _MANY["running"] = False
            _MANY["finished_at"] = registry.now()
            _many_save(_MANY, final=True)

    threading.Thread(target=runner, daemon=True).start()
    return {"ok": True, "mode": "started", "ids": ready, "total": len(ready),
            "requested": len(want), "skipped": skipped}


def send_many_status() -> dict:
    """当前批次；内存空时回落读盘（服务重启/页面刷新后仍能看到上一批）。"""
    with _MANY_LOCK:
        st = json.loads(json.dumps(_MANY, ensure_ascii=False))
    if not st.get("started_at"):
        disk = _many_load()
        if disk:
            disk["ok"] = True
            disk["source"] = "disk"
            return disk
    st["ok"] = True
    return st


def many_history(limit: int = 20) -> dict:
    """历史批次（落盘文件，按时间倒序）。"""
    files = sorted(paths.many_dir().glob("20*.json"), reverse=True)[:max(1, int(limit))]
    rows = []
    for f in files:
        try:
            rows.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return {"ok": True, "count": len(rows), "items": rows}

