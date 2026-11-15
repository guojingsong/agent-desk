# -*- coding: utf-8 -*-
"""全离线测试：不连浏览器、不联网、不读真实凭据。

浏览器侧用假 CDP 模块注入（`web_channel.set_cdp`），只验证「接线与落盘」是否正确；
页面选择器是否还对得上真实站点，必须在有登录态的真浏览器里验，不在本文件职责内。
"""

from __future__ import annotations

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

from agentdesk import api_channel, paths, registry, state, ui, web_channel  # noqa: E402
from agentdesk import server as srv  # noqa: E402


# ── 夹具 ─────────────────────────────────────────────────

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """每个用例一个临时根：不碰用户真实 data/。"""
    monkeypatch.setenv(paths.ENV_ROOT, str(tmp_path))
    paths.ensure()
    registry.save_agent({"id": "dev-1", "name": "开发一号", "role_key": "dev",
                         "model": "deepseek-chat", "capabilities": ["code"],
                         "note": "只改 data/work 内的文件"})
    yield tmp_path


class FakeSession:
    """假 CDP 会话：按脚本特征分派，模拟网页版页面的几个关键读取。"""

    url = "https://chat.deepseek.com/a/chat/s/fakechat123456"
    reply = "结论：按计划推进。\n\n```py\nprint(1)\n```"

    def __init__(self, port=9222, ws_url="", timeout=8.0, match=""):
        self.port, self.match, self.closed = port, match, False
        self.filled = ""
        self.pressed = 0

    def eval(self, expr, timeout=0):
        e = str(expr)
        if "location.href" in e:
            return self.url
        if "setter.call" in e or "innerText = txt" in e:      # 填表
            self.filled = e
            return "textarea"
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
    monkeypatch.setattr(web_channel, "wait_reply",
                        lambda *a, **k: {"reply": "桩回复", "stable": True, "waited": 0})
    monkeypatch.setattr(web_channel, "send_many",
                        lambda *a, **k: {"ok": True, "dry": True, "results": []})
    monkeypatch.setattr(api_channel, "api_key", lambda: "sk-testkey1234567890")
    monkeypatch.setattr(api_channel, "call", lambda *a, **k: ("桩回复", {}))
    monkeypatch.setattr(api_channel.agentloop, "run",
                        lambda *a, **k: {"ok": True, "final": "", "steps": []})

    steps = [
        ("agent_save", {"id": "qa-9", "name": "全表", "role_key": "qa"}),
        ("many_status", {}),
        ("api_status", {}),
        ("loop_runs", {"id": "dev-1"}),
        ("web_bind", {"id": "dev-1", "chat_id": "abcdef123456"}),
        ("web_pull", {"id": "dev-1"}),
        ("web_health", {"id": "dev-1"}),
        ("web_send", {"id": "dev-1", "text": "ping"}),
        ("web_send_wait", {"id": "dev-1", "text": "ping", "wait": 0}),
        ("artifact_write", {"id": "dev-1", "title": "t", "text": "x", "dry": True}),
        ("web_rebuild", {"id": "dev-1"}),
        ("many_send", {"ids": [], "text": "x", "dry": True, "wait": 0}),
        ("api_activate", {"id": "dev-1"}),
        ("api_chat", {"id": "dev-1", "text": "ping", "wait": 0}),
        ("loop_run", {"id": "dev-1", "task": "x", "root": ""}),
        ("api_restore", {"id": "dev-1"}),
        ("web_unbind", {"id": "dev-1"}),
        ("web_activate", {"id": "dev-1", "dry": True, "wait": 0}),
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
