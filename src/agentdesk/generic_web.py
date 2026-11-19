# -*- coding: utf-8 -*-
"""通用网页版通道 —— 用 `parsers` 里的 9 类选择器驱动非 DeepSeek 站点。

与 pro5 `adapters/generic.py` 同源思路，但只保留 AgentDesk 需要的四件事：
    open_site / send / wait_reply / last_reply / busy

诚实边界：
    · 选择器未在真实站点逐个实测前，只算「可尝试」，不算「已验证」。
    · 发送成功的唯一事实是「输入框清空」；清不空就报 stuck，不假装成功。
    · 收件只取最后一条助手消息；通用站点没有统一的消息结构，不做整段重建。
"""
from __future__ import annotations

import json
import time
from urllib.parse import urlparse

from . import catalog, cdp, parsers, paths

DEFAULT_WAIT = 150.0


def site_meta(site_id: str) -> dict:
    meta = catalog.get(site_id)
    if not meta:
        raise ValueError("未知站点：%s" % site_id)
    if not meta.get("url"):
        raise ValueError("站点 %s 没有 URL，无法打开" % site_id)
    return meta


def _host(site_id: str) -> str:
    return urlparse(site_meta(site_id)["url"]).netloc.replace("www.", "")


def open_site(site_id: str, port: int = 0, open_if_missing: bool = True,
              timeout: float = 20.0):
    """返回该站点页面的 CDP 会话；没开就补开一个标签页（只导航，不发消息）。"""
    port = port or paths.cdp_port()
    if not cdp.port_open(port):
        raise ValueError("CDP %d 没开：先启动带 --remote-debugging-port=%d 的浏览器"
                         % (port, port))
    host = _host(site_id)
    try:
        return cdp.Session(port, match=host, timeout=8)
    except Exception:  # noqa: BLE001 - 没开就补开
        if not open_if_missing:
            raise ValueError("站点 %s 的页面未打开" % site_id)
    try:
        cdp.new_tab(port, site_meta(site_id)["url"], timeout=8)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("打开 %s 失败：%s" % (site_id, str(exc)[:120]))
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.8)
        try:
            return cdp.Session(port, match=host, timeout=6)
        except Exception:  # noqa: BLE001
            continue
    raise ValueError("站点 %s 标签页已开但连不上（检查是否被登录页拦住）" % site_id)


#: 编辑器占位文本的标记：它们不是「用户输入」，读残留时必须剔除，
#: 否则「placeholder 还在」会被误判成「消息没发出去」。
_PH_SEL = ('[data-slate-placeholder],[class*="placeholder"],[class*="Placeholder"],'
           '[data-placeholder]')

_JS_INPUT = r"""(() => {
  const ins = %s, phSel = %s;
  let el = null;
  for (const s of ins) {
    try { el = document.querySelector(s); } catch (e) { el = null; }
    if (el) break;
  }
  if (!el) return null;
  if (el.value != null) return JSON.stringify({t: el.value || '', p: ''});
  let txt = el.innerText || '';
  let marks = [];
  try { marks = [...el.querySelectorAll(phSel)]; } catch (e) { marks = []; }
  if (marks.length) {
    const box = el.cloneNode(true);
    try {
      [...box.querySelectorAll(phSel)].forEach(n => n.remove());
    } catch (e) {}
    txt = box.innerText || box.textContent || '';
  }
  const ph = el.getAttribute('placeholder')
             || el.getAttribute('data-placeholder') || '';
  return JSON.stringify({t: txt || '', p: ph || ''});
})()"""


def _clean_input_text(txt: str, placeholder: str = "") -> str:
    """输入框残留文本清洗：去掉零宽 BOM 与「只剩 placeholder」的假残留。

    Slate/ProseMirror 这类编辑器把 placeholder 渲染成真实子节点，
    直接读 innerText 会读成「用户还没发出去的内容」，
    从而把「已发出」误判成 stuck。JS 侧已剔除占位子树，这里是第二道兜底。
    """
    t = (txt or "").replace("\ufeff", "").strip()
    ph = (placeholder or "").strip()
    if ph and t == ph:
        return ""
    return t

_JS_LAST = r"""(() => {
  const sels = %s;
  const isThought = (n) => !!(n.closest && n.closest(
    '[class*="think"],[class*="Think"],[class*="reason"],[class*="Reason"]'));
  let el = null;
  for (const s of sels) {
    let els = [];
    try { els = [...document.querySelectorAll(s)]; } catch (e) { els = []; }
    els = els.filter(n => !isThought(n));
    if (els.length) { el = els[els.length - 1]; break; }
  }
  if (!el) return '';
  const codes = [...el.querySelectorAll('pre code')];
  const pre = codes.length ? codes : [...el.querySelectorAll('pre')];
  if (pre.length) {
    return pre.map(c => {
      const m = (c.className || '').match(/language-([\w-]+)/);
      return '```' + (m ? m[1] : '') + '\n' + (c.innerText || c.textContent || '') + '\n```';
    }).join('\n\n');
  }
  return ((el.innerText || '').trim() || (el.textContent || '').trim());
})()"""

_JS_BUSY = r"""(() => {
  const sels = %s;
  for (const s of sels) {
    try { if (document.querySelector(s)) return true; } catch (e) {}
  }
  return false;
})()"""


def _selectors(site_id: str) -> dict:
    return parsers.load(site_id)["selectors"]


def _press_enter_once(sess) -> bool:
    """只发一次真实回车（不做合成事件）：避免第二次回车把生成停掉。"""
    try:
        sess.call("Input.dispatchKeyEvent", {
            "type": "keyDown", "key": "Enter", "code": "Enter",
            "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
            "text": "\r", "unmodifiedText": "\r"})
        sess.call("Input.dispatchKeyEvent", {
            "type": "keyUp", "key": "Enter", "code": "Enter",
            "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
        return True
    except Exception:  # noqa: BLE001
        return False


_JS_FOCUS = r"""(() => {
  const ins = %s;
  let el = null;
  for (const s of ins) {
    try { el = document.querySelector(s); } catch (e) { el = null; }
    if (el) break;
  }
  if (!el) return 'no-input';
  el.focus();
  if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
    const proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, '');
  } else {
    el.innerText = '';
  }
  return 'ok';
})()"""

_JS_SET = r"""(() => {
  const ins = %s, text = %s;
  let el = null;
  for (const s of ins) {
    try { el = document.querySelector(s); } catch (e) { el = null; }
    if (el) break;
  }
  if (!el) return 'no-input';
  el.focus();
  if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
    const proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, text);
  } else {
    el.innerText = text;
  }
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return 'ok';
})()"""

_JS_CLICK_SEND = r"""(() => {
  const snd = %s;
  for (const s of snd) {
    let b = null;
    try { b = document.querySelector(s); } catch (e) { b = null; }
    if (b) { b.click(); return 'clicked'; }
  }
  return 'no-btn';
})()"""


def _input_left(sess, ins: list) -> str:
    raw = sess.eval(_JS_INPUT % (json.dumps(ins), json.dumps(_PH_SEL)), 8)
    txt, ph = raw, ""
    if isinstance(raw, str) and raw.strip().startswith("{"):
        try:
            d = json.loads(raw)
        except ValueError:
            d = None
        if isinstance(d, dict):
            txt, ph = d.get("t") or "", d.get("p") or ""
    return _clean_input_text(str(txt or ""), str(ph or ""))


def _select_all(sess) -> None:
    """聚焦后全选，让 insertText 覆盖旧内容（React 编辑器不认 innerText=''）。"""
    try:
        sess.call("Input.dispatchKeyEvent", {
            "type": "keyDown", "key": "a", "code": "KeyA", "modifiers": 2,
            "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65})
        sess.call("Input.dispatchKeyEvent", {
            "type": "keyUp", "key": "a", "code": "KeyA", "modifiers": 2,
            "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65})
    except Exception:  # noqa: BLE001 - 假会话/旧浏览器没有按键通道
        pass


def _click_send(sess, snd: list) -> bool:
    """优先真实鼠标点击（JS .click() 对 div 发送键常无效），再退回 JS 点击。"""
    for s in snd:
        try:
            raw = sess.eval(r"""(() => {
              const e = document.querySelector(%s);
              if (!e) return '';
              const r = e.getBoundingClientRect();
              return JSON.stringify({x: r.x + r.width / 2, y: r.y + r.height / 2,
                                     w: r.width, h: r.height});
            })()""" % json.dumps(s), 6)
        except Exception:  # noqa: BLE001
            raw = ""
        if raw:
            try:
                box = json.loads(raw)
            except ValueError:
                box = {}
            if box.get("w", 0) > 0 and box.get("h", 0) > 0:
                try:
                    sess.click_at(box["x"], box["y"])
                    return True
                except Exception:  # noqa: BLE001
                    pass
        try:
            if sess.eval(_JS_CLICK_SEND % json.dumps([s]), 6) == "clicked":
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def send(sess, site_id: str, text: str, settle: float = 0.8) -> dict:
    """填字并尝试发送；成功判据有两条：字真的进去了、发出后输入框清空。

    现代站点（Kimi 等）的 contenteditable 会丢弃 textContent 写入，所以先用
    CDP `Input.insertText` 真实输入；失败才退回 JS 写值。空输入框直接判失败，
    避免「本来就没字 → 回车 → 输入框仍空 → 误判成功」。
    """
    sel = _selectors(site_id)
    ins, snd = sel["input"], sel["send"]
    if sess.eval(_JS_FOCUS % json.dumps(ins), 10) == "no-input":
        return {"ok": False, "why": "按当前解析配置找不到输入框", "via": ""}
    _select_all(sess)
    inserted = False
    try:
        sess.call("Input.insertText", {"text": text})
        inserted = True
    except Exception:  # noqa: BLE001 - 老版本/假会话没有 insertText
        inserted = False
    left = _input_left(sess, ins)
    if not (left or "").strip():
        # insertText 没进去（或编辑器不认），退回 JS 写值
        try:
            sess.eval(_JS_SET % (json.dumps(ins), json.dumps(text, ensure_ascii=False)), 10)
        except Exception:  # noqa: BLE001
            pass
        left = _input_left(sess, ins)
    if not (left or "").strip():
        return {"ok": False, "why": "填字失败：输入框仍为空（编辑器不接受写入）",
                "via": "", "insert_text": inserted}
    if text.strip() not in (left or ""):
        return {"ok": False, "why": "填字不完整：输入框内容与待发文本不一致",
                "via": "", "left": (left or "")[:80]}

    # 先点发送键
    clicked = _click_send(sess, snd)
    time.sleep(max(0.3, settle))
    left = _input_left(sess, ins)
    if not left.strip():
        return {"ok": True, "via": "button" if clicked else "enter", "left": "",
                "insert_text": inserted}
    # 再试一次真实回车。先重新聚焦输入框：上面 _click_send 点了「发送」按钮，
    # 对 WorkBuddy 这类按钮真 disabled 的站点，点击会让 Slate 编辑器失焦，
    # 此时 Enter 发给了失焦元素 → 消息留在输入框 → 误判 stuck（2026-11-19 实测）。
    # note 记载「disabled 是假信号：insertText 写内部 state + 真实 Enter 可真发」，
    # 所以聚焦 + Enter 才是这条路径真正有效的发送方式。
    sess.eval(_JS_FOCUS % json.dumps(ins), 6)
    if _press_enter_once(sess):
        time.sleep(max(0.5, settle))
        left = _input_left(sess, ins)
        if not left.strip():
            return {"ok": True, "via": "enter", "left": "", "insert_text": inserted}
    # 最后再点一次发送键
    if clicked or _click_send(sess, snd):
        time.sleep(max(0.5, settle))
        left = _input_left(sess, ins)
        if not left.strip():
            return {"ok": True, "via": "button-retry", "left": "",
                    "insert_text": inserted}
    return {"ok": False, "why": "消息填进去了但没发出去（输入框仍有原文）",
            "via": "", "left": (left or "")[:60], "insert_text": inserted}


def last_reply(sess, site_id: str) -> str:
    sel = _selectors(site_id)
    try:
        return str(sess.eval(_JS_LAST % json.dumps(sel["reply"]), 10) or "").strip()
    except Exception:  # noqa: BLE001 - 读不到就当空，不抛栈
        return ""


def busy(sess, site_id: str) -> bool:
    sel = _selectors(site_id)
    try:
        return bool(sess.eval(_JS_BUSY % json.dumps(sel["busy"]), 6))
    except Exception:  # noqa: BLE001
        return False


def wait_reply(sess, site_id: str, before: str = "", timeout: float = DEFAULT_WAIT,
               poll: float = 1.0, stable_need: int = 2) -> dict:
    """等最后一条回复出现并稳定；超时如实 stable=false。"""
    t0 = time.time()
    deadline = t0 + max(1.0, min(float(timeout), 300.0))
    last, stable = "", 0
    while time.time() < deadline:
        if busy(sess, site_id):
            stable = 0
            time.sleep(poll)
            continue
        cur = last_reply(sess, site_id)
        if cur and cur != before:
            if cur == last:
                stable += 1
            else:
                last, stable = cur, 0
            if stable >= stable_need:
                return {"reply": last, "stable": True,
                        "waited": round(time.time() - t0, 1)}
        time.sleep(poll)
    return {"reply": last, "stable": False, "waited": round(time.time() - t0, 1)}


def health(sess, site_id: str) -> dict:
    """页面健康：输入框在不在、回复容器命中多少、是否生成中。只读。"""
    sel = _selectors(site_id)
    out = {"input": False, "input_sel": "", "reply": 0, "busy": False}
    for s in sel["input"]:
        try:
            if sess.eval("!!document.querySelector(%s)" % json.dumps(s), 5):
                out["input"], out["input_sel"] = True, s
                break
        except Exception:  # noqa: BLE001
            continue
    for s in sel["reply"]:
        try:
            n = int(sess.eval("document.querySelectorAll(%s).length" % json.dumps(s), 5) or 0)
        except Exception:  # noqa: BLE001
            n = 0
        out["reply"] = max(out["reply"], n)
    out["busy"] = busy(sess, site_id)
    return out
