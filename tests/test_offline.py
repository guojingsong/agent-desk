# -*- coding: utf-8 -*-
"""全离线测试：不连浏览器、不联网、不读真实凭据。

浏览器侧用假 CDP 模块注入（`web_channel.set_cdp`），只验证「接线与落盘」是否正确；
页面选择器是否还对得上真实站点，必须在有登录态的真浏览器里验，不在本文件职责内。
"""

from __future__ import annotations

import io
import json
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agentdesk import (api_channel, catalog, evidence, lifecycle, mcp_server,  # noqa: E402
                      parsers, paths, patterns, registry, state, ui, web_channel)
from agentdesk import server as srv  # noqa: E402


# ── 夹具 ─────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """每个用例一个临时根：不碰用户真实 data/。"""
    monkeypatch.setenv(paths.ENV_ROOT, str(tmp_path))
    paths.ensure()
    with web_channel._MANY_LOCK:               # 批次状态是模块级，用例间必须隔离
        web_channel._MANY.update({
            "running": False, "requested": 0, "total": 0, "done": 0,
            "items": [], "skipped": [], "question": "", "ids": [],
            "started_at": "", "finished_at": "", "error": "",
            "batch_id": "", "preflight": {}})
    FakeSession.instances = []
    FakeSession.login_btn = False
    registry.save_agent({"id": "dev-1", "name": "开发一号", "role_key": "dev",
                         "model": "deepseek-chat", "capabilities": ["code"],
                         "note": "只改 data/work 内的文件"})
    yield tmp_path


class FakeSession:
    """假 CDP 会话：按脚本特征分派，模拟网页版页面的几个关键读取。"""

    url = "https://chat.deepseek.com/a/chat/s/fakechat123456"
    reply = "结论：按计划推进。\n\n```py\nprint(1)\n```"
    login_btn = False          # 预检用：True 模拟游客态
    instances = []

    def __init__(self, port=9222, ws_url="", timeout=8.0, match=""):
        self.port, self.match, self.closed = port, match, False
        self.filled = ""
        self.value = ""
        self.pressed = 0
        FakeSession.instances.append(self)

    def eval(self, expr, timeout=0):
        e = str(expr)
        if "const ins" in e and "el.focus()" in e and "text =" not in e:  # 通用聚焦+清空
            self.value = ""
            return "ok"
        if "const ins" in e and "text =" in e and "innerText = text" in e:
            import re as _re
            m = _re.search(r'text = ("(?:[^"\\]|\\.)*")', e)
            self.value = json.loads(m.group(1)) if m else ""
            return "ok"
        if "const snd" in e and "return 'clicked'" in e:        # 通用点发送
            self.pressed += 1
            self.value = ""
            return "clicked"
        if "const ins" in e and "el.value != null" in e:        # 通用读输入框
            return self.value
        if "isThought" in e:                                    # 通用最后一条回复
            return self.reply
        if "return true" in e and "querySelector(s)" in e:      # 通用 busy
            return False
        if 'a[href*="/a/chat/s/"]' in e and "seen" in e:      # 会话列表
            return json.dumps([{"id": "fakechat123456", "title": "测试会话"}])
        if "const cfg" in e and "querySelectorAll(s)" in e:    # 解析探测
            return json.dumps({"href": self.url, "groups": {
                "input": [{"sel": "textarea", "n": 1, "sample": ""}],
                "reply": [{"sel": "div.x", "n": 0, "sample": ""}]}})
        if "loginBtn" in e:                                    # 只读预检（先于 href 判定）
            return json.dumps({"href": self.url, "hasInput": True,
                               "loginBtn": bool(self.login_btn),
                               "hints": [""]})
        if "location.href" in e:
            return self.url
        if "setItem" in e or "localStorage" in e:
            return ""
        if "setter.call" in e or "innerText = txt" in e:      # 填表
            self.filled = e
            return "textarea"
        if "loginBtn" in e:                                    # 只读预检
            return json.dumps({"href": self.url, "hasInput": True,
                               "loginBtn": bool(self.login_btn),
                               "hints": [""]})
        if "walk(el)" in e:                                    # DOM→Markdown
            return self.reply
        if "ds-virtual-list-visible-items" in e and "last" in e:
            return self.reply
        if "scrollHeight" in e:                                # 全量拉取
            return json.dumps({"mode": "virtual", "items": [
                {"role": "user", "text": "第一问"}, {"role": "assistant", "text": self.reply}]})
        if "body:" in e:                                       # 健康
            return json.dumps({"md": 3, "pre": 1, "body": 900, "ta": 1})
        if "spin" in e:
            return False
        if e.strip().startswith("!!document.querySelector("):   # 通用健康：输入框
            return True
        if "querySelectorAll(" in e and ".length" in e:         # 通用健康：回复数
            return 1
        return ""

    def press_enter(self, selector="", expect=""):
        self.pressed += 1
        return "ok"

    def close(self):
        self.closed = True


def fake_cdp(open_port=True):
    mod = types.SimpleNamespace()
    mod.port_open = lambda port, timeout=0.8: open_port
    mod.new_tab = lambda port, url, timeout=5.0: {"webSocketDebuggerUrl": "ws://127.0.0.1:9222/x"}
    mod.list_targets = lambda port, timeout=3.0: [
        {"type": "page", "url": "https://chat.deepseek.com/",
         "webSocketDebuggerUrl": "ws://127.0.0.1:9222/x"}]
    mod.Session = FakeSession
    return mod


# ── 名册与绑定 ───────────────────────────────────────────

def test_agent_roundtrip(env):
    got = registry.load_agents()
    assert [a["id"] for a in got] == ["dev-1"]
    assert got[0]["capabilities"] == ["code"]
    registry.save_agent({"id": "qa-2", "name": "测试二号", "role_key": "qa"})
    assert {a["id"] for a in registry.load_agents()} == {"dev-1", "qa-2"}


def test_agent_id_rejects_path(env):
    with pytest.raises(ValueError):
        registry.save_agent({"id": "../../etc/passwd"})


def test_bind_and_unbind_keep_roster(env):
    registry.bind("dev-1", chat_id="abcdef123456", mode="web-real", role_key="dev")
    assert registry.get_channel("dev-1")["chat_id"] == "abcdef123456"
    assert registry.bound_ids("web-real") == ["dev-1"]
    registry.unbind("dev-1")
    assert registry.get_channel("dev-1") == {}
    assert len(registry.load_agents()) == 1


def test_unbind_missing_raises(env):
    with pytest.raises(ValueError):
        registry.unbind("nobody")


# ── 回执处理 ─────────────────────────────────────────────

def test_clean_reply_strips_ui_noise():
    dirty = "正文\nmarkdown\n复制\npython复制下载\n```\ncode\n```\n本回答由 AI 生成，内容仅供参考，请仔细甄别"
    clean = web_channel.clean_reply(dirty)
    assert "正文" in clean and "复制" not in clean and "AI 生成" not in clean


def test_looks_open_cases():
    assert web_channel.looks_open("半句（")
    assert web_channel.looks_open("```py\nx=1")
    assert not web_channel.looks_open("完成了。")
    assert not web_channel.looks_open("```py\nx=1\n```")


def test_chat_id_of():
    assert web_channel.chat_id_of("https://chat.deepseek.com/a/chat/s/abc-123_XY") == "abc-123_XY"
    assert web_channel.chat_id_of("https://chat.deepseek.com/") == ""


# ── 投影与页面 ───────────────────────────────────────────

def test_state_shape(env):
    st = state.build(probe=False)
    assert {"product", "agents", "channels", "counts", "browser"} <= set(st)
    assert st["counts"]["agents"] == 1
    assert st["browser"]["probed"] is False


def test_cockpit_aggregation(env):
    """异常优先驾驶舱的派生字段：按 id 合并、bad 优先、stale 不漏、ps/gv 是合法页签。"""
    assert "ps" in state.TABS                       # 解析页曾在 TABS 里漏掉
    assert "gv" in state.TABS                       # 治理页签
    st = state.build(probe=False)
    assert "attention" in st and "counts_active" in st
    assert "stale" in st["evidence_counts"]
    # 夹具里 dev-1 未绑定 → 至少一条待处理，且同一 id 只出现一次
    ids = [a["id"] for a in st["attention"]]
    assert len(ids) == len(set(ids)), "待处理项按 id 去重，不能重复刷屏"
    for a in st["attention"]:
        assert {"id", "name", "why", "level"} <= set(a)
        assert a["level"] in ("bad", "warn")
        assert a["why"].strip()


def test_cockpit_level_bad_wins_and_dedup(env):
    """同一个执行体既未绑定又证据失败 → 合并成一行、级别取 bad、原因都保留。"""
    registry.save_agent({"id": "dev-1", "name": "开发一号", "role_key": "dev",
                         "status": "paused"})
    evidence.add("dev-1", "send", False, note="最近一次真发失败")
    att = {a["id"]: a for a in state.build(probe=False)["attention"]}
    row = att.get("dev-1")
    assert row is not None
    assert row["level"] == "bad", "bad 优先级高于 warn"
    assert "未绑定" in row["why"] and "paused" in row["why"], "多个原因都要保留"


def test_cockpit_external_not_false_alarm(env):
    """负向对照：external（马维斯/WorkBuddy）本就不走网页/API 通道，
    不能报「未绑定通道」制造假警报——这是「异常优先」变「噪声优先」的回归。"""
    registry.save_agent({"id": "wb-1", "name": "WorkBuddy 分身", "role_key": "gm",
                         "kind": "external", "status": "active"})
    att = {a["id"]: a for a in state.build(probe=False)["attention"]}
    assert "wb-1" not in att, "external 未绑定不是异常，不该进待处理清单"


def test_cockpit_external_still_reports_real_issues(env):
    """正向对照：external 若有真实异常（paused / 证据失败）仍必须报——
    排除的是「未绑定」这一条，不是把 external 整体豁免。"""
    registry.save_agent({"id": "mvs-1", "name": "马维斯分身", "role_key": "gm",
                         "kind": "external", "status": "paused"})
    att = {a["id"]: a for a in state.build(probe=False)["attention"]}
    row = att.get("mvs-1")
    assert row is not None and row["level"] == "warn"
    assert "未绑定" not in row["why"], "external 的异常原因里不该再出现未绑定通道"
    assert "paused" in row["why"]


def test_ui_embeds_token_and_state(env):
    html = ui.render(state.build(probe=False), token="tk-abc")
    assert "tk-abc" in html and "__TOKEN__" not in html and "__STATE__" not in html
    assert "adminconsole" not in html


# ── 网页版通道（假 CDP）──────────────────────────────────

def test_activate_requires_browser(env, monkeypatch):
    web_channel.set_cdp(fake_cdp(open_port=False))
    try:
        with pytest.raises(ValueError, match="CDP"):
            web_channel.activate("dev-1")
    finally:
        web_channel.set_cdp(None)


def test_activate_binds_chat_id(env):
    web_channel.set_cdp(fake_cdp())
    try:
        r = web_channel.activate("dev-1", prompt="请就绪")
        assert r["mode"] == "active" and r["chat_id"] == "fakechat123456"
        ch = registry.get_channel("dev-1")
        assert ch["chat_id"] == "fakechat123456" and ch["mode"] == "web-real"
        # 已绑定不重复建会话
        again = web_channel.activate("dev-1")
        assert again["mode"] == "already"
    finally:
        web_channel.set_cdp(None)


def test_activate_dry_does_not_touch_browser(env):
    web_channel.set_cdp(None)                 # 无 CDP：dry 也必须能跑
    r = web_channel.activate("dev-1", dry=True)
    assert r["mode"] == "dry" and "请就绪" not in r["opener"]
    assert registry.get_channel("dev-1") == {}


def test_send_wait_archives(env, monkeypatch):
    web_channel.set_cdp(fake_cdp())
    registry.bind("dev-1", chat_id="fakechat123456", mode="web-real", role_key="dev")
    # 收件窗口逻辑单测在下面；这里只验落盘链路，故替换等待为立即返回
    monkeypatch.setattr(web_channel, "wait_reply",
                        lambda sess, before="", timeout=0, **kw: {
                            "reply": "落盘用的正文", "stable": True, "waited": 0.1})
    try:
        r = web_channel.send_wait("dev-1", "问题一句")
    finally:
        web_channel.set_cdp(None)
    assert r["reply"] == "落盘用的正文" and r["archived"].startswith("sessions/")
    saved = paths.data() / r["archived"]
    assert saved.is_file()
    body = saved.read_text(encoding="utf-8")
    assert "问题一句" in body and "落盘用的正文" in body and "stable: true" in body


def test_wait_reply_fast_paths():
    class S:
        def __init__(self, texts):
            self.texts, self.i = texts, 0

        def eval(self, expr, timeout=0):
            t = self.texts[min(self.i, len(self.texts) - 1)]
            self.i += 1
            return t

    s = S(["半截（", "完整结论。"])
    got = web_channel.wait_reply(s, timeout=2, poll=0.01, stable_need=2,
                                 quiet_open=0.03, quiet_closed=0.02, confirm=0)
    assert got["stable"] is True and got["reply"] == "完整结论。"

    class Stuck:
        def eval(self, expr, timeout=0):
            return ""

    got2 = web_channel.wait_reply(Stuck(), timeout=1, poll=0.02, no_progress_after=0.05)
    assert got2["stable"] is False and got2.get("no_progress") is True


def test_pull_parses_items(env):
    web_channel.set_cdp(fake_cdp())
    registry.bind("dev-1", chat_id="fakechat123456", mode="web-real")
    try:
        r = web_channel.pull("dev-1")
    finally:
        web_channel.set_cdp(None)
    assert r["count"] == 2 and "第一问" in r["text"] and "## 助手" in r["text"]


def test_health_reports_page(env):
    web_channel.set_cdp(fake_cdp())
    registry.bind("dev-1", chat_id="fakechat123456", mode="web-real")
    try:
        r = web_channel.health("dev-1")
    finally:
        web_channel.set_cdp(None)
    assert r["ok"] is True and r["page"]["ta"] == 1


# ── 只读预检 / 批量可靠性（2026-11-16 增强）──────────────

def test_preflight_is_read_only_and_ready(env):
    web_channel.set_cdp(fake_cdp())
    registry.bind("dev-1", chat_id="fakechat123456", mode="web-real")
    try:
        r = web_channel.preflight(["dev-1"])
    finally:
        web_channel.set_cdp(None)
    assert r["ok"] is True and r["ready"] == 1 and r["ready_ids"] == ["dev-1"]
    assert r["mode"] == "read-only" and r["items"][0]["verdict"] == "可用"
    assert sum(s.pressed for s in FakeSession.instances) == 0, "预检不得发送任何消息"


def test_preflight_blocks_guest_state(env):
    FakeSession.login_btn = True               # 有登录键 → 游客态
    web_channel.set_cdp(fake_cdp())
    registry.bind("dev-1", chat_id="fakechat123456", mode="web-real")
    try:
        r = web_channel.preflight(["dev-1"])
    finally:
        web_channel.set_cdp(None)
    assert r["ok"] is False and r["ready"] == 0
    assert r["blocked"][0]["verdict"] == "游客态"


# ── 管理面：V1 类型 / 状态 / 设定 / 分身 ──────────────────

def test_role_catalog_matches_v1():
    roles = {r["key"]: r for r in registry.role_catalog()}
    assert {"board", "gm", "arch", "pm", "dev", "doc", "qa"} <= set(roles)
    assert roles["board"]["title"] == "CC-USER" and roles["board"]["level"] == 0
    assert roles["gm"]["level"] == 1 and roles["gm"]["brain"] == "思做省"
    assert roles["dev"]["title"] == "CC-DEV-INST" and roles["dev"]["brain"] == "做"


def test_agent_fields_roundtrip_and_partial_update(env):
    registry.save_agent({
        "id": "mavis-1", "name": "马维斯 1 号", "role_key": "dev",
        "kind": "external", "vendor": "mavis", "instance_of": "mavis",
        "functions": ["语音", "分身"], "status": "standby",
        "capabilities": ["agent"], "note": "分身"})
    a = registry.get_agent("mavis-1")
    assert a["kind"] == "external" and a["vendor"] == "mavis"
    assert a["instance_of"] == "mavis" and a["functions"] == ["语音", "分身"]
    # 局部更新不能把未给的字段清空
    registry.update_agent("mavis-1", status="active")
    b = registry.get_agent("mavis-1")
    assert b["status"] == "active" and b["kind"] == "external"
    assert b["functions"] == ["语音", "分身"] and b["instance_of"] == "mavis"


def test_settings_roundtrip_and_validation(env):
    from agentdesk import settings
    settings.save("dev-1", {
        "special": ["先给结论", "不替用户拍板"],
        "params": {"temperature": 0.3, "max_tokens": 800,
                   "system_prompt_extra": "只改 data/work"},
        "limits": {"concurrency": 2, "daily_quota": 10}})
    s = settings.load("dev-1")
    assert s["exists"] is True and s["special"] == ["先给结论", "不替用户拍板"]
    assert s["params"]["max_tokens"] == 800 and s["limits"]["concurrency"] == 2
    with pytest.raises(ValueError):
        settings.save("dev-1", {"params": {"temperature": 9}})
    with pytest.raises(ValueError):
        settings.save("dev-1", {"params": {"unknown_key": 1}})


def test_clone_copies_settings(env):
    from agentdesk import settings
    settings.save("dev-1", {"special": ["口径 A"], "params": {"temperature": 0.2}})
    out = srv.apply_action("agent_clone",
                           {"base": "dev-1", "id": "dev-2", "name": "开发二号"})
    a = registry.get_agent("dev-2")
    assert out["ok"] and a["instance_of"] == "dev-1" and a["status"] == "standby"
    assert settings.load("dev-2")["special"] == ["口径 A"]


def test_api_agent_add_without_key_is_honest(env, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_KEY", raising=False)
    monkeypatch.delenv("AGENTDESK_API_KEY_FILE", raising=False)
    out = srv.apply_action("api_agent_add", {
        "id": "api-1", "name": "API 一号", "role_key": "dev",
        "model": "deepseek-chat"})
    assert out["ok"] is True and out["api"]["ok"] is False
    a = registry.get_agent("api-1")
    assert a["kind"] == "api" and a["vendor"] == "deepseek"


def test_api_key_from_referenced_file(env, monkeypatch):
    """key 的唯一真值在外部 .env：产品只存路径引用，不复制、不落盘。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_KEY", raising=False)
    monkeypatch.delenv("AGENTDESK_API_KEY_FILE", raising=False)
    key_file = env / "external.env"
    key_file.write_text("DEEPSEEK_API_KEY=sk-test-1234567890\n", encoding="utf-8")
    (env / "agentdesk.json").write_text(
        json.dumps({"api": {"key_file": str(key_file)}}, ensure_ascii=False),
        encoding="utf-8")
    assert api_channel.api_key() == "sk-test-1234567890"
    st = api_channel.status()
    assert st["configured"] is True and st["source"] == "file"
    assert "sk-test-1234567890" not in json.dumps(st, ensure_ascii=False)


def test_generic_site_send_wait_and_health(env, monkeypatch):
    """非 DeepSeek 站点走通用通道：按 parsers 选择器填字/发送/收件。"""
    registry.save_agent({"id": "web-kimi", "name": "Kimi", "role_key": "dev",
                         "site": "kimi", "kind": "web", "vendor": "kimi",
                         "status": "active"})
    registry.bind("web-kimi", chat_id="kimi", mode="web-real", site="kimi")
    from agentdesk import generic_web
    monkeypatch.setattr(generic_web.cdp, "port_open", lambda *a, **k: True)
    monkeypatch.setattr(generic_web.cdp, "Session", FakeSession)
    monkeypatch.setattr(generic_web.cdp, "new_tab",
                        lambda *a, **k: {"webSocketDebuggerUrl": "ws://x", "id": "t"})
    calls = {"n": 0}

    def fake_last(sess, site):
        calls["n"] += 1
        return "" if calls["n"] == 1 else FakeSession.reply

    monkeypatch.setattr(generic_web, "last_reply", fake_last)
    r = web_channel.send_wait("web-kimi", "你好", wait=5)
    assert r["ok"] is True and r["reply"] == FakeSession.reply
    h = web_channel.probe_agent("web-kimi")
    assert h["ok"] is True and h["input"] is True and h["site"] == "kimi"


def test_unknown_site_is_refused(env):
    registry.save_agent({"id": "web-x", "name": "X", "role_key": "dev",
                         "site": "nosuch", "kind": "web", "status": "standby"})
    with pytest.raises(ValueError):
        web_channel.activate("web-x")


def test_generic_send_rejects_false_success(env):
    """点了发送键但输入框没清空 → 必须报 stuck，不能算发出。"""
    from agentdesk import generic_web

    class Stuck(FakeSession):
        def eval(self, expr, timeout=0):
            e = str(expr)
            if "const ins" in e and "const snd" in e:
                return "sent"
            if "const ins" in e and "el.value != null" in e:
                return "原文还在"
            return ""

        def call(self, *a, **k):
            raise RuntimeError("无按键通道")

    r = generic_web.send(Stuck(), "kimi", "测试", settle=0.01)
    assert r["ok"] is False and "原文还在" in r["left"]


def test_clean_input_text_drops_placeholder_only(env):
    """只剩 placeholder 不算「用户没发出去的内容」（Slate 会把占位渲染成子节点）。"""
    from agentdesk import generic_web

    assert generic_web._clean_input_text("\ufeff\n\n向千问提问", "向千问提问") == ""
    assert generic_web._clean_input_text("你好", "向千问提问") == "你好"
    assert generic_web._clean_input_text("", "向千问提问") == ""
    assert generic_web._clean_input_text("  \ufeff ", "") == ""


def test_send_ok_when_only_placeholder_left(env):
    """发送后输入框只剩 placeholder → 必须判成功，不能误报 stuck（通义场景）。"""
    from agentdesk import generic_web

    class Slate(FakeSession):
        sent = False

        def eval(self, expr, timeout=0):
            e = str(expr)
            if "const snd" in e and "b.click()" in e:          # 点发送键
                self.sent = True
                return "clicked"
            if "const ins" in e and "el.value != null" in e:    # 读输入框
                if not self.sent:
                    return json.dumps({"t": "测试", "p": "向千问提问"},
                                      ensure_ascii=False)
                return json.dumps({"t": "\ufeff\n\n向千问提问",
                                   "p": "向千问提问"}, ensure_ascii=False)
            if "getBoundingClientRect" in e:                    # 坐标探测
                return ""
            return ""

    r = generic_web.send(Slate(), "kimi", "测试", settle=0.01)
    assert r["ok"] is True and r["via"] == "button"


def test_send_stuck_when_placeholder_not_stripped(env):
    """负向对照：同样的文本，若声明「没有 placeholder」，就必须判 stuck。

    证明上一条通过是靠剔除占位，而不是判据恒过。
    """
    from agentdesk import generic_web

    class NoPh(FakeSession):
        sent = False

        def eval(self, expr, timeout=0):
            e = str(expr)
            if "const snd" in e and "b.click()" in e:
                self.sent = True
                return "clicked"
            if "const ins" in e and "el.value != null" in e:
                if not self.sent:
                    return json.dumps({"t": "测试", "p": ""}, ensure_ascii=False)
                return json.dumps({"t": "向千问提问", "p": ""}, ensure_ascii=False)
            if "getBoundingClientRect" in e:
                return ""
            return ""

    r = generic_web.send(NoPh(), "kimi", "测试", settle=0.01)
    assert r["ok"] is False and "向千问提问" in r["left"]


def test_send_refocus_before_enter_after_disabled_button(env):
    """WorkBuddy 发送键 disabled：点按钮会失焦，Enter 前必须重新聚焦输入框。

    2026-11-19 实测：Slate 编辑器 + 真 disabled 的 aria-label=发送 按钮，
    insertText 写内部 state 后真实 Enter 才发出；点 disabled 按钮让其失焦，
    Enter 发给失焦元素 → 原文留在输入框 → 误判 stuck。修复在 Enter 前重新聚焦。
    """
    from agentdesk import generic_web

    class SlateFocus(FakeSession):
        sent = False
        focused = False
        click_happened = False
        refocus_after_click = False

        def eval(self, expr, timeout=0):
            e = str(expr)
            if "const snd" in e and "b.click()" in e:
                self.click_happened = True
                self.focused = False          # 点 disabled 按钮 → 失焦
                return "clicked"
            if "const ins" in e and "el.focus()" in e:   # _JS_FOCUS
                if self.click_happened:
                    self.refocus_after_click = True   # 关键：点按钮后又聚焦
                self.focused = True
                return "ok"
            if "const ins" in e and "el.value != null" in e:
                if not self.sent:
                    return json.dumps({"t": "测试", "p": "向千问提问"},
                                      ensure_ascii=False)
                return json.dumps({"t": "\ufeff", "p": "向千问提问"},
                                  ensure_ascii=False)
            return ""

        def call(self, method, params=None):
            # 只有聚焦态下的 Enter 才真的发出（字母 a 的全选不算）
            if (method == "Input.dispatchKeyEvent"
                    and params and params.get("key") == "Enter"
                    and params.get("type") == "keyDown" and self.focused):
                self.sent = True
            return {}

    sess = SlateFocus()
    r = generic_web.send(sess, "webbuddy", "测试", settle=0.01)
    assert sess.refocus_after_click is True, "点发送按钮后必须重新聚焦输入框"
    assert r["ok"] is True, "重新聚焦后真实 Enter 应发出消息"
    assert sess.sent is True


def test_archive_records_actual_site(env):
    registry.save_agent({"id": "web-kimi", "name": "Kimi", "role_key": "dev",
                         "site": "kimi", "kind": "web", "status": "active"})
    registry.bind("web-kimi", chat_id="kimi", mode="web-real", site="kimi")
    rel = web_channel.archive("web-kimi", "问", "答", "kimi", 1.0, True)
    text = (paths.data() / rel).read_text(encoding="utf-8")
    assert "site: kimi" in text and "site: deepseek" not in text


def test_enroll_plan_has_pro5_as_hybrid(env):
    web_channel.set_cdp(fake_cdp())
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import enroll_agents
        p = enroll_agents.plan()
    finally:
        web_channel.set_cdp(None)
    ids = {x["id"] for x in p["items"]}
    assert {"pro5", "workbuddy", "workbuddy-1", "mavis", "mavis-1"} <= ids
    pro5 = next(x for x in p["items"] if x["id"] == "pro5")
    assert pro5["kind"] == "hybrid" and pro5["vendor"] == "pro5"


# ── 站点解析方式（选择器）──────────────────────────────────

def test_parser_defaults_and_site_override(env):
    p = parsers.load("kimi")
    assert p["source"] == "default" and len(p["selectors"]) == 9
    assert p["selectors"]["input"][0] == "textarea"
    y = parsers.load("yuanbao")
    assert y["selectors"]["reply"][0] == "[class*='agent-layout__content']"


def test_parser_override_roundtrip_and_reject(env):
    out = parsers.save("kimi", {"selectors": {"reply": ["div.answer"]},
                                "note": "实测改版"})
    assert out["source"] == "custom" and out["selectors"]["reply"] == ["div.answer"]
    assert out["selectors"]["input"][0] == "textarea"      # 默认项仍保留
    assert out["note"] == "实测改版"
    with pytest.raises(ValueError):
        parsers.save("kimi", {"selectors": {"nope": ["x"]}})
    with pytest.raises(ValueError):
        parsers.save("kimi", {"selectors": {"reply": [""]}})
    with pytest.raises(ValueError):
        parsers.save("kimi", {"selectors": {"reply": ["javascript:alert(1)"]}})


def test_parser_probe_is_read_only(env, monkeypatch):
    monkeypatch.setattr(parsers.cdp, "Session", FakeSession)
    r = parsers.probe("kimi")
    assert r["ok"] is True and r["mode"] == "read-only"
    assert "input" in r["matched_keys"] and "reply" in r["empty_keys"]




def test_send_many_skips_unready_and_persists(env, monkeypatch):
    registry.bind("dev-1", chat_id="fastchat123", mode="web-real")
    registry.save_agent({"id": "qa-2", "name": "测试二号", "role_key": "qa"})
    registry.bind("qa-2", chat_id="guestchat123", mode="web-real")
    monkeypatch.setattr(web_channel, "probe_agent", lambda aid: {
        "ok": aid == "dev-1", "id": aid,
        "verdict": "可用" if aid == "dev-1" else "游客态",
        "why": "" if aid == "dev-1" else "有登录键"})
    monkeypatch.setattr(web_channel, "send_wait", lambda aid, text, wait=0: {
        "chars": 2, "stable": True, "waited": 0.1,
        "archived": "sessions/fake.md", "reply": "ok"})

    out = web_channel.send_many(["dev-1", "qa-2"], "同一问题")
    assert out["requested"] == 2 and out["total"] == 1
    assert out["skipped"][0]["id"] == "qa-2"

    st = {}
    for _ in range(100):
        st = web_channel.send_many_status()
        if not st["running"]:
            break
        time.sleep(0.02)
    assert st["done"] == 1 and st["items"][0]["ok"] is True

    latest = paths.many_dir() / "latest.json"
    assert latest.is_file(), "批次状态必须落盘"
    # 模拟服务重启：清掉内存后仍能从盘里看到上一批
    with web_channel._MANY_LOCK:
        web_channel._MANY.update({"running": False, "started_at": "", "done": 0,
                                  "items": [], "batch_id": ""})
    st2 = web_channel.send_many_status()
    assert st2["source"] == "disk" and st2["done"] == 1


def test_send_many_retries_transient_once(env, monkeypatch):
    registry.bind("dev-1", chat_id="fastchat123", mode="web-real")
    monkeypatch.setattr(web_channel, "probe_agent",
                        lambda aid: {"ok": True, "id": aid, "verdict": "可用", "why": ""})
    monkeypatch.setattr(web_channel, "MANY_RETRY_DELAY", 0)
    calls = {"n": 0}

    def flaky(aid, text, wait=0):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("模拟断线")
        return {"chars": 2, "stable": True, "waited": 0.1,
                "archived": "sessions/fake.md", "reply": "ok"}

    monkeypatch.setattr(web_channel, "send_wait", flaky)
    web_channel.send_many(["dev-1"], "重试问题", retries=1)

    st = {}
    for _ in range(100):
        st = web_channel.send_many_status()
        if not st["running"]:
            break
        time.sleep(0.02)
    item = st["items"][0]
    assert item["ok"] is True and item["attempts"] == 2 and calls["n"] == 2


def test_send_many_does_not_retry_business_error(env, monkeypatch):
    """负对照：找不到输入框（ValueError）不是瞬时错误，重试也不会好。"""
    registry.bind("dev-1", chat_id="fastchat123", mode="web-real")
    monkeypatch.setattr(web_channel, "probe_agent",
                        lambda aid: {"ok": True, "id": aid, "verdict": "可用", "why": ""})
    calls = {"n": 0}

    def bad(aid, text, wait=0):
        calls["n"] += 1
        raise ValueError("页面上找不到输入框")

    monkeypatch.setattr(web_channel, "send_wait", bad)
    web_channel.send_many(["dev-1"], "问题", retries=2)

    st = {}
    for _ in range(100):
        st = web_channel.send_many_status()
        if not st["running"]:
            break
        time.sleep(0.02)
    item = st["items"][0]
    assert item["ok"] is False and item["attempts"] == 1 and calls["n"] == 1
    assert item["transient"] is False



def test_artifact_dry_then_write(env):
    registry.bind("dev-1", chat_id="fakechat123456", mode="web-real",
                  last_reply="产物正文")
    dry = web_channel.to_artifact("dev-1", title="周报")
    assert dry["mode"] == "dry" and not (paths.data() / dry["path"]).exists()
    real = web_channel.to_artifact("dev-1", title="周报", dry=False)
    assert real["mode"] == "written"
    text = (paths.data() / real["path"]).read_text(encoding="utf-8")
    assert "reviewed: false" in text and "未经评审" in text


# ── API 通道 ─────────────────────────────────────────────

def test_api_activate_and_restore(env, monkeypatch):
    monkeypatch.setattr(api_channel, "api_key", lambda: "sk-testkey1234567890")
    registry.bind("dev-1", chat_id="fakechat123456", mode="web-real", role_key="dev")
    r = api_channel.activate("dev-1")
    assert r["mode"] == "api-real" and r["prev_web"] is True
    back = api_channel.restore_web("dev-1")
    assert back["chat_id"] == "fakechat123456"


def test_api_restore_without_backup_raises(env):
    with pytest.raises(ValueError, match="没有可恢复"):
        api_channel.restore_web("dev-1")


def test_api_status_no_key(env, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(api_channel, "api_key", lambda: "")
    s = api_channel.status()
    assert s["configured"] is False and "key_mask" in s


def test_loop_refuses_outside_root(env, monkeypatch):
    monkeypatch.setattr(api_channel, "api_key", lambda: "sk-x")
    with pytest.raises(ValueError, match="之内"):
        api_channel.run_loop("dev-1", "task", root="C:/Windows")


def test_loop_default_root_inside_data(env, monkeypatch):
    monkeypatch.setattr(api_channel, "api_key", lambda: "sk-x")
    monkeypatch.setattr(api_channel.agentloop, "run",
                        lambda *a, **k: {"ok": True, "final": "", "steps": []})
    r = api_channel.run_loop("dev-1", "task")
    assert r["ok"] and Path(r["work_root"]).is_dir()
    assert str(paths.data()) in r["work_root"]


# ── HTTP 与三道闸 ────────────────────────────────────────

@pytest.fixture()
def live(env):
    s = srv.make_server("127.0.0.1", 0, token="tk-test", allow_write=True, lan=False)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    time.sleep(0.2)
    port = s.server_address[1]
    yield "http://127.0.0.1:%d" % port
    s.shutdown()
    s.server_close()


def _get(url):
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, r.read().decode("utf-8")


def _post(url, action, token=""):
    body = json.dumps({"action": action, "params": {}}).encode()
    req = urllib.request.Request(url + "/api/action", data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "X-Console-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def test_http_state_and_page(live):
    code, body = _get(live + "/api/state")
    assert code == 200 and json.loads(body)["counts"]["agents"] == 1
    code, html = _get(live + "/?tab=ch")
    assert code == 200 and "元工具-AgentDesk" in html


def test_health_source_sha_is_startup_snapshot(live):
    """负向对照：改磁盘源码后 health 不能跟着变，否则门禁是恒过的假绿灯。

    2026-11-17 实测：health 实时调 paths.source_sha() 时，旧进程会在改完代码的
    瞬间「自证清白」，同一端口跑旧代码却永远指纹一致。这里改一个临时 .py 后
    断言磁盘指纹已变、health 仍是启动值。
    """
    code, body = _get(live + "/api/health")
    assert code == 200
    boot_sha = json.loads(body)["source_sha"]
    assert boot_sha == paths.source_sha()

    import os as _os
    probe = ROOT / "src" / "agentdesk" / "_zz_health_probe.py"
    probe.write_text("# temporary probe for health sha test\n", encoding="utf-8")
    try:
        assert paths.source_sha() != boot_sha, "探针文件必须让磁盘指纹变化（前提校验）"
        code, body = _get(live + "/api/health")
        assert code == 200 and json.loads(body)["source_sha"] == boot_sha, \
            "health 必须返回启动快照，不能实时重算——否则假启动检测失效"
    finally:
        _os.remove(probe)


def test_post_without_token_is_403(live):
    code, body = _post(live, "many_status", token="")
    assert code == 403 and body["ok"] is False


def test_post_with_wrong_token_is_403(live):
    code, _ = _post(live, "many_status", token="nope")
    assert code == 403


def test_post_with_token_ok(live):
    code, body = _post(live, "many_status", token="tk-test")
    assert code == 200 and body["ok"] is True


def test_post_unknown_action_400(live):
    code, body = _post(live, "nope", token="tk-test")
    assert code == 400 and body["ok"] is False


def test_lan_without_token_refuses():
    with pytest.raises(ValueError):
        srv.make_server("127.0.0.1", 0, token="", allow_write=True, lan=True)


def test_host_ok():
    assert srv.host_ok("127.0.0.1") and srv.host_ok("localhost") and srv.host_ok("::1")
    assert not srv.host_ok("evil.example.com") and not srv.host_ok("")


# ── 零依赖 ───────────────────────────────────────────────

def test_zero_dependency_on_v1():
    from agentdesk.__main__ import scan_zero_dep
    assert scan_zero_dep(ROOT) == []


# ── CLI 闸门 ─────────────────────────────────────────────

def test_cli_lan_without_token_exits_2(tmp_path):
    """AC-06：--lan 未给 --token 必须启动即退出，不能自动生成令牌后静默放开。"""
    import os
    import subprocess

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["AGENTDESK_ROOT"] = str(tmp_path)
    r = subprocess.run([sys.executable, "-m", "agentdesk", "--serve", "--lan", "--port", "8799"],
                       cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2
    assert "拒绝启动" in (r.stdout + r.stderr)


# ── CLI 绑定往返（AC-07）─────────────────────────────────

def _cli(tmp_path, *args):
    """在独立进程里跑 CLI，根指向临时目录，不碰用户真实 data/。"""
    import os
    import subprocess

    e = dict(os.environ)
    e["PYTHONPATH"] = str(ROOT / "src")
    e["AGENTDESK_ROOT"] = str(tmp_path)
    return subprocess.run([sys.executable, "-m", "agentdesk", *args],
                          cwd=str(ROOT), env=e, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)


def test_cli_bind_list_unbind_roundtrip(env):
    r = _cli(env, "--bind", "dev-1", "--chat-id", "abc-123_XY")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "abc-123_XY" in r.stdout

    r2 = _cli(env, "--list")
    assert r2.returncode == 0 and "网页" in r2.stdout and "abc-123_XY" in r2.stdout

    assert _cli(env, "--unbind", "dev-1").returncode == 0
    r4 = _cli(env, "--list")
    assert r4.returncode == 0 and "未绑定" in r4.stdout
    assert [a["id"] for a in registry.load_agents()] == ["dev-1"]  # 解绑不删名册


def test_cli_bind_without_chat_id_exits_2(env):
    r = _cli(env, "--bind", "dev-1")
    assert r.returncode == 2 and "拒绝绑定" in r.stdout


def test_cli_bind_rejects_malformed_chat_id(env):
    r = _cli(env, "--bind", "dev-1", "--chat-id", "!!bad!!")
    assert r.returncode == 2 and "绑定失败" in r.stdout


# ── 只读投影（AC-08）─────────────────────────────────────

@pytest.fixture()
def live_ro(env):
    s = srv.make_server("127.0.0.1", 0, token="", allow_write=False, lan=False)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    time.sleep(0.2)
    yield "http://127.0.0.1:%d" % s.server_address[1]
    s.shutdown()
    s.server_close()


def test_readonly_projection_and_post(live_ro):
    code, body = _get(live_ro + "/api/state")
    assert code == 200 and json.loads(body)["writable"] is False
    code, html = _get(live_ro + "/")
    assert code == 200 and 'id="ro-banner"' in html   # 只读状态看得见
    code, resp = _post(live_ro, "many_status")
    assert code == 403 and resp["why"] == "read-only"


def test_writable_projection_default(live):
    code, body = _get(live + "/api/state")
    assert code == 200 and json.loads(body)["writable"] is True


# ── 前端可渲染性（静态回归，不依赖浏览器）────────────────

def _fn_names(js: str) -> set:
    import re
    return set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(", js))


def test_ui_no_function_id_collision():
    """浏览器里 id="badges" 会生成 window.badges 覆盖同名函数，页面动态区全空。"""
    import re
    fns = _fn_names(ui._JS)
    ids = set(re.findall(r'\bid="([\w-]+)"', ui._BODY))
    assert not (fns & ids), "函数与元素 id 撞名：%s" % sorted(fns & ids)


def _snapshot_html() -> str:
    import importlib.util
    p = ROOT / "tools" / "make_snapshot.py"
    spec = importlib.util.spec_from_file_location("ad_make_snapshot", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.build_html()


def test_snapshot_keeps_all_function_definitions():
    """早期 `.*?\\n\\}` 跨函数吞并，把 renderBadges 定义删掉；此用例堵死回归。"""
    import re
    html = _snapshot_html()
    m = re.search(r"<script>(.*?)</script>", html, re.S)
    assert m and _fn_names(m.group(1)) == _fn_names(ui._JS)


def test_snapshot_is_truly_offline():
    html = _snapshot_html()
    assert "function state(){ return Promise.resolve(ST); }" in html
    assert "fetch('/api/state" not in html and "fetch('/api/action" not in html
    assert html.count('id="ro-banner"') == 1
    assert "离线快照 · 只读预览" in html


# ── ACTIONS 全表（离线、不联网）──────────────────────────

def test_every_action_reachable_offline(env, monkeypatch):
    """逐个走 apply_action：允许业务异常（400 类），不允许编码错误 / 真实网络调用。

    假 CDP + 桩掉 wait_reply / send_many / API call / agentloop.run，
    保证全表跑完不联网、不启动浏览器、不阻塞。
    """
    web_channel.set_cdp(fake_cdp())
    monkeypatch.setattr(parsers.cdp, "Session", FakeSession)
    monkeypatch.setattr(web_channel, "wait_reply",
                        lambda *a, **k: {"reply": "桩回复", "stable": True, "waited": 0})
    monkeypatch.setattr(web_channel, "send_many",
                        lambda *a, **k: {"ok": True, "dry": True, "results": []})
    monkeypatch.setattr(api_channel, "api_key", lambda: "sk-testkey1234567890")
    monkeypatch.setattr(api_channel, "call", lambda *a, **k: ("桩回复", {}))
    monkeypatch.setattr(api_channel, "activate",
                        lambda *a, **k: {"ok": True, "mode": "api-real"})
    monkeypatch.setattr(api_channel.agentloop, "run",
                        lambda *a, **k: {"ok": True, "final": "", "steps": []})

    steps = [
        ("agent_save", {"id": "qa-9", "name": "全表", "role_key": "qa"}),
        ("agent_update", {"id": "qa-9", "status": "standby"}),
        ("agent_clone", {"base": "qa-9", "id": "qa-10"}),
        ("agent_settings", {"id": "dev-1"}),
        ("agent_settings_save", {"id": "dev-1", "special": ["一条"]}),
        ("api_agent_add", {"id": "api-9", "model": "deepseek-chat"}),
        ("catalog", {}),
        ("evidence_list", {"id": "dev-1"}),
        ("evidence_add", {"id": "dev-1", "kind": "manual", "ok": True,
                          "locator": "手动", "quote": "人工确认", "note": "全表用例"}),
        ("patterns_list", {}),
        ("parser_get", {"site": "kimi"}),
        ("parser_save", {"site": "kimi", "selectors": {"reply": ["div.x"]}}),
        ("parser_probe", {"site": "kimi"}),
        ("parsers_list", {}),
        ("web_chats", {}),
        ("many_status", {}),
        ("many_history", {}),
        ("api_status", {}),
        ("loop_runs", {"id": "dev-1"}),
        ("web_bind", {"id": "dev-1", "chat_id": "abcdef123456"}),
        ("web_pull", {"id": "dev-1"}),
        ("web_health", {"id": "dev-1"}),
        ("web_preflight", {"ids": ["dev-1"]}),
        ("web_send", {"id": "dev-1", "text": "ping"}),
        ("web_send_wait", {"id": "dev-1", "text": "ping", "wait": 0}),
        ("artifact_write", {"id": "dev-1", "title": "t", "text": "x", "dry": True}),
        ("file_read", {"path": "artifacts/全表.md"}),
        ("web_rebuild", {"id": "dev-1"}),
        ("many_send", {"ids": [], "text": "x", "dry": True, "wait": 0}),
        ("api_activate", {"id": "dev-1"}),
        ("api_chat", {"id": "dev-1", "text": "ping", "wait": 0}),
        ("loop_run", {"id": "dev-1", "task": "x", "root": ""}),
        ("api_restore", {"id": "dev-1"}),
        ("web_unbind", {"id": "dev-1"}),
        ("web_activate", {"id": "dev-1", "dry": True, "wait": 0}),
        ("lifecycle_list", {}),
        ("lifecycle_start", {"id": "mavis-1"}),
        ("lifecycle_stop", {"id": "mavis-1"}),
        ("lifecycle_restart", {"id": "mavis-1"}),
        ("lifecycle_verify", {"id": "mavis-1"}),
        ("lifecycle_prompt", {"id": "mavis-1"}),
        ("lifecycle_set_rules", {"id": "mavis-1", "rules": "全表用例规则"}),
        ("host_control", {"vendor": "nope", "action": "start"}),
    ]
    assert {n for n, _ in steps} == set(srv.ACTIONS), "ACTIONS 表增减后必须同步本用例"

    try:
        for name, params in steps:
            try:
                out = srv.apply_action(name, params)
            except (ValueError, KeyError, TypeError) as exc:
                out = {"ok": False, "why": type(exc).__name__ + ": " + str(exc)}
            except Exception as exc:  # noqa: BLE001 - 其余都是编码错误，必须失败
                pytest.fail("action %s 抛出非业务异常 %s: %s"
                            % (name, type(exc).__name__, exc))
            assert isinstance(out, dict), "%s 未返回 dict" % name
    finally:
        web_channel.set_cdp(None)


# ── 证据链（借鉴范例库三态口径）──────────────────────────

def test_evidence_three_states(env):
    """none → seed（单点）→ verified（真发带原文）→ rejected（最近失败）。"""
    registry.save_agent({"id": "ev-1", "name": "证据一号", "role_key": "dev"})
    assert evidence.summary("ev-1")["state"] == "none"
    evidence.add("ev-1", "preflight", True, locator="https://x", quote="输入框在")
    assert evidence.summary("ev-1")["state"] == "seed"
    evidence.add("ev-1", "send", True, locator="sessions/a.md", quote="收到")
    s = evidence.summary("ev-1")
    assert s["state"] == "verified" and s["verified_ever"] is True
    evidence.add("ev-1", "send", False, note="配额受限")
    s = evidence.summary("ev-1")
    assert s["state"] == "rejected" and s["verified_ever"] is True


def test_evidence_send_without_quote_is_not_verified(env):
    """负向对照：真发成功但没有回复原文，只能算单点证据，不能算 verified（否则就是注水）。"""
    registry.save_agent({"id": "ev-2", "name": "证据二号", "role_key": "dev"})
    evidence.add("ev-2", "send", True, locator="sessions/b.md", quote="")
    s = evidence.summary("ev-2")
    assert s["state"] == "seed" and s["verified_ever"] is False


def test_evidence_dedup_and_bad_line(env):
    registry.save_agent({"id": "ev-3", "name": "证据三号", "role_key": "dev"})
    evidence.add("ev-3", "preflight", True, locator="u", quote="ok")
    n = len(evidence.list_for("ev-3"))
    evidence.add("ev-3", "preflight", True, locator="u", quote="ok")
    assert len(evidence.list_for("ev-3")) == n          # 同一观测不重复落盘
    p = paths.evidence_dir() / "ev-3.jsonl"
    with p.open("a", encoding="utf-8") as f:
        f.write("{坏行}\n")
    assert len(evidence.list_for("ev-3")) == n          # 坏行跳过不抛栈


def test_evidence_rejects_unknown_agent(env):
    with pytest.raises(ValueError):
        evidence.add("nosuch", "preflight", True)


def test_evidence_state_in_projection(env):
    registry.save_agent({"id": "ev-4", "name": "证据四号", "role_key": "dev"})
    evidence.add("ev-4", "send", True, locator="sessions/c.md", quote="收到")
    st = state.build(probe=False)
    a = next(x for x in st["agents"] if x["id"] == "ev-4")
    assert a["evidence"]["state"] == "verified"
    assert st["evidence_counts"]["verified"] >= 1


# ── 失败模式库（借鉴范例库模式卡）────────────────────────

def test_patterns_have_required_fields(env):
    pats = patterns.all_patterns()
    assert len(pats) >= 12
    for p in pats:
        assert p.get("code") and p.get("name") and p.get("check") and p.get("fix")
        assert isinstance(p.get("sites"), list)


def test_dom_check_flags_guest_and_multi_input(env):
    """一个坏页面要能同时报出：会员墙 / 登录层 / 遮挡 / 占位 / 多输入框 / 非按钮发送键。"""
    class Guest:
        def eval(self, *a, **k):
            return json.dumps({
                "href": "https://x/membership/pricing", "login_layer": True,
                "input_box": {"x": 1, "y": 2, "w": 0, "h": 0},
                "covered": ["DIV.g2-view-header"], "placeholder_child": True,
                "textareas": [{"w": 0, "h": 0, "vis": "hidden"},
                              {"w": 700, "h": 30, "vis": "visible"}],
                "send_tags": [{"sel": "button", "tag": "DIV", "role": "",
                               "w": 32, "h": 32}]})

    codes = {x["code"] for x in patterns.dom_check(Guest(), "deepseek")}
    assert {"PAT-08", "PAT-04", "PAT-03", "PAT-10", "PAT-06"} <= codes


def test_dom_check_unfinished_is_warn_not_ok(env):
    """读不到页面必须报 warn：没查出来不等于没问题。"""
    class Dead:
        def eval(self, *a, **k):
            raise RuntimeError("页面不可达")

    r = patterns.dom_check(Dead(), "deepseek")
    assert len(r) == 1 and r[0]["code"] == "PAT-00" and r[0]["level"] == "warn"


# ── 项目治理只读投影 ─────────────────────────────────────

def _make_gov_db(path, finished=False, pending=False):
    import sqlite3
    con = sqlite3.connect(str(path))
    con.executescript(
        "create table stages(stage_id text,seq int,name text,gate int,rule text,status text);"
        "create table reviews(code text,kind text,stage_id text,verdict text,reviewer text,"
        "deliverer text,signer text,signed_at text,pack_ref text,updated_at text);"
        "create table events(ts text,actor text,kind text,entity_type text,entity_id text);"
        "insert into stages values('S00',0,'立项',0,'x','done'),"
        "('S01',1,'需求',1,'x','%s');" % ('done' if finished else 'active'))
    signer = 'NULL' if pending else "'owner'"
    sat = 'NULL' if pending else "'t2'"
    con.execute("insert into reviews values('R1','requirement','S01','approve','expert','me',%s,%s,'p','t')"
                % (signer, sat))
    con.execute("insert into reviews values('R2','requirement','S00','approve','expert','me','owner','t2','p','t2')")
    con.execute("insert into events values('t','workbuddy','eng_advance','stage','S00')")
    con.commit()
    con.close()


def test_governance_no_config_degrades(env):
    """没配治理库 → available=False + 字段齐全，不抛栈、不伪造。"""
    from agentdesk import governance
    (paths.root() / "agentdesk.json").write_text("{}", encoding="utf-8")
    g = governance.summary()
    assert g["available"] is False
    assert "未配置" in g["note"]
    assert {"stages", "reviews", "events", "my_action", "db"} <= set(g)


def test_governance_reads_stages_reviews_sign(env):
    """只读派生：当前阶段/闸门/待签（已签不算）/相关票判断。"""
    from agentdesk import governance
    db = paths.root() / "gov.db"
    _make_gov_db(db, pending=True)                     # R1 approve 未签
    (paths.root() / "agentdesk.json").write_text(
        json.dumps({"governance": {"db": str(db), "label": "测试治理"}}), encoding="utf-8")
    g = governance.summary()
    assert g["available"] and g["label"] == "测试治理"
    assert g["current"] == "S01" and g["gate_open"] == 1
    assert g["pending_sign"] == 1                      # R1 approve 未签
    assert "署名签收" in g["my_action"]
    rel = {r["code"]: r["relevant"] for r in g["reviews"]}
    assert rel["R1"] is True and rel["R2"] is False     # 当前阶段 vs 历史票


def test_governance_finished_and_no_pending_sign(env):
    """结项口径：全 done 且无 active → finished；已签的票不算待签。"""
    from agentdesk import governance
    db = paths.root() / "gov.db"
    _make_gov_db(db, finished=True, pending=False)
    (paths.root() / "agentdesk.json").write_text(
        json.dumps({"governance": {"db": str(db)}}), encoding="utf-8")
    g = governance.summary()
    assert g["finished"] is True and g["pending_sign"] == 0
    assert "已结项" in g["my_action"]


def test_governance_never_writes_db(env):
    """负向对照：只读接入不得改动治理库（mtime 与内容哈希都不变）。"""
    from agentdesk import governance
    import hashlib
    db = paths.root() / "gov.db"
    _make_gov_db(db)
    (paths.root() / "agentdesk.json").write_text(
        json.dumps({"governance": {"db": str(db)}}), encoding="utf-8")
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    governance.summary()
    governance.summary()
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before, "治理库被写脏了"


def test_governance_in_projection(env):
    """治理投影进 state.build 页面契约；治理库不可用也不能让页面崩。"""
    (paths.root() / "agentdesk.json").write_text("{}", encoding="utf-8")
    st = state.build(probe=False)
    assert "governance" in st
    assert st["governance"]["available"] is False


def test_governance_view_has_no_write_button():
    """治理是只读视图：页面里不得出现签收/建票/投票这类写动作的绑定。"""
    import re
    js = open(ROOT / "src" / "agentdesk" / "ui.py", encoding="utf-8").read()
    gv = re.search(r"function renderGovernance\(st\)\{.*?\n\}", js, re.S)
    assert gv, "缺 renderGovernance 定义"
    for bad in ("review_sign", "review_vote", "review_create", "eng_advance"):
        assert bad not in gv.group(0), "治理视图出现了写动作：" + bad


# ── 只读预览：目录白名单（file_read）────────────────────

def test_file_read_within_whitelist(env):
    """只读预览可读 data/artifacts 下的文件；带 data/ 前缀也认。"""
    art = paths.artifacts_dir()
    art.mkdir(parents=True, exist_ok=True)
    (art / "a.md").write_text("hello 产物", encoding="utf-8")
    r = srv.apply_action("file_read", {"path": "artifacts/a.md"})
    assert r["ok"] and r["text"] == "hello 产物" and r["name"] == "a.md"
    r2 = srv.apply_action("file_read", {"path": "data/artifacts/a.md"})
    assert r2["text"] == "hello 产物"


def test_file_read_rejects_escape(env):
    """负向对照：../ 逃逸、目录外、不存在、绝对路径越界，全部必须拒绝。"""
    root = paths.root()
    (root / "secret.txt").write_text("不该被读到", encoding="utf-8")
    paths.artifacts_dir().mkdir(parents=True, exist_ok=True)
    for bad in ("../secret.txt", "data/../secret.txt", "agents/x.md",
                "artifacts/not-exist.md", str(root / "secret.txt")):
        with pytest.raises(ValueError):
            srv.apply_action("file_read", {"path": bad})


def test_file_read_requires_path(env):
    with pytest.raises(ValueError):
        srv.apply_action("file_read", {})


# ── WebBuddy 网页版登记（2026-11-17）────────────────────

def test_webbuddy_registered_as_web_site(env):
    """WebBuddy 在 catalog 里是 web 站点（workbuddy.cn/app），未真发前不标 verified。"""
    site = catalog.get("webbuddy")
    assert site and site["url"] == "https://www.workbuddy.cn/app"
    assert site["verified"] is False, "未真发前不能标 verified"


def test_webbuddy_web_vs_external_bound_logic(env):
    """web 站点绑定后可绑定；external 未绑定不进驾驶舱——两者口径不混。
    这是 §25 假警报修复的正向延伸：external 豁免『未绑定』，web 站点不豁免。"""
    registry.save_agent({"id": "webbuddy", "name": "WebBuddy", "role_key": "gm",
                         "kind": "web", "site": "webbuddy", "status": "active"})
    registry.save_agent({"id": "wb-ext", "name": "WorkBuddy 分身", "role_key": "gm",
                         "kind": "external", "site": "external", "status": "active"})
    # webbuddy 绑定 → 不报未绑定
    registry.bind("webbuddy", site="webbuddy", mode="web-real", chat_id="webbuddy")
    att = {a["id"]: a for a in state.build(probe=False)["attention"]}
    assert "webbuddy" not in att, "已绑定的 web 站点不该进待处理"
    assert "wb-ext" not in att, "external 未绑定不该报假警报"


def test_activate_reopens_closed_tab(env, monkeypatch):
    """已绑定但标签页被关：激活应自动补开并返回 restarted（不再空转 already）。

    负向对照：若退回旧逻辑（只看 chat_id 直接返回 already），本用例必 FAIL——
    断言 mode=restarted 就是「点激活没启动」这个缺陷的回归守卫。
    """
    from agentdesk import generic_web
    registry.save_agent({"id": "webbuddy", "name": "WebBuddy", "role_key": "gm",
                         "kind": "web", "site": "webbuddy", "status": "active"})
    registry.bind("webbuddy", site="webbuddy", mode="web-real", chat_id="webbuddy")

    class Sess:
        def close(self): pass

    calls = []

    def fake_open(site, port=0, open_if_missing=True, timeout=20.0):
        calls.append(open_if_missing)
        if not open_if_missing:
            raise ValueError("页面未打开")   # 只读探测：标签页确实关了
        return Sess()                        # 补开：拿到会话

    monkeypatch.setattr(generic_web, "open_site", fake_open)
    monkeypatch.setattr(generic_web, "health",
                        lambda sess, site: {"input": True, "reply": 0, "busy": False})

    r = web_channel.activate("webbuddy")
    assert r["ok"] is True and r["mode"] == "restarted", r
    assert calls == [False, True], "应先只读探测、再补开标签页"
    assert registry.get_channel("webbuddy")["chat_id"] == "webbuddy", "补开不该改绑定"


def test_activate_alive_page_returns_already(env, monkeypatch):
    """已绑定且页面还在：返回 already，不重复补开标签页。"""
    from agentdesk import generic_web
    registry.save_agent({"id": "webbuddy", "name": "WebBuddy", "role_key": "gm",
                         "kind": "web", "site": "webbuddy", "status": "active"})
    registry.bind("webbuddy", site="webbuddy", mode="web-real", chat_id="webbuddy")

    class Sess:
        def close(self): pass

    calls = []

    def fake_open(site, port=0, open_if_missing=True, timeout=20.0):
        calls.append(open_if_missing)
        return Sess()   # 探测即成功 → 页面本来就在

    monkeypatch.setattr(generic_web, "open_site", fake_open)
    monkeypatch.setattr(generic_web, "health",
                        lambda sess, site: {"input": True, "reply": 0, "busy": False})

    r = web_channel.activate("webbuddy")
    assert r["ok"] is True and r["mode"] == "already", r
    assert calls == [False], "页面在就不该补开标签页"


def test_activate_login_lost_is_not_ready(env, monkeypatch):
    """补开页面成功但没输入框（登录失效）：如实报 not-ready，不谎称就绪。"""
    from agentdesk import generic_web
    registry.save_agent({"id": "webbuddy", "name": "WebBuddy", "role_key": "gm",
                         "kind": "web", "site": "webbuddy", "status": "active"})
    registry.bind("webbuddy", site="webbuddy", mode="web-real", chat_id="webbuddy")

    class Sess:
        def close(self): pass

    def fake_open(site, port=0, open_if_missing=True, timeout=20.0):
        if not open_if_missing:
            raise ValueError("页面未打开")
        return Sess()

    monkeypatch.setattr(generic_web, "open_site", fake_open)
    monkeypatch.setattr(generic_web, "health",
                        lambda sess, site: {"input": False, "reply": 0, "busy": False})

    r = web_channel.activate("webbuddy")
    assert r["ok"] is False and r["mode"] == "not-ready", r
    assert "登录" in r["why"], r


def test_activate_waits_for_react_input_after_reopen(env, monkeypatch):
    """补开页面后 React 未立刻渲染输入框：应轮询等待，不能首次未命中就误报 not-ready。"""
    from agentdesk import generic_web
    registry.save_agent({"id": "webbuddy", "name": "WebBuddy", "role_key": "gm",
                         "kind": "web", "site": "webbuddy", "status": "active"})
    registry.bind("webbuddy", site="webbuddy", mode="web-real", chat_id="webbuddy")

    class Sess:
        def close(self): pass

    def fake_open(site, port=0, open_if_missing=True, timeout=20.0):
        if not open_if_missing:
            raise ValueError("页面未打开")
        return Sess()

    hits = {"n": 0}

    def fake_health(sess, site):
        hits["n"] += 1
        # 首次 React 还没渲染；第二次起输入框到位
        return {"input": hits["n"] >= 2, "reply": 0, "busy": False}

    monkeypatch.setattr(generic_web, "open_site", fake_open)
    monkeypatch.setattr(generic_web, "health", fake_health)
    monkeypatch.setattr(web_channel.time, "sleep", lambda s: None)  # 不真等

    r = web_channel.activate("webbuddy")
    assert r["ok"] is True and r["mode"] == "restarted", r
    assert hits["n"] >= 2, "应轮询到输入框出现，而不是第一次就放弃"


# ── API 通道 → agent loop 的凭据注入 ─────────────────────
# 实测缺陷（2026-12-14）：api_channel.call() 有「env → 工程根 .env → 外部 .env」
# 三级回退，但 agentloop._chat() 只认环境变量。结果 API 通道单轮对话正常、
# run_loop 直接报「没有 API Key」——第二条执行通道卡在凭据来源，不是模型能力。

def test_run_loop_injects_key_and_restores(env, monkeypatch):
    """run_loop 必须把通道层的 key 注入给引擎层，并在结束后还原环境。"""
    from agentdesk import agentloop

    monkeypatch.setenv("DEEPSEEK_API_KEY", "from-env-xxxx")
    seen = {}

    def fake_run(root, task, **kw):
        seen["key"] = __import__("os").environ.get("DEEPSEEK_API_KEY")
        return {"ok": True, "steps": 1, "final": "done", "trace": [], "usage": {}}

    monkeypatch.setattr(agentloop, "run", fake_run)
    registry.save_agent({"id": "ds-test", "name": "测试体", "role_key": "qa",
                         "kind": "api", "site": "api", "status": "active"})
    r = api_channel.run_loop("ds-test", "做一件小事", allow_write=True, max_steps=2)
    assert r["ok"] is True
    assert seen["key"] == "from-env-xxxx", "引擎层必须拿到 key"
    import os
    assert os.environ.get("DEEPSEEK_API_KEY") == "from-env-xxxx", "结束后必须还原原值"


def test_run_loop_restores_absent_key(env, monkeypatch):
    """原本没有环境变量时，结束后不能留下一个凭空出现的 key。"""
    from agentdesk import agentloop
    import os

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setattr(api_channel, "api_key", lambda: "resolved-from-file")
    seen = {}

    def fake_run(root, task, **kw):
        seen["key"] = os.environ.get("DEEPSEEK_API_KEY")
        return {"ok": True, "steps": 1, "final": "", "trace": [], "usage": {}}

    monkeypatch.setattr(agentloop, "run", fake_run)
    registry.save_agent({"id": "ds-test2", "name": "测试体2", "role_key": "qa",
                         "kind": "api", "site": "api", "status": "active"})
    api_channel.run_loop("ds-test2", "做一件事")
    assert seen["key"] == "resolved-from-file"
    assert "DEEPSEEK_API_KEY" not in os.environ, "不能留下全局污染"


# ── 工人进程（worker）：目录契约 + 显式授权 ──────────────

def test_allowed_roots_default_deny_and_explicit_allow(tmp_path, monkeypatch):
    """围栏默认只认 data/work；显式授权的根才放行——给路径=授权，不给=不干活。"""
    monkeypatch.delenv("AGENTDESK_WORK_ROOTS", raising=False)
    assert not api_channel._root_allowed(tmp_path.resolve())

    monkeypatch.setenv("AGENTDESK_WORK_ROOTS", str(tmp_path))
    assert api_channel._root_allowed(tmp_path.resolve())
    # 子目录继承授权，兄弟目录不继承
    (tmp_path / "sub").mkdir()
    assert api_channel._root_allowed((tmp_path / "sub").resolve())
    assert not api_channel._root_allowed(tmp_path.parent.resolve())


def test_worker_scan_skips_done_and_flags_broken(tmp_path):
    from agentdesk import worker
    d = worker.dispatch_dir(tmp_path)
    d.mkdir(parents=True)
    (d / "A.order.json").write_text('{"code":"A","package":"collab/dispatch/A.md"}',
                                    encoding="utf-8")
    (d / "B.order.json").write_text("{bad", encoding="utf-8")
    assert [x["code"] for x in worker.scan(tmp_path)] == ["A", "B"]

    (d / "A.evidence.json").write_text("{}", encoding="utf-8")
    codes = [x["code"] for x in worker.scan(tmp_path)]
    assert codes == ["B"], "已有证据的工单默认跳过"
    assert worker.scan(tmp_path, include_done=True)[0]["done"] is True


def test_worker_failure_still_writes_evidence(tmp_path, monkeypatch):
    """跑挂了也必须留下可核原因，不能让卡静默停在 claimed。"""
    from agentdesk import worker
    d = worker.dispatch_dir(tmp_path)
    d.mkdir(parents=True)
    (d / "X.order.json").write_text(
        '{"code":"X","task_id":"tk-1","package":"collab/dispatch/missing.md"}',
        encoding="utf-8")
    item = [x for x in worker.scan(tmp_path) if x["code"] == "X"][0]
    res = worker.work_one(tmp_path, "ds-qa-1", item)
    assert res["ok"] is False and "工作包不存在" in res["error"]
    ev = (d / "X.evidence.json").read_text(encoding="utf-8")
    assert '"ok": false' in ev and "工作包不存在" in ev


def test_worker_dry_does_not_call_model(tmp_path, monkeypatch):
    """dry 只列清单，绝不能触发模型调用（避免盘点一次烧一次 token）。"""
    from agentdesk import worker
    d = worker.dispatch_dir(tmp_path)
    d.mkdir(parents=True)
    (d / "Y.order.json").write_text('{"code":"Y","package":"collab/dispatch/Y.md"}',
                                    encoding="utf-8")

    def boom(*a, **k):
        raise AssertionError("dry 模式不应调用 run_loop")

    monkeypatch.setattr(api_channel, "run_loop", boom)
    out = worker.work(tmp_path, "ds-qa-1", dry=True)
    assert out["ok"] is True and len(out["items"]) == 1


def test_worker_does_not_steal_others_work(tmp_path, monkeypatch):
    """多工人并发时不能抢单：assignee 是别人就跳过，空的才算公共。"""
    from agentdesk import worker
    d = worker.dispatch_dir(tmp_path)
    d.mkdir(parents=True)
    for code, assignee in (("MINE", "ds-qa-1"), ("OTHER", "ds-arch-1"), ("FREE", "")):
        (d / ("%s.order.json" % code)).write_text(json.dumps({
            "code": code, "assignee": assignee,
            "package": "collab/dispatch/%s.md" % code}), encoding="utf-8")
        (d / ("%s.md" % code)).write_text("# pkg\n", encoding="utf-8")

    mine = [x["code"] for x in worker.scan(tmp_path) if not (x.get("order") or {}).get("assignee")
            or (x.get("order") or {}).get("assignee") == "ds-qa-1"]
    assert mine == ["MINE", "FREE"], mine

    def boom(*a, **k):
        raise AssertionError("dry 不应跑模型")

    monkeypatch.setattr(api_channel, "run_loop", boom)
    a = worker.work(tmp_path, "ds-qa-1", dry=True)
    assert [x["code"] for x in a["items"]] == ["MINE", "FREE"]
    b = worker.work(tmp_path, "ds-qa-1", dry=True, any_assignee=True)
    assert [x["code"] for x in b["items"]] == ["MINE", "OTHER", "FREE"]


# ── 常驻轮询（worker.loop）：单实例 + 退出条件 ──────────────────────────
import os  # noqa: E402  (loop 测试要用 getpid 伪造活跃锁)

def _job(tmp_path, code, assignee="ds-qa-1"):
    from agentdesk import worker
    d = worker.dispatch_dir(tmp_path)
    d.mkdir(parents=True, exist_ok=True)
    (d / ("%s.order.json" % code)).write_text(json.dumps({
        "code": code, "assignee": assignee,
        "package": "collab/dispatch/%s.md" % code}), encoding="utf-8")
    (d / ("%s.md" % code)).write_text("# pkg\n", encoding="utf-8")


def test_loop_refuses_second_instance(tmp_path):
    """同工程同名工人只能有一个 loop，否则同张工单会被跑两遍、烧双份 token。"""
    from agentdesk import worker
    worker.dispatch_dir(tmp_path).mkdir(parents=True, exist_ok=True)
    # 伪造一个仍存活的 pid（用当前进程，模拟「另一个活着的工人」）
    (worker.dispatch_dir(tmp_path) / (worker.LOCK_TMPL % "ds-qa-1")).write_text(
        json.dumps({"pid": os.getpid() + 100000, "agent": "ds-qa-1"}), encoding="utf-8")

    real = worker._pid_alive
    worker._pid_alive = lambda pid: True          # 假设那个 pid 活着
    try:
        out = worker.loop(tmp_path, "ds-qa-1", interval=0, max_rounds=1)
    finally:
        worker._pid_alive = real
    assert out["ok"] is False and "已有同名工人" in out["why"]


def test_loop_reclaims_dead_lock(tmp_path, monkeypatch):
    """崩溃残留（pid 已死）要能自动接管，不能要求人工删锁。"""
    from agentdesk import worker
    worker.dispatch_dir(tmp_path).mkdir(parents=True, exist_ok=True)
    (worker.dispatch_dir(tmp_path) / (worker.LOCK_TMPL % "ds-qa-1")).write_text(
        json.dumps({"pid": 999999, "agent": "ds-qa-1"}), encoding="utf-8")
    monkeypatch.setattr(worker, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(worker, "work", lambda *a, **k: {"ok": True, "worked": 0, "skipped": 0})
    out = worker.loop(tmp_path, "ds-qa-1", interval=0, idle_exit=1, max_rounds=5)
    assert out["ok"] is True and out["why_stop"] == "连续 1 轮无活"


def test_loop_exits_when_idle(tmp_path, monkeypatch):
    from agentdesk import worker
    _job(tmp_path, "I-1")
    monkeypatch.setattr(worker, "work", lambda *a, **k: {"ok": True, "worked": 0, "skipped": 0})
    out = worker.loop(tmp_path, "ds-qa-1", interval=0, idle_exit=2, max_rounds=10)
    assert out["why_stop"] == "连续 2 轮无活" and out["rounds"] == 2


def test_loop_stops_after_max_total(tmp_path, monkeypatch):
    from agentdesk import worker
    _job(tmp_path, "M-1")
    monkeypatch.setattr(worker, "work", lambda *a, **k: {"ok": True, "worked": 1, "skipped": 0})
    out = worker.loop(tmp_path, "ds-qa-1", interval=0, max_total=2, max_rounds=10)
    assert out["why_stop"] == "已交 2 份证据" and out["worked"] == 2


def test_loop_stop_event_breaks_promptly(tmp_path, monkeypatch):
    """Ctrl+C / 停止信号必须立刻退，不能等满 interval。"""
    from agentdesk import worker
    monkeypatch.setattr(worker, "work", lambda *a, **k: {"ok": True, "worked": 0, "skipped": 0})
    ev = __import__("threading").Event()
    ev.set()
    out = worker.loop(tmp_path, "ds-qa-1", interval=30, max_rounds=10, stop_event=ev)
    assert out["why_stop"] == "收到停止信号" and out["elapsed_s"] < 5


def test_loop_releases_lock_on_exit(tmp_path, monkeypatch):
    from agentdesk import worker
    monkeypatch.setattr(worker, "work", lambda *a, **k: {"ok": True, "worked": 0, "skipped": 0})
    worker.loop(tmp_path, "ds-qa-1", interval=0, idle_exit=1, max_rounds=3)
    lock = worker.dispatch_dir(tmp_path) / (worker.LOCK_TMPL % "ds-qa-1")
    assert not lock.exists(), "退出后必须释放锁，否则下次起不来"


def test_mavis_dir_contract_channel(env):
    """马维斯走目录契约通道（2026-12-15）：dir-real 是合法 mode；绑定后状态里显示已绑定；
    它是 external，不计入 bound_web / bound_api（本产品不驱动它，只登记与审计）。"""
    registry.save_agent({"id": "mavis-1", "name": "马维斯 1 号", "role_key": "dev",
                         "kind": "external", "vendor": "mavis"})
    registry.bind("mavis-1", chat_id="collab/dispatch", mode="dir-real", site="mavis",
                  title="马维斯 1 号 · 目录契约")
    assert "dir-real" in registry.MODES
    st = state.build(probe=False)
    row = next(c for c in st["channels"] if c["id"] == "mavis-1")
    assert row["bound"] is True and row["mode"] == "dir-real"
    assert row["chat_id"] == "collab/dispatch"
    assert st["counts"]["bound_web"] == 0 and st["counts"]["bound_api"] == 0


def test_unknown_channel_mode_still_renders_as_unbound_label(env):
    """负向对照：mode 都没设的通道记录（旧数据）仍可读；dir-real 之外不冒出新的显示分支错误。"""
    registry.save_agent({"id": "mavis-1", "name": "马维斯 1 号", "role_key": "dev",
                         "kind": "external"})
    registry.bind("mavis-1", chat_id="collab/dispatch")
    st = state.build(probe=False)
    row = next(c for c in st["channels"] if c["id"] == "mavis-1")
    assert row["bound"] is True and row["mode"] == "web-real"  # bind() 的默认值


# ── 生命周期管理（2026-12-23）：九个槽位 + DeepSeek API ────────────

def _mk_slot(tmp_path, aid, vendor="mavis", status="active"):
    registry.save_agent({"id": aid, "name": "槽位 " + aid, "role_key": "dev",
                         "kind": "external", "vendor": vendor, "status": status})
    disp = tmp_path / "_runtime" / "dispatch"
    disp.mkdir(parents=True, exist_ok=True)
    (disp / "M1.md").write_text("# M1\n", encoding="utf-8")
    (tmp_path / "_runtime" / "deliveries" / "M1").mkdir(parents=True, exist_ok=True)
    registry.bind(aid, chat_id="runtime/dispatch", mode="dir-real", site=vendor,
                  dir=str(disp), title="槽位")
    return disp


def test_lifecycle_units_cover_nine_plus_api():
    ids = [u["id"] for u in lifecycle.UNITS]
    assert ids == ["mavis-1", "mavis-2", "mavis-3", "mavis-4", "mavis-5", "mavis-6",
                   "workbuddy-1", "workbuddy-2", "workbuddy-3", "deepseek-api"]
    assert len(ids) == len(set(ids)) == 10
    api = lifecycle.find_unit("api-chat")
    assert api["id"] == "deepseek-api" and api["members"] == ["api-chat", "api-reasoner"]


def test_lifecycle_start_stop_slot_and_host_note(env, tmp_path, monkeypatch):
    _mk_slot(tmp_path, "mavis-1")
    monkeypatch.setattr(lifecycle, "host_status", lambda probe=True: {
        "local": {"apps": {"mavis": {"label": "马维斯客户端", "running": True}}},
        "cloudpc": {}, "tccloud": {}})
    out = lifecycle.start("mavis-1")
    assert out["ok"] and out["state"] == "running"
    assert registry.get_agent("mavis-1")["status"] == "active"
    out2 = lifecycle.stop("mavis-1")
    assert out2["state"] == "stopped"
    assert registry.get_agent("mavis-1")["status"] == "paused"
    out3 = lifecycle.restart("mavis-1")
    assert out3["action"] == "restart" and registry.get_agent("mavis-1")["status"] == "active"


def test_lifecycle_api_unit_gates_chat(env, monkeypatch):
    """停止 deepseek-api 后 api_channel.chat 必须拒绝；启动后可对话（call 打桩，不联网）。"""
    registry.save_agent({"id": "api-chat", "name": "API 通用", "role_key": "dev",
                         "kind": "api", "vendor": "deepseek", "model": "deepseek-chat"})
    registry.save_agent({"id": "api-reasoner", "name": "API 推理", "role_key": "arch",
                         "kind": "api", "vendor": "deepseek", "model": "deepseek-reasoner"})
    registry.bind("api-chat", chat_id="api-x", mode="api-real", site="api")
    monkeypatch.setattr(api_channel, "api_key", lambda: "sk-testkey1234567890")
    monkeypatch.setattr(api_channel, "call", lambda *a, **k: ("桩回复", {"total_tokens": 3}))
    lifecycle.stop("deepseek-api")
    with pytest.raises(ValueError, match="已停止"):
        api_channel.chat("api-chat", "hi")
    lifecycle.start("deepseek-api")
    got = api_channel.chat("api-chat", "hi")
    assert got["ok"] and got["reply"] == "桩回复"


def test_lifecycle_verify_slot_writes_evidence_and_state(env, tmp_path, monkeypatch):
    _mk_slot(tmp_path, "mavis-1")
    monkeypatch.setattr(lifecycle, "host_status", lambda probe=True: {
        "local": {"apps": {"mavis": {"label": "马维斯客户端", "running": True}}},
        "cloudpc": {}, "tccloud": {}})
    out = lifecycle.verify("mavis-1")
    assert out["ok"] is True and out["passed"] == 1
    names = [c["name"] for c in out["items"][0]["checks"]]
    assert names == ["名册", "通道", "派工目录", "工作包", "交付目录", "宿主客户端"]
    rows = evidence.list_for("mavis-1")
    assert rows and rows[-1]["kind"] == "verify" and rows[-1]["ok"] is True
    st = state.build(probe=False)
    unit = next(u for u in st["lifecycle"]["units"] if u["id"] == "mavis-1")
    assert unit["state"] == "running" and unit["verify"]["ok"] is True


def test_lifecycle_verify_negative_when_host_down(env, tmp_path, monkeypatch):
    """负向对照：宿主客户端没运行 → 验证失败，不能假绿。"""
    _mk_slot(tmp_path, "mavis-1")
    monkeypatch.setattr(lifecycle, "host_status", lambda probe=True: {
        "local": {"apps": {"mavis": {"label": "马维斯客户端", "running": False}}},
        "cloudpc": {}, "tccloud": {}})
    out = lifecycle.verify("mavis-1")
    assert out["ok"] is False
    host_ck = next(c for c in out["items"][0]["checks"] if c["name"] == "宿主客户端")
    assert host_ck["ok"] is False
    assert evidence.summary("mavis-1")["state"] == "rejected"


def test_lifecycle_api_verify_with_stub(env, monkeypatch):
    registry.save_agent({"id": "api-chat", "name": "API 通用", "role_key": "dev",
                         "kind": "api", "vendor": "deepseek", "model": "deepseek-chat"})
    monkeypatch.setattr(api_channel, "api_key", lambda: "sk-testkey1234567890")
    monkeypatch.setattr(api_channel, "key_source", lambda: "env")
    monkeypatch.setattr(api_channel, "call", lambda *a, **k: ("OK", {"total_tokens": 5}))
    out = lifecycle.verify("deepseek-api")
    assert out["ok"] is True
    names = [c["name"] for c in out["items"][0]["checks"]]
    assert names == ["密钥", "deepseek-chat", "deepseek-reasoner"]


def test_lifecycle_host_stop_requires_force(env, monkeypatch):
    monkeypatch.setattr(lifecycle, "host_status", lambda probe=True: {
        "local": {"apps": {
            "mavis": {"label": "马维斯客户端", "running": True},
            "workbuddy": {"label": "WorkBuddy 客户端", "running": True}}},
        "cloudpc": {}, "tccloud": {}})
    with pytest.raises(ValueError, match="force"):
        lifecycle.host_control("mavis", "stop")
    with pytest.raises(ValueError, match="force"):
        lifecycle.host_control("workbuddy", "stop")


def test_agent_update_preserves_notes(env):
    """更新名册字段不能把正文笔记冲掉（改状态前踩过的坑）。"""
    p = paths.agents_dir() / "dev-1.md"
    p.write_text(p.read_text(encoding="utf-8") + "- 重要笔记：派工走 M1.md\n",
                 encoding="utf-8")
    registry.update_agent("dev-1", status="paused")
    txt = p.read_text(encoding="utf-8")
    assert "重要笔记：派工走 M1.md" in txt and "status: paused" in txt


# ── 启动提示词与能力规则（2026-12-23 管理画面设置）────────────

def test_launch_prompt_contains_mgmt_path_name_and_rules(env, tmp_path):
    """提示词结构：管理路径在前，下面紧跟智能体名称与能力规则，再给工作包/交付路径。"""
    disp = _mk_slot(tmp_path, "mavis-1")
    out = lifecycle.launch_prompt("mavis-1")
    p = out["prompt"]
    assert out["ok"] is True and out["custom"] is False
    assert "管理路径：" + lifecycle._winpath(disp) in p
    assert "智能体名称：马维斯 1 号（mavis-1）" in p
    assert "能力规则：" in p and "M1.md" in p
    assert "deliveries\\M1\\" in p
    assert p.index("管理路径：") < p.index("智能体名称：") < p.index("能力规则：")


def test_rules_customizable_and_prompt_follows(env, tmp_path):
    """能力规则可改：保存后提示词与投影同步更新；恢复默认回到内置模板。"""
    _mk_slot(tmp_path, "mavis-1")
    before = lifecycle.launch_prompt("mavis-1")["rules"]
    custom = "先读工作包\n只改独占范围；\n不代 owner 决策"
    res = lifecycle.set_rules("mavis-1", custom)
    assert res["ok"] and res["custom"] is True and res["rules"] == custom
    p = lifecycle.launch_prompt("mavis-1")["prompt"]
    assert "只改独占范围；" in p and before.split("\n")[0] not in p
    st = state.build(probe=False)
    u = next(x for x in st["lifecycle"]["units"] if x["id"] == "mavis-1")
    assert u["rules_custom"] is True and "只改独占范围；" in u["prompt"]
    res2 = lifecycle.set_rules("mavis-1", "", reset=True)
    assert res2["custom"] is False
    assert res2["rules"] == lifecycle.default_rules(lifecycle.find_unit("mavis-1"))
    assert "独占写范围" in lifecycle.launch_prompt("mavis-1")["prompt"]


def test_launch_prompt_tccloud_uses_remote_dir_not_l_drive(env):
    """腾讯云看不到 L 盘：提示词里的管理路径与交付路径必须走 C:/rhgc/w3，不出现 L 盘路径。"""
    p = lifecycle.launch_prompt("workbuddy-3")["prompt"]
    assert "管理路径：C:\\rhgc\\w3" in p
    assert "C:\\rhgc\\w3\\inbox\\WB3.md" in p and "C:\\rhgc\\w3\\outbox\\" in p
    assert "L:\\" not in p and "L:/" not in p


def test_launch_prompt_cloudpc_shows_z_drive(env, tmp_path):
    """移动云电脑 4~6 号（及 W2）：同一共享盘在云电脑上是 Z:，提示词里的路径必须全部写 Z:。"""
    for uid in ("mavis-4", "mavis-5", "mavis-6", "workbuddy-2"):
        p = lifecycle.launch_prompt(uid)["prompt"]
        assert "管理路径：Z:\\" in p and "Z:\\githubworkspace" in p
        assert "L:\\" not in p and "L:/" not in p
        assert ("%s.md" % lifecycle.find_unit(uid)["package"]) in p
        assert "交付目录：Z:\\" in p
    # 本机槽位保持 L:，不受映射影响
    p1 = lifecycle.launch_prompt("mavis-1")["prompt"]
    assert "管理路径：L:\\" in p1 and "Z:\\" not in p1


def test_launch_prompt_api_unit_lists_members_and_models(env):
    p = lifecycle.launch_prompt("deepseek-api")["prompt"]
    assert "智能体名称：DeepSeek API（api-chat / api-reasoner）" in p
    assert "deepseek-chat" in p and "deepseek-reasoner" in p
    assert "api_chat" in p


def test_set_rules_rejects_unknown_unit(env):
    with pytest.raises(ValueError):
        lifecycle.set_rules("nope", "x")
    with pytest.raises(ValueError):
        lifecycle.launch_prompt("nope")


# ── MCP stdio 服务（2026-12-23）：给马维斯等 MCP 客户端接入 ──────────

def _stub_hosts(monkeypatch, running=True):
    monkeypatch.setattr(lifecycle, "host_status", lambda probe=True: {
        "local": {"key": "local", "name": "本机", "probed": True, "apps": {
            "mavis": {"label": "马维斯客户端", "running": running, "procs": [], "probed": True},
            "workbuddy": {"label": "WorkBuddy 客户端", "running": running,
                          "procs": [], "probed": True}}},
        "cloudpc": {}, "tccloud": {}})


def test_mcp_protocol_initialize_tools_list_and_errors(env):
    """initialize 回显协议版本；tools/list 暴露 8 个工具；通知不回应；未知方法报 -32601。"""
    init = mcp_server.handle_message({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2024-11-05", "capacities": {},
                   "clientInfo": {"name": "test", "version": "1"}}})
    res = init["result"]
    assert res["protocolVersion"] == "2024-11-05"
    assert res["serverInfo"]["name"] == "agentdesk"
    assert "tools" in res["capabilities"]
    assert mcp_server.handle_message(
        {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tl = mcp_server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [t["name"] for t in tl["result"]["tools"]]
    assert names == ["lifecycle_list", "lifecycle_verify", "lifecycle_start",
                     "lifecycle_stop", "lifecycle_restart", "lifecycle_prompt",
                     "lifecycle_set_rules", "host_control"]
    assert all(t["inputSchema"]["type"] == "object" for t in tl["result"]["tools"])
    bad = mcp_server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "nope/method"})
    assert bad["error"]["code"] == -32601
    assert mcp_server.handle_message({"jsonrpc": "2.0", "id": 4, "method": "ping"})["result"] == {}


def test_mcp_tools_drive_lifecycle_prompt_rules_and_audit(env, tmp_path, monkeypatch):
    """MCP 工具与画面/CLI 同源：停止→paused、规则写进提示词、重置回默认、启动→running、落审计。"""
    _mk_slot(tmp_path, "mavis-1")
    _stub_hosts(monkeypatch, running=True)
    r = mcp_server.call_tool("lifecycle_list", {"probe": False})
    j = json.loads(r["content"][0]["text"])
    assert j["counts"]["total"] == 10 and len(j["units"]) == 10 and not r.get("isError")

    r = mcp_server.call_tool("lifecycle_stop", {"id": "mavis-1"})
    assert json.loads(r["content"][0]["text"])["state"] == "stopped"
    assert registry.get_agent("mavis-1")["status"] == "paused"

    r = mcp_server.call_tool("lifecycle_prompt", {"id": "mavis-1"})
    txt = r["content"][0]["text"]
    assert txt.startswith("【启动提示词 ·") and "管理路径：" in txt

    r = mcp_server.call_tool("lifecycle_set_rules",
                             {"id": "mavis-1", "rules": "MCP 自定义规则一行"})
    j = json.loads(r["content"][0]["text"])
    assert j["custom"] is True and "MCP 自定义规则一行" in j["rules"]
    txt2 = mcp_server.call_tool("lifecycle_prompt", {"id": "mavis-1"})["content"][0]["text"]
    assert "MCP 自定义规则一行" in txt2
    r = mcp_server.call_tool("lifecycle_set_rules", {"id": "mavis-1", "reset": True})
    assert json.loads(r["content"][0]["text"])["custom"] is False

    r = mcp_server.call_tool("lifecycle_start", {"id": "mavis-1"})
    assert json.loads(r["content"][0]["text"])["state"] == "running"
    assert registry.get_agent("mavis-1")["status"] == "active"

    rows = [json.loads(x) for x in
            (tmp_path / "data" / "mcp_calls.jsonl").read_text(encoding="utf-8").splitlines()]
    tools = [x["tool"] for x in rows]
    assert "lifecycle_stop" in tools and "lifecycle_start" in tools and "lifecycle_prompt" in tools
    assert all(x["ok"] is True for x in rows)
    assert all("MCP 自定义规则一行" not in json.dumps(x, ensure_ascii=False) for x in rows)


def test_mcp_host_stop_needs_force_and_unknown_tool_is_error(env, monkeypatch):
    _stub_hosts(monkeypatch, running=True)
    r = mcp_server.call_tool("host_control", {"vendor": "mavis", "action": "stop"})
    assert r.get("isError") is True and "force" in r["content"][0]["text"]
    r = mcp_server.call_tool("host_control", {"vendor": "mavis", "action": "start"})
    assert not r.get("isError") and json.loads(r["content"][0]["text"])["running"] is True
    r = mcp_server.call_tool("nope", {})
    assert r.get("isError") is True and "未知工具" in r["content"][0]["text"]
    r = mcp_server.call_tool("lifecycle_stop", {})
    assert r.get("isError") is True and "需要单元 id" in r["content"][0]["text"]


def test_mcp_serve_stdio_loop_clean_protocol(env):
    """serve() 的 stdout 只能是 JSON-RPC 行：通知不回、请求逐条有序回、坏 JSON 报 -32700。"""
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "lifecycle_list", "arguments": {"probe": False}}},
    ]
    inp = io.StringIO("\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n")
    out = io.StringIO()
    assert mcp_server.serve(stdin=inp, stdout=out) == 0
    rows = [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]
    assert [x["id"] for x in rows] == [1, 2, 3]
    assert rows[2]["result"]["content"][0]["text"]

    out2 = io.StringIO()
    mcp_server.serve(stdin=io.StringIO("{not json\n"), stdout=out2)
    assert json.loads(out2.getvalue())["error"]["code"] == -32700
