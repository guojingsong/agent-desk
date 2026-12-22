# -*- coding: utf-8 -*-
"""HTTP 服务 —— 两个端点 + 三道闸。

端点（与 V1.0 保持同一形状，便于人迁移习惯）：
    GET  /api/state   只读投影，页面同源数据
    GET  /            单页管理界面
    POST /api/action  受控写：{"action": "...", "params": {...}}

三道闸（V1.0 实战验证过，退回任意一道都等于自造漏洞）：
    ① 默认绑 0.0.0.0（局域网可访问）；`--lan` 必须同时给 `--token`，否则启动即报错（不静默放开）
    ② POST 校验 `X-Console-Token`；局域网内打开页面会拿到内嵌令牌，可写）
    ③ POST 校验 `Host` 是 IP 字面量或 localhost（防 DNS rebinding）

错误处理原则：内部异常一律转 JSON 并截断到 200 字符；不回显堆栈，
不把绝对路径与密钥带进响应。
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import os
import secrets
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import (api_channel, catalog, evidence, lifecycle, parsers, paths, patterns,
               registry, settings, state, web_channel)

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
        "kind": params.get("kind") or "web",
        "vendor": _p(params, "vendor"),
        "instance_of": _p(params, "instance_of"),
        "capabilities": params.get("capabilities") or [],
        "functions": params.get("functions") or [],
        "status": _p(params, "status") or "active", "note": _p(params, "note"),
    })}


def act_agent_update(params: dict) -> dict:
    """局部更新：状态 / 类型 / 分身归属 / 特别功能 / 约束。未给的字段不动。"""
    aid = str(_p(params, "id"))
    fields = {k: params[k] for k in
              ("status", "kind", "vendor", "instance_of", "functions",
               "role_key", "name", "note", "capabilities")
              if k in params and params[k] is not None}
    if not fields:
        raise ValueError("没有要更新的字段")
    return {"ok": True, "agent": registry.update_agent(aid, **fields)}


def act_settings_get(params: dict) -> dict:
    return settings.load(str(_p(params, "id")))


def act_settings_save(params: dict) -> dict:
    aid = str(_p(params, "id"))
    data = {
        "special": params.get("special") or [],
        "params": params.get("params") or {},
        "limits": params.get("limits") or {},
        "note": params.get("note") or "",
    }
    return {"ok": True, "settings": settings.save(aid, data)}


def act_agent_clone(params: dict) -> dict:
    """按已有执行体生成一个分身：复制角色/类型/能力/设定，instance_of 指向基础体。"""
    base = registry.get_agent(str(_p(params, "base")))
    new_id = str(_p(params, "id"))
    if not new_id:
        raise ValueError("分身必须有新 id")
    src = settings.load(base["id"])
    row = registry.save_agent({
        "id": new_id,
        "name": _p(params, "name") or (base["name"] + " 分身"),
        "role_key": base["role_key"], "model": base["model"], "site": base["site"],
        "kind": base["kind"], "vendor": base["vendor"],
        "instance_of": base.get("instance_of") or base["id"],
        "capabilities": base.get("capabilities") or [],
        "functions": base.get("functions") or [],
        "status": "standby", "note": "由 %s 复制（分身）" % base["id"],
    })
    settings.save(new_id, {"special": src.get("special") or [],
                           "params": src.get("params") or {},
                           "limits": src.get("limits") or {},
                           "note": src.get("note") or ""})
    return {"ok": True, "agent": row, "base": base["id"]}


def act_api_agent_add(params: dict) -> dict:
    """界面新建 API 执行体：先入名册，再尝试切 API 通道；无 key 时如实回报，不删名册。"""
    aid = str(_p(params, "id"))
    model = str(_p(params, "model") or "deepseek-chat")
    row = registry.save_agent({
        "id": aid, "name": _p(params, "name") or aid,
        "role_key": _p(params, "role_key") or "dev",
        "model": model, "site": "api", "kind": "api", "vendor": "deepseek",
        "capabilities": params.get("capabilities") or ["chat"],
        "status": "active", "note": _p(params, "note") or "API 执行体（界面新建）",
    })
    try:
        ch = api_channel.activate(aid, model=model)
        return {"ok": True, "agent": row, "api": ch}
    except ValueError as exc:
        return {"ok": True, "agent": row,
                "api": {"ok": False, "why": str(exc)[:200],
                        "note": "名册已建；设置 DEEPSEEK_API_KEY 后再切 API 通道"}}


def act_web_chats(params: dict) -> dict:
    return web_channel.list_chats(int(_p(params, "limit") or 200))


def act_catalog(params: dict) -> dict:
    return {"ok": True, "sites": catalog.all_sites(),
            "verified": catalog.verified_ids()}


def act_parser_get(params: dict) -> dict:
    return parsers.load(str(_p(params, "site")))


def act_parser_save(params: dict) -> dict:
    site = str(_p(params, "site"))
    data = {"selectors": params.get("selectors") or {},
            "note": params.get("note") or ""}
    return {"ok": True, "parser": parsers.save(site, data)}


def act_parser_probe(params: dict) -> dict:
    return parsers.probe(str(_p(params, "site")),
                         int(_p(params, "port") or 0))


def act_parsers_list(params: dict) -> dict:
    return {"ok": True, "items": parsers.summary()}


def act_evidence_list(params: dict) -> dict:
    aid = str(_p(params, "id"))
    if not aid:
        return {"ok": True, "items": evidence.all_summaries()}
    return {"ok": True, "id": aid, "summary": evidence.summary(aid),
            "items": evidence.list_for(aid, limit=int(_p(params, "limit") or 50))}


def act_evidence_add(params: dict) -> dict:
    """人工补一条证据（比如在页面上看到回复但没走通道）。

    `ok` 必须显式给：不接受「默认成功」——那会让证据链变成许愿池。
    """
    if "ok" not in params or not isinstance(params.get("ok"), bool):
        raise ValueError("evidence_add 必须显式给 ok=true/false")
    row = evidence.add(str(_p(params, "id")), str(_p(params, "kind") or "manual"),
                       params["ok"], locator=str(_p(params, "locator")),
                       quote=str(_p(params, "quote")),
                       note=str(_p(params, "note")),
                       site=str(_p(params, "site")))
    return {"ok": True, "evidence": row,
            "summary": evidence.summary(str(_p(params, "id")))}


def act_patterns_list(params: dict) -> dict:
    return {"ok": True, "items": patterns.all_patterns()}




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


def act_web_preflight(params: dict) -> dict:
    ids = params.get("ids") or []
    return web_channel.preflight(ids if isinstance(ids, list) else str(ids))


def act_artifact_write(params: dict) -> dict:
    return web_channel.to_artifact(str(_p(params, "id")), title=str(_p(params, "title")),
                                   text=str(_p(params, "text")),
                                   dry=_bool(params, "dry", True))


# 只读预览：白名单是 data/ 下的三个落盘目录，别的一律不读。
PREVIEW_DIRS = ("artifacts", "sessions", "trace")
PREVIEW_MAX_BYTES = 1024 * 1024


def act_file_read(params: dict) -> dict:
    """只读预览一个落盘文件（产物 / 会话 / 痕迹）。

    三道限制缺一不可：
      ① 目录白名单：解析后必须落在 data/{artifacts,sessions,trace} 之下；
      ② resolve 后再判：`../`、符号链接都按真实路径算，逃不出去；
      ③ 大小上限：超过 1 MiB 不返回，避免一个预览把服务拖住。
    不做扩展名白名单——按目录授权比按扩展名更可靠。
    """
    rel = str(_p(params, "path") or "").strip()
    if not rel:
        raise ValueError("缺少 path")
    root = paths.root().resolve()
    cand = Path(rel)
    if not cand.is_absolute():
        norm = rel.replace("\\", "/")
        cand = (root / rel) if norm.startswith("data/") else (root / "data" / rel)
    rp = cand.resolve()
    allowed = [(root / "data" / d).resolve() for d in PREVIEW_DIRS]
    inside = any(rp == d or str(rp).startswith(str(d) + os.sep) for d in allowed)
    if not inside:
        raise ValueError("只允许读取 data/artifacts、data/sessions、data/trace 下的文件")
    if not rp.is_file():
        raise ValueError("文件不存在")
    size = rp.stat().st_size
    if size > PREVIEW_MAX_BYTES:
        raise ValueError("文件超过 1 MiB，不预览（大小 %d 字节）" % size)
    text = rp.read_text(encoding="utf-8", errors="replace")
    return {"ok": True, "name": rp.name, "bytes": size,
            "rel": str(rp.relative_to(root)).replace("\\", "/"), "text": text}


def act_many_send(params: dict) -> dict:
    return web_channel.send_many(params.get("ids") or [], str(_p(params, "text")),
                                 wait=float(_p(params, "wait") or web_channel.DEFAULT_WAIT),
                                 dry=_bool(params, "dry", False),
                                 preflight_first=_bool(params, "preflight", True),
                                 retries=int(_p(params, "retries") or 1))


def act_many_status(params: dict) -> dict:
    return web_channel.send_many_status()


def act_many_history(params: dict) -> dict:
    return web_channel.many_history(int(_p(params, "limit") or 20))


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


# ── 生命周期（九个槽位 + DeepSeek API，2026-12-23）────────────

def act_lifecycle_list(params: dict) -> dict:
    return {"ok": True, "lifecycle": lifecycle.summary(probe=True)}


def act_lifecycle_start(params: dict) -> dict:
    return lifecycle.start(str(_p(params, "id")))


def act_lifecycle_stop(params: dict) -> dict:
    return lifecycle.stop(str(_p(params, "id")))


def act_lifecycle_restart(params: dict) -> dict:
    return lifecycle.restart(str(_p(params, "id")))


def act_lifecycle_verify(params: dict) -> dict:
    return lifecycle.verify(str(_p(params, "id") or "all"))


def act_host_control(params: dict) -> dict:
    return lifecycle.host_control(str(_p(params, "vendor")), str(_p(params, "action")),
                                  force=_bool(params, "force", False))


def act_lifecycle_prompt(params: dict) -> dict:
    return lifecycle.launch_prompt(str(_p(params, "id")))


def act_lifecycle_set_rules(params: dict) -> dict:
    return lifecycle.set_rules(str(_p(params, "id")), str(_p(params, "rules", "")),
                               reset=_bool(params, "reset", False))


ACTIONS = {
    "agent_save": act_agent_save,
    "agent_update": act_agent_update,
    "agent_clone": act_agent_clone,
    "agent_settings": act_settings_get,
    "agent_settings_save": act_settings_save,
    "api_agent_add": act_api_agent_add,
    "catalog": act_catalog,
    "evidence_list": act_evidence_list,
    "evidence_add": act_evidence_add,
    "patterns_list": act_patterns_list,
    "parser_get": act_parser_get,
    "parser_save": act_parser_save,
    "parser_probe": act_parser_probe,
    "parsers_list": act_parsers_list,
    "web_chats": act_web_chats,
    "web_activate": act_web_activate,
    "web_bind": act_web_bind,
    "web_unbind": act_web_unbind,
    "web_send": act_web_send,
    "web_send_wait": act_web_send_wait,
    "web_pull": act_web_pull,
    "web_rebuild": act_web_rebuild,
    "web_health": act_web_health,
    "web_preflight": act_web_preflight,
    "artifact_write": act_artifact_write,
    "file_read": act_file_read,
    "many_send": act_many_send,
    "many_status": act_many_status,
    "many_history": act_many_history,
    "api_status": act_api_status,
    "api_activate": act_api_activate,
    "api_restore": act_api_restore,
    "api_chat": act_api_chat,
    "loop_run": act_loop_run,
    "loop_runs": act_loop_runs,
    "lifecycle_list": act_lifecycle_list,
    "lifecycle_start": act_lifecycle_start,
    "lifecycle_stop": act_lifecycle_stop,
    "lifecycle_restart": act_lifecycle_restart,
    "lifecycle_verify": act_lifecycle_verify,
    "lifecycle_prompt": act_lifecycle_prompt,
    "lifecycle_set_rules": act_lifecycle_set_rules,
    "host_control": act_host_control,
}


def apply_action(name: str, params: dict) -> dict:
    fn = ACTIONS.get(name)
    if fn is None:
        raise KeyError("未知动作：%s（可选：%s）" % (name, "/".join(sorted(ACTIONS))))
    if params is not None and not isinstance(params, dict):
        raise TypeError("params 必须是对象")
    return fn(params or {})


# ── HTTP ─────────────────────────────────────────────────

def lan_ipv4() -> str:
    """取本机局域网 IPv4（默认路由网卡；取不到返回空串）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        return "" if ip.startswith("127.") else ip
    except OSError:
        return ""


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
        if u.path.startswith("/api/health"):
            st = state.build(probe=False, writable=False)
            return self._json(200, {
                "ok": True, "app": "元工具-AgentDesk", "at": registry.now(),
                "pid": os.getpid(), "port": self.server.server_address[1],
                "source_sha": getattr(self.server, "desk_source_sha", ""),
                "agents": st["counts"]["agents"],
                "bound_web": st["counts"]["bound_web"],
                "bound_api": st["counts"]["bound_api"],
                "readonly": not self.allow_write,
            })
        if u.path.startswith("/api/state"):
            return self._json(200, state.build(tab=tab, agent_id=aid,
                                               writable=self.allow_write))
        if u.path in ("/", "/index.html"):
            from . import ui
            st = state.build(tab=tab, agent_id=aid, writable=self.allow_write)
            # 局域网模式下也把令牌内嵌给同源页面（用户明确要的画面控制）；
            # 仍只认同源页面：跨域读不到 HTML 就拿不到令牌。
            tok = self.token if self.allow_write else ""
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

    class DeskServer(ThreadingHTTPServer):
        #: 关键：不允许两个进程绑同一端口。
        #: Windows 下 `SO_REUSEADDR` 会让第二个实例「看似启动成功、请求仍被旧进程接走」，
        #: 2026-11-17 本工程实测出现过两个 8791 进程，范例库 README 也记过同款假启动。
        allow_reuse_address = False
        daemon_threads = True

    srv = DeskServer((host, port), Handler)
    srv.desk_token = token
    srv.desk_allow_write = bool(allow_write)
    srv.desk_lan = bool(lan)
    #: 必须是「启动那一刻」的快照，不能在 health 里实时调 paths.source_sha()——
    #: 否则改了磁盘代码后，旧进程会当场重算成新指纹，门禁永远绿灯（假启动检测失效）。
    srv.desk_source_sha = paths.source_sha()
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
        if host in ("0.0.0.0", "::"):
            lan = lan_ipv4()
            if lan:
                print("元工具-AgentDesk 管理台（局域网）：http://%s:%d/" % (lan, p))
            print("  本机：http://127.0.0.1:%d/" % p)
        else:
            print("元工具-AgentDesk 管理台：http://%s:%d/" % (host, p))
        print("  只读投影 + 受控写；写动作需要令牌（已内嵌同源页面）")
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
