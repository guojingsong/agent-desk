# -*- coding: utf-8 -*-
"""AgentDesk MCP stdio 服务（零依赖，2026-12-23）。

给马维斯（Marvis）等支持 MCP 的客户端接入用：一行一条 JSON-RPC 2.0，
只走 stdin/stdout，日志一律进 stderr，避免污染协议流。

入口：
    python -m agentdesk --mcp

工具（8 个）：
    lifecycle_list / lifecycle_verify / lifecycle_start / lifecycle_stop /
    lifecycle_restart / lifecycle_prompt / lifecycle_set_rules / host_control

边界：
    - 只暴露 AgentDesk 的受管单元能力，不提供任意命令执行；
    - 写动作沿用 lifecycle 的守卫（宿主客户端 stop 必须显式 force）；
    - 每次工具调用都追加一行审计到 data/mcp_calls.jsonl（不记规则正文/提示词正文）；
    - 与网页/CLI 共用同一份真值：名册 status 与 data/lifecycle.json。
"""

from __future__ import annotations

import json
import sys
import time
import traceback

from . import __version__, lifecycle, paths, registry

SERVER_NAME = "agentdesk"
DEFAULT_PROTOCOL = "2025-03-26"
INSTRUCTIONS = (
    "AgentDesk 管控服务：管理 10 个受管单元（马维斯 1~6、WorkBuddy 1~3、DeepSeek API）。"
    "可查看状态、启动/停止/重启/验证、取启动提示词、设置能力规则，以及控制本机宿主客户端进程。"
    "写动作会落 data/lifecycle.json 并追加审计；宿主客户端 stop 必须显式 force=true（会中断该机全部对话）。"
    "不代 owner 决策；不把任何密钥写进对话。"
)

_UNIT_ID = ("受管单元 id：mavis-1..6 / workbuddy-1..3 / deepseek-api"
            "（也认成员 id：api-chat / api-reasoner）")

TOOLS = [
    {
        "name": "lifecycle_list",
        "description": "列出 10 个受管单元的状态、宿主、批次与最近验证结果。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "probe": {"type": "boolean",
                          "description": "是否探测本机宿主客户端进程（默认 true；想快可设 false）"},
                "full": {"type": "boolean",
                         "description": "是否返回完整投影（含提示词、规则、逐项验证），默认 false"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "lifecycle_verify",
        "description": ("验证一个或全部受管单元（名册/通道/派工目录/工作包/交付目录/宿主客户端；"
                        "DeepSeek API 为真实调用 deepseek-chat + deepseek-reasoner）。"
                        "写 data/lifecycle.json 并追加 kind=verify 证据；可能耗时 10~60 秒。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string",
                       "description": _UNIT_ID + "；留空或 all = 全部"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "lifecycle_start",
        "description": ("启动受管单元：槽位置为在岗（active），本机客户端未运行则尝试拉起；"
                        "deepseek-api 先校验 Key 再把两个 API 成员置为 active。"),
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": _UNIT_ID}},
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lifecycle_stop",
        "description": ("停止受管单元：槽位置为暂停（paused），不结束宿主客户端进程；"
                        "deepseek-api 停止后 api_chat 会被明确拒绝。"),
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": _UNIT_ID}},
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lifecycle_restart",
        "description": "重启受管单元：先 stop 再 start（同一套守卫，不结束宿主客户端进程）。",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": _UNIT_ID}},
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lifecycle_prompt",
        "description": ("取某单元的启动提示词：管理路径在前，下面是智能体名称与能力规则，"
                        "再附工作包与交付路径。复制整段发到对应聊天即可开工。只读。"),
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": _UNIT_ID}},
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lifecycle_set_rules",
        "description": ("设置某单元的能力规则（会写进它的启动提示词）。rules 非空即保存（上限 4000 字）；"
                        "reset=true 恢复默认模板。写入 data/lifecycle.json 的 rules。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": _UNIT_ID},
                "rules": {"type": "string", "description": "新的能力规则文本（逐行列出）"},
                "reset": {"type": "boolean", "description": "true = 恢复默认模板"},
            },
            "required": ["id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "host_control",
        "description": ("控制本机宿主客户端进程（马维斯 / WorkBuddy）。action=start 拉起；"
                        "action=stop 必须同时 force=true，且会中断该机全部对话。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "vendor": {"type": "string", "enum": ["mavis", "workbuddy"]},
                "action": {"type": "string", "enum": ["start", "stop"]},
                "force": {"type": "boolean", "description": "stop 时必填 true（二次确认）"},
            },
            "required": ["vendor", "action"],
            "additionalProperties": False,
        },
    },
]


# ── 参数与审计 ────────────────────────────────────────────

def _s(args: dict, key: str) -> str:
    v = args.get(key, "")
    return "" if v is None else str(v).strip()


def _b(args: dict, key: str, default: bool = False) -> bool:
    v = args.get(key, default)
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "y", "on")
    return bool(v)


def _target(args: dict) -> str:
    return _s(args, "id") or ("%s:%s" % (_s(args, "vendor"), _s(args, "action")))


def _audit(tool: str, ok: bool, secs: float, target: str = "", note: str = "") -> None:
    """审计追加一行到 data/mcp_calls.jsonl；写失败不影响工具结果。"""
    try:
        d = paths.data()
        d.mkdir(parents=True, exist_ok=True)
        row = {"at": registry.now(), "tool": tool, "ok": bool(ok),
               "ms": int(secs * 1000), "target": str(target)[:80],
               "note": str(note)[:200]}
        with open(d / "mcp_calls.jsonl", "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ── 工具实现（返回给模型看的文本；异常 → isError）──────────

def _t_list(a: dict) -> str:
    out = lifecycle.summary(probe=_b(a, "probe", True))
    if _b(a, "full", False):
        return json.dumps(out, ensure_ascii=False, indent=2)
    units = []
    for u in out["units"]:
        v = u.get("verify") or {}
        units.append({
            "id": u["id"], "name": u["name"], "state": u["state"],
            "host": u["host_name"], "batch": u.get("batch") or "",
            "members": u.get("members") or [],
            "verify_ok": v.get("ok"), "verify_at": v.get("at") or "",
            "rules_custom": bool(u.get("rules_custom")),
            "duty": u.get("duty") or "",
        })
    api = out.get("api") or {}
    return json.dumps({
        "ok": True, "counts": out["counts"], "units": units,
        "api": {"configured": api.get("configured"), "source": api.get("source")},
        "events": (out.get("events") or [])[-5:],
        "hint": "取提示词用 lifecycle_prompt；启停用 lifecycle_start/stop；规则用 lifecycle_set_rules",
    }, ensure_ascii=False, indent=2)


def _t_verify(a: dict) -> str:
    out = lifecycle.verify(_s(a, "id") or "all")
    return json.dumps(out, ensure_ascii=False, indent=2)


def _t_start(a: dict) -> str:
    uid = _s(a, "id")
    if not uid:
        raise ValueError("需要单元 id：" + _UNIT_ID)
    return json.dumps(lifecycle.start(uid), ensure_ascii=False, indent=2)


def _t_stop(a: dict) -> str:
    uid = _s(a, "id")
    if not uid:
        raise ValueError("需要单元 id：" + _UNIT_ID)
    return json.dumps(lifecycle.stop(uid), ensure_ascii=False, indent=2)


def _t_restart(a: dict) -> str:
    uid = _s(a, "id")
    if not uid:
        raise ValueError("需要单元 id：" + _UNIT_ID)
    return json.dumps(lifecycle.restart(uid), ensure_ascii=False, indent=2)


def _t_prompt(a: dict) -> str:
    uid = _s(a, "id")
    if not uid:
        raise ValueError("需要单元 id：" + _UNIT_ID)
    return lifecycle.launch_prompt(uid)["prompt"]


def _t_set_rules(a: dict) -> str:
    uid = _s(a, "id")
    if not uid:
        raise ValueError("需要单元 id：" + _UNIT_ID)
    text = _s(a, "rules") or _s(a, "text")
    out = lifecycle.set_rules(uid, text, reset=_b(a, "reset", False))
    return json.dumps(out, ensure_ascii=False, indent=2)


def _t_host_control(a: dict) -> str:
    vendor, action = _s(a, "vendor"), _s(a, "action")
    out = lifecycle.host_control(vendor, action, force=_b(a, "force", False))
    return json.dumps(out, ensure_ascii=False, indent=2)


_HANDLERS = {
    "lifecycle_list": _t_list,
    "lifecycle_verify": _t_verify,
    "lifecycle_start": _t_start,
    "lifecycle_stop": _t_stop,
    "lifecycle_restart": _t_restart,
    "lifecycle_prompt": _t_prompt,
    "lifecycle_set_rules": _t_set_rules,
    "host_control": _t_host_control,
}


def call_tool(name: str, arguments) -> dict:
    """执行工具，返回 MCP `tools/call` 的 result；失败用 isError=true 如实说明。"""
    t0 = time.time()
    args = arguments if isinstance(arguments, dict) else {}
    fn = _HANDLERS.get(str(name or ""))
    if fn is None:
        _audit(str(name or ""), False, time.time() - t0, _target(args), "未知工具")
        return {"content": [{"type": "text", "text": "错误：未知工具 %s（可用：%s）" % (
            name, " / ".join(sorted(_HANDLERS)))}], "isError": True}
    try:
        text = fn(args)
    except ValueError as exc:
        _audit(str(name), False, time.time() - t0, _target(args), str(exc))
        return {"content": [{"type": "text", "text": "错误：%s" % exc}], "isError": True}
    except Exception as exc:  # noqa: BLE001 - 失败原因要原样带回给模型
        traceback.print_exc(file=sys.stderr)
        note = "%s: %s" % (type(exc).__name__, str(exc)[:240])
        _audit(str(name), False, time.time() - t0, _target(args), note)
        return {"content": [{"type": "text", "text": "错误：%s" % note}], "isError": True}
    _audit(str(name), True, time.time() - t0, _target(args))
    return {"content": [{"type": "text", "text": str(text)}]}


# ── JSON-RPC 分派 ────────────────────────────────────────

def _err(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def handle_message(msg):
    """处理一条 JSON-RPC 消息；通知（无 id）返回 None，不回应。"""
    if not isinstance(msg, dict):
        return _err(None, -32600, "Invalid Request")
    mid = msg.get("id")
    is_note = "id" not in msg
    method = msg.get("method")
    if not method:
        return None if is_note else _err(mid, -32600, "Invalid Request: missing method")
    if is_note:
        return None
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    if method == "initialize":
        req = params.get("protocolVersion")
        ver = req if isinstance(req, str) and len(req) >= 4 and req[:4].isdigit() else DEFAULT_PROTOCOL
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": ver,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "title": "元工具-AgentDesk", "version": __version__},
            "instructions": INSTRUCTIONS,
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        if not name:
            return _err(mid, -32602, "Invalid params: missing name")
        return {"jsonrpc": "2.0", "id": mid,
                "result": call_tool(str(name), params.get("arguments") or {})}
    return _err(mid, -32601, "Method not found: %s" % method)


def serve(stdin=None, stdout=None) -> int:
    """stdio 主循环：读一行、回一行；日志只走 stderr。"""
    inp = stdin if stdin is not None else sys.stdin
    out = stdout if stdout is not None else sys.stdout
    for stream, kwargs in ((inp, {"encoding": "utf-8", "errors": "replace"}),
                           (out, {"encoding": "utf-8", "newline": "\n"})):
        try:
            stream.reconfigure(**kwargs)
        except Exception:  # noqa: BLE001 - 非 tty / StringIO 不支持
            pass
    try:
        sys.stderr.write("[agentdesk-mcp] ready root=%s version=%s\n" % (paths.root(), __version__))
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    for raw in inp:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError as exc:
            resp = _err(None, -32700, "Parse error: %s" % exc)
        else:
            try:
                resp = handle_message(msg)
            except Exception as exc:  # noqa: BLE001 - 协议循环不能崩
                traceback.print_exc(file=sys.stderr)
                mid = msg.get("id") if isinstance(msg, dict) else None
                resp = _err(mid, -32603, "Internal error: %s" % exc)
        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()
    return 0
