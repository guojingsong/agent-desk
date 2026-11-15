# -*- coding: utf-8 -*-
"""HTTP 服务 —— 两个端点 + 三道闸。

端点（与 V1.0 保持同一形状，便于人迁移习惯）：
    GET  /api/state   只读投影，页面同源数据
    GET  /            单页管理界面
    POST /api/action  受控写：{"action": "...", "params": {...}}

三道闸（V1.0 实战验证过，退回任意一道都等于自造漏洞）：
    ① 默认只绑回环；`--lan` 必须同时给 `--token`，否则启动即报错（不静默放开）
    ② POST 校验 `X-Console-Token`；LAN 模式下未带令牌的页面只读
    ③ POST 校验 `Host` 是 IP 字面量或 localhost（防 DNS rebinding）

错误处理原则：内部异常一律转 JSON 并截断到 200 字符；不回显堆栈，
不把绝对路径与密钥带进响应。
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import api_channel, paths, registry, state, web_channel

MAX_BODY = 65536


# ── 动作表 ───────────────────────────────────────────────

def _p(params: dict, key: str, default=""):
    v = params.get(key)
    return default if v is None else v


def _bool(params: dict, key: str, default: bool = False) -> bool:
    v = params.get(key)
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def act_agent_save(params: dict) -> dict:
    return {"ok": True, "agent": registry.save_agent({
        "id": _p(params, "id"), "name": _p(params, "name"),
        "role_key": _p(params, "role_key"), "model": _p(params, "model"),
        "site": _p(params, "site") or "deepseek",
        "capabilities": params.get("capabilities") or [],
        "status": _p(params, "status") or "active", "note": _p(params, "note"),
    })}


def act_web_activate(params: dict) -> dict:
    return web_channel.activate(str(_p(params, "id")), prompt=str(_p(params, "prompt")),
                                role_key=str(_p(params, "role_key")),
                                dry=_bool(params, "dry", False),
                                wait=float(_p(params, "wait") or 0))


def act_web_bind(params: dict) -> dict:
    return web_channel.bind_manual(str(_p(params, "id")), str(_p(params, "chat_id")),
                                   url=str(_p(params, "url")), title=str(_p(params, "title")),
                                   role_key=str(_p(params, "role_key")),
                                   prompt=str(_p(params, "prompt")))


def act_web_unbind(params: dict) -> dict:
    return {"ok": True, "channel": web_channel.unbind(str(_p(params, "id")))}


def act_web_send(params: dict) -> dict:
    return web_channel.send(str(_p(params, "id")), str(_p(params, "text")))


def act_web_send_wait(params: dict) -> dict:
    return web_channel.send_wait(str(_p(params, "id")), str(_p(params, "text")),
                                 wait=float(_p(params, "wait") or web_channel.DEFAULT_WAIT))


def act_web_pull(params: dict) -> dict:
    return web_channel.pull(str(_p(params, "id")), limit=int(_p(params, "limit") or 20000))


def act_web_rebuild(params: dict) -> dict:
    return web_channel.rebuild(str(_p(params, "id")))


def act_web_health(params: dict) -> dict:
    return web_channel.health(str(_p(params, "id")))


def act_artifact_write(params: dict) -> dict:
    return web_channel.to_artifact(str(_p(params, "id")), title=str(_p(params, "title")),
                                   text=str(_p(params, "text")),
                                   dry=_bool(params, "dry", True))


def act_many_send(params: dict) -> dict:
    return web_channel.send_many(params.get("ids") or [], str(_p(params, "text")),
                                 wait=float(_p(params, "wait") or web_channel.DEFAULT_WAIT),
                                 dry=_bool(params, "dry", False))


def act_many_status(params: dict) -> dict:
    return web_channel.send_many_status()


def act_api_status(params: dict) -> dict:
    return api_channel.status()


def act_api_activate(params: dict) -> dict:
    return api_channel.activate(str(_p(params, "id")), model=str(_p(params, "model") or ""),
                                max_tokens=int(_p(params, "max_tokens") or 0))


def act_api_restore(params: dict) -> dict:
    return api_channel.restore_web(str(_p(params, "id")))


def act_api_chat(params: dict) -> dict:
    return api_channel.chat(str(_p(params, "id")), str(_p(params, "text")),
                            wait=float(_p(params, "wait") or 120))


def act_loop_run(params: dict) -> dict:
    return api_channel.run_loop(str(_p(params, "id")), str(_p(params, "task")),
                                allow_write=_bool(params, "allow_write", True),
                                max_steps=int(_p(params, "max_steps") or 0),
                                root=str(_p(params, "root")),
                                model=str(_p(params, "model") or ""))


def act_loop_runs(params: dict) -> dict:
    return api_channel.list_runs(str(_p(params, "id")))


ACTIONS = {
    "agent_save": act_agent_save,
    "web_activate": act_web_activate,
    "web_bind": act_web_bind,
    "web_unbind": act_web_unbind,
    "web_send": act_web_send,
    "web_send_wait": act_web_send_wait,
    "web_pull": act_web_pull,
    "web_rebuild": act_web_rebuild,
    "web_health": act_web_health,
    "artifact_write": act_artifact_write,
    "many_send": act_many_send,
    "many_status": act_many_status,
    "api_status": act_api_status,
    "api_activate": act_api_activate,
    "api_restore": act_api_restore,
    "api_chat": act_api_chat,
    "loop_run": act_loop_run,
    "loop_runs": act_loop_runs,
}


def apply_action(name: str, params: dict) -> dict:
    fn = ACTIONS.get(name)
    if fn is None:
        raise KeyError("未知动作：%s（可选：%s）" % (name, "/".join(sorted(ACTIONS))))
    if params is not None and not isinstance(params, dict):
        raise TypeError("params 必须是对象")
    return fn(params or {})


# ── HTTP ─────────────────────────────────────────────────

def host_ok(host: str) -> bool:
    """只接受 IP 字面量与 localhost：挡 DNS rebinding。"""
    h = str(host or "").strip().strip("[]")
    if not h:
        return False
    if h.lower() in ("localhost",):
        return True
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentDesk/0.1"
    protocol_version = "HTTP/1.1"

    # 配置挂在 server 实例上，不挂类属性：同进程起多个服务实例时不能互相覆盖。
    @property
    def token(self):
        return getattr(self.server, "desk_token", "")

    @property
    def allow_write(self):
        return getattr(self.server, "desk_allow_write", True)

    @property
    def lan(self):
        return getattr(self.server, "desk_lan", False)

    def log_message(self, *a):  # 不往 stderr 刷访问日志
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, code: int, obj: dict) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        tab = (q.get("tab", [""])[0] or "")[:2]
        aid = q.get("a", [""])[0]
        if u.path.startswith("/api/state"):
            return self._json(200, state.build(tab=tab, agent_id=aid,
                                               writable=self.allow_write))
        if u.path in ("/", "/index.html"):
            from . import ui
            st = state.build(tab=tab, agent_id=aid, writable=self.allow_write)
            is_loop = self.client_address[0] in ("127.0.0.1", "::1")
            tok = self.token if (self.allow_write and (is_loop or not self.lan)) else ""
            return self._send(200, ui.render(st, token=tok).encode("utf-8"),
                              "text/html; charset=utf-8")
        return self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if not self.allow_write:
            return self._json(403, {"ok": False, "why": "read-only"})
        if self.path != "/api/action":
            return self._json(404, {"ok": False, "why": "not found"})
        got = self.headers.get("X-Console-Token") or ""
        if not hmac.compare_digest(got, self.token or ""):
            return self._json(403, {"ok": False, "why": "token"})
        if not host_ok((self.headers.get("Host") or "").split(":")[0]):
            return self._json(403, {"ok": False, "why": "bad host (ip literal required)"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(min(n, MAX_BODY)) or b"{}")
            out = apply_action(str(payload.get("action") or ""), payload.get("params") or {})
            return self._json(200, {"ok": True, **out})
        except (ValueError, KeyError, TypeError) as exc:
            return self._json(400, {"ok": False, "why": str(exc)[:200]})
        except Exception as exc:  # noqa: BLE001 - 处理函数内部错误也要回 JSON
            return self._json(500, {"ok": False, "why": type(exc).__name__ + ": " + str(exc)[:180]})


def make_server(host: str = "127.0.0.1", port: int = 8791, token: str = "",
                allow_write: bool = True, lan: bool = False) -> ThreadingHTTPServer:
    if lan and not token:
        raise ValueError("--lan 必须同时给 --token：否则局域网内任何人都能写")
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.desk_token = token
    srv.desk_allow_write = bool(allow_write)
    srv.desk_lan = bool(lan)
    srv.daemon_threads = True
    return srv


def serve(host: str, port: int, token: str, allow_write: bool, lan: bool,
          port_retry: int = 10) -> None:
    """启动服务。端口被占时自动往后找一个（并打印实际端口）。"""
    last = None
    for i in range(max(1, port_retry)):
        p = port + i
        try:
            srv = make_server(host, p, token=token, allow_write=allow_write, lan=lan)
        except OSError as exc:
            last = exc
            continue
        url = "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "::") else host, p)
        print("元工具-AgentDesk 管理台：%s" % url)
        print("  只读投影 + 受控写；写动作需要令牌（已内嵌本地页面）")
        print("  Ctrl+C 停止")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("\n已停止")
        finally:
            srv.server_close()
        return
    raise SystemExit("端口 %d..%d 都不可用：%s" % (port, port + port_retry - 1, last))


def new_token() -> str:
    return secrets.token_urlsafe(18)
