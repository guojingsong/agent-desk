# -*- coding: utf-8 -*-
"""冷启动端到端验收（可复跑证据，全部离线）。

从**空的临时数据根**开始：不读用户真实 data/、不读真实密钥、不连外网、不碰浏览器，
只用 127.0.0.1 上的真实 HTTP 请求验证服务形状、动作通路与三道闸。

    PYTHONPATH=src python tools/e2e_coldstart.py     # 全通过 rc=0，否则 rc=1

判据对应 README §8 的 AC-04 / AC-05 / AC-08。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# 关键：先指向空临时根、清掉真实凭据，再 import 业务模块
_TMP = tempfile.TemporaryDirectory(prefix="agentdesk-e2e-")
os.environ["AGENTDESK_ROOT"] = _TMP.name
os.environ.pop("DEEPSEEK_API_KEY", None)

from agentdesk import paths, registry, server as srv  # noqa: E402


def req(url: str, method: str = "GET", body: dict = None, token: str = ""):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Console-Token"] = token
    r = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, (exc.read().decode("utf-8") or "{}")


def start(writable: bool):
    s = srv.make_server("127.0.0.1", 0,
                        token=("tk-e2e" if writable else ""),
                        allow_write=writable, lan=False)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    return s, "http://127.0.0.1:%d" % s.server_address[1]


RESULTS = []


def ck(ok: bool, name: str, detail: str = "") -> None:
    RESULTS.append(bool(ok))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                           ("  — " + detail) if detail else ""))


def jget(base, path):
    code, body = req(base + path)
    try:
        return code, json.loads(body)
    except ValueError:
        return code, {}


def main() -> int:
    print("=" * 74)
    print("元工具-AgentDesk 冷启动端到端（空根 / 无凭据 / 无外网 / 无浏览器）")
    print("  临时根：%s" % _TMP.name)
    print("=" * 74)

    paths.ensure()
    registry.save_agent({"id": "dev-1", "name": "开发一号", "role_key": "dev",
                         "model": "deepseek-chat", "capabilities": ["code"]})
    ck(len(registry.load_agents()) == 1, "空根建名册", "1 条")

    rw, rw_url = start(True)
    ro, ro_url = start(False)          # 两个实例并存：验证配置不互串
    try:
        code, st = jget(rw_url, "/api/state")
        ck(code == 200 and st.get("counts", {}).get("agents") == 1
           and st.get("writable") is True, "GET /api/state（读写实例）",
           "HTTP %d, agents=%s, writable=%s"
           % (code, st.get("counts", {}).get("agents"), st.get("writable")))
        need = {"product", "agents", "channels", "roles", "sessions", "artifacts",
                "trace", "many", "api", "browser", "counts", "writable"}
        ck(need <= set(st), "AC-04 投影顶层字段齐全",
           "缺：%s" % "/".join(sorted(need - set(st))) if need - set(st) else "12/12")

        code, html = req(rw_url + "/")
        ck(code == 200 and "元工具-AgentDesk" in html and 'id="ro-banner"' not in html,
           "GET / 读写页面（无只读横幅）", "HTTP %d" % code)

        code, resp = req(rw_url + "/api/action", "POST",
                         {"action": "many_status", "params": {}})
        body = json.loads(resp)
        ck(code == 403 and body.get("why") == "token", "AC-05 无 token POST 被拒",
           "HTTP %d, why=%s" % (code, body.get("why")))

        code, resp = req(rw_url + "/api/action", "POST",
                         {"action": "many_status", "params": {}}, token="tk-e2e")
        ck(code == 200 and json.loads(resp).get("ok") is True,
           "带 token POST 放行", "HTTP %d" % code)

        code, resp = req(rw_url + "/api/action", "POST",
                         {"action": "agent_save", "params": {"id": "qa-1", "name": "测试一号",
                                                             "role_key": "qa"}}, token="tk-e2e")
        ck(code == 200 and json.loads(resp).get("ok") is True, "写动作 agent_save 生效",
           "HTTP %d" % code)

        code, resp = req(rw_url + "/api/action", "POST",
                         {"action": "web_bind", "params": {"id": "dev-1",
                                                           "chat_id": "abcdef123456"}},
                         token="tk-e2e")
        ck(code == 200 and json.loads(resp).get("ok") is True, "写动作 web_bind 生效",
           "HTTP %d" % code)
        _, st2 = jget(rw_url, "/api/state")
        ck(st2.get("counts", {}).get("bound_web") == 1, "绑定进入只读投影",
           "bound_web=%s" % st2.get("counts", {}).get("bound_web"))

        code, resp = req(rw_url + "/api/action", "POST",
                         {"action": "artifact_write", "params": {"id": "dev-1",
                                                                 "title": "t", "text": "x",
                                                                 "dry": True}}, token="tk-e2e")
        ck(code == 200 and json.loads(resp).get("mode") == "dry",
           "产物落盘 dry-run 不写真文件", "HTTP %d" % code)

        code, resp = req(rw_url + "/api/action", "POST",
                         {"action": "web_unbind", "params": {"id": "dev-1"}}, token="tk-e2e")
        ck(code == 200, "写动作 web_unbind 生效", "HTTP %d" % code)

        code, resp = req(rw_url + "/api/action", "POST",
                         {"action": "no_such_action", "params": {}}, token="tk-e2e")
        ck(code == 400 and "未知动作" in json.loads(resp).get("why", ""),
           "未知动作明确 400，不静默", "HTTP %d" % code)

        # 只读实例（与读写实例同时存活）
        code, ro_st = jget(ro_url, "/api/state")
        ck(code == 200 and ro_st.get("writable") is False,
           "AC-08 只读实例投影 writable=false", "writable=%s" % ro_st.get("writable"))
        _, ro_html = req(ro_url + "/")
        ck('id="ro-banner"' in ro_html, "AC-08 只读页面显示横幅")
        code, resp = req(ro_url + "/api/action", "POST",
                         {"action": "many_status", "params": {}}, token="tk-e2e")
        ck(code == 403 and json.loads(resp).get("why") == "read-only",
           "AC-08 只读实例 POST 一律 403", "HTTP %d" % code)
        # 回查读写实例未被只读实例污染（配置若挂类属性会在这里暴露）
        _, st3 = jget(rw_url, "/api/state")
        ck(st3.get("writable") is True, "两实例配置隔离，读写实例未被污染",
           "writable=%s" % st3.get("writable"))

        try:
            srv.make_server("127.0.0.1", 0, token="", allow_write=True, lan=True).server_close()
            ck(False, "AC-06 --lan 缺 token 应拒绝启动")
        except ValueError:
            ck(True, "AC-06 --lan 缺 token 拒绝启动")
    finally:
        for s in (rw, ro):
            s.shutdown()
            s.server_close()
        _TMP.cleanup()

    bad = RESULTS.count(False)
    print("\n通过 %d 项，失败 %d 项" % (len(RESULTS) - bad, bad))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
