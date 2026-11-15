# -*- coding: utf-8 -*-
"""只读投影 —— 页面看到的一切都从这里现算，不存第二份状态。

V1.0 的教训（事实录 §11 / D22）：投影层一旦缓存自己的副本，就会和真值脱节，
而且没人知道它在撒谎。故本模块**不写盘**，只读 `data/` 与进程内计数。

状态字段是页面契约：改名字必须同步改 `ui.py`，两边只有这一处耦合。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import api_channel, cdp, paths, registry, web_channel

TABS = ("ov", "ag", "ch", "bt", "ar", "tr")


def _scan(d: Path, limit: int = 40) -> list:
    """列最近文件（只读元信息，不读正文，避免大文件拖慢页面）。"""
    out = []
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        try:
            st = p.stat()
        except OSError:
            continue
        if not p.is_file():
            continue
        out.append({"name": p.name, "bytes": st.st_size,
                    "at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime))})
    return out


def browser_state(probe: bool = True) -> dict:
    port = paths.cdp_port()
    if not probe:
        return {"port": port, "open": None, "probed": False}
    try:
        return {"port": port, "open": bool(cdp.port_open(port, 0.4)), "probed": True}
    except Exception:  # noqa: BLE001 - 探测失败不等于浏览器坏了
        return {"port": port, "open": None, "probed": False}


def _channel_row(agent: dict, ch: dict) -> dict:
    mode = ch.get("mode") or ""
    return {
        "id": agent["id"],
        "name": agent.get("name") or agent["id"],
        "role_key": agent.get("role_key") or ch.get("role_key") or "",
        "role_name": registry.role_name(agent.get("role_key") or ch.get("role_key") or ""),
        "model": agent.get("model") or ch.get("model") or "",
        "status": agent.get("status") or "active",
        "bound": bool(ch.get("chat_id")),
        "mode": mode,
        "chat_id": ch.get("chat_id") or "",
        "url": ch.get("url") or "",
        "title": ch.get("title") or "",
        "bound_at": ch.get("bound_at") or "",
        "last_seen": ch.get("last_seen") or "",
        "has_prev_web": bool(ch.get("prev_web")),
        "health": ch.get("health") or {},
        "last_reply_chars": len(str(ch.get("last_reply") or "")),
        "last_question": str(ch.get("last_question") or "")[:120],
    }


def build(tab: str = "", agent_id: str = "", probe: bool = True,
          writable: bool = True) -> dict:
    """`writable` 由服务层按启动参数注入，表示服务端是否允许写；
    不带服务调用（CLI / 快照 / 自检）默认 True，不猜测权限。"""
    paths.ensure()
    agents = registry.load_agents()
    chans = registry.load_channels()["channels"]
    rows = []
    for a in agents:
        rows.append(_channel_row(a, dict(chans.get(a["id"]) or {})))
    # 绑定存在但名册里没有的（手工 bind 后删了名册）也要露出来，不能静默丢
    known = {a["id"] for a in agents}
    for aid, ch in sorted(chans.items()):
        if aid not in known:
            rows.append(_channel_row({"id": aid, "name": aid}, dict(ch)))

    api = api_channel.status()
    # 页面只需要「配没配」：掩码也不进投影，避免截图/日志里带走密钥片段。
    api.pop("key_mask", None)
    api.pop("key_len", None)

    st = {
        "product": {"name": "元工具-AgentDesk", "version": _version(),
                    "root": str(paths.root()), "at": registry.now()},
        "tab": tab if tab in TABS else "",
        "agent": agent_id,
        "agents": agents,
        "channels": rows,
        "roles": registry.role_catalog(),
        "sessions": _scan(paths.sessions_dir()),
        "artifacts": _scan(paths.artifacts_dir()),
        "trace": _scan(paths.trace_dir()),
        "many": web_channel.send_many_status(),
        "api": api,
        "browser": browser_state(probe),
        "writable": bool(writable),
        "counts": {
            "agents": len(agents),
            "bound_web": sum(1 for r in rows if r["bound"] and r["mode"] == "web-real"),
            "bound_api": sum(1 for r in rows if r["bound"] and r["mode"] == "api-real"),
            "sessions": len(_scan(paths.sessions_dir(), 999)),
            "artifacts": len(_scan(paths.artifacts_dir(), 999)),
        },
    }
    return st


def _version() -> str:
    try:
        from . import __version__
        return __version__
    except Exception:  # noqa: BLE001
        return "0.0.0"


def dump(tab: str = "", agent_id: str = "", probe: bool = True,
         writable: bool = True) -> str:
    return json.dumps(build(tab, agent_id, probe, writable), ensure_ascii=False, indent=2)
