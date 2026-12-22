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

from . import (api_channel, catalog, cdp, evidence, governance, lifecycle, parsers,
               paths, patterns, registry, settings, web_channel)

TABS = ("ov", "ag", "ch", "ops", "ps", "gv", "bt", "ar", "tr")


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
        "kind": agent.get("kind") or "",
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

    # 证据态：由 data/evidence/*.jsonl 派生，不读名册上的手写状态
    evs = {aid: evidence.compact(aid) for aid in
           ({a["id"] for a in agents} | set(registry.load_channels()["channels"]))}
    for a in agents:
        a["evidence"] = evs.get(a["id"]) or {
            "state": "none", "label": evidence.STATE_LABELS["none"],
            "verified_ever": False, "total": 0, "last_at": "",
            "last_kind": "", "last_ok": None, "last_quote": ""}
    ev_verified = sum(1 for a in agents if a.get("evidence", {}).get("state") == "verified")
    ev_seed = sum(1 for a in agents if a.get("evidence", {}).get("state") == "seed")
    ev_rejected = sum(1 for a in agents if a.get("evidence", {}).get("state") == "rejected")
    ev_stale = sum(1 for a in agents if a.get("evidence", {}).get("state") == "stale")
    # 异常优先驾驶舱的聚合口径（只读派生，不落盘、不缓存）：
    # 待处理 = 没绑定 / 证据需复验或已否掉 / 状态非在岗 / 健康非 ok。
    # 同一个执行体可能命中多条，按 id 合并成一行、原因合并，避免驾驶舱重复。
    att = {}

    def _add(aid, name, why, level):
        row = att.setdefault(aid, {"id": aid, "name": name, "whys": [], "level": "ok"})
        row["whys"].append(why)
        if level == "bad":
            row["level"] = "bad"
        elif level == "warn" and row["level"] == "ok":
            row["level"] = "warn"

    for r in rows:
        # external（马维斯/WorkBuddy）本就不在 agent-desk 的网页/API 通道体系内，
        # 不该要求绑定。把它报成「未绑定通道」是假警报，会稀释真正要处理的项。
        if not r["bound"] and r.get("kind") != "external":
            _add(r["id"], r["name"], "未绑定通道", "warn")
        h = r.get("health") or {}
        hstate = str(h.get("state") or "")
        if hstate and hstate not in ("ok", "healthy", "online"):
            _add(r["id"], r["name"], "健康异常" + ("：" + hstate if hstate else ""), "bad")
    for a in agents:
        stt = a.get("status") or "active"
        if stt in ("paused", "offline"):
            _add(a["id"], a.get("name") or a["id"], "状态 " + stt, "warn")
        ev = a.get("evidence") or {}
        if ev.get("state") == "stale":
            _add(a["id"], a.get("name") or a["id"], "解析已改，证据需复验", "bad")
        elif ev.get("state") == "rejected":
            _add(a["id"], a.get("name") or a["id"], "最近证据失败，待排查", "bad")
    attention = sorted(att.values(), key=lambda x: (x["level"] != "bad", x["id"]))
    for row in attention:
        row["why"] = "；".join(row.pop("whys"))
    active = sum(1 for a in agents if (a.get("status") or "active") == "active")

    st = {
        "product": {"name": "元工具-AgentDesk", "version": _version(),
                    "root": str(paths.root()), "at": registry.now(),
                    "source_sha": paths.source_sha()},
        "tab": tab if tab in TABS else "",
        "agent": agent_id,
        "agents": agents,
        "channels": rows,
        "roles": registry.role_catalog(),
        "sites": catalog.all_sites(),
        "parsers": parsers.summary(full=True),
        "patterns": patterns.all_patterns(),
        "settings": settings.all_settings(),
        "evidence_counts": {"verified": ev_verified, "seed": ev_seed,
                            "rejected": ev_rejected, "stale": ev_stale,
                            "none": len(agents) - ev_verified - ev_seed - ev_rejected - ev_stale},
        "attention": attention,
        "counts_active": active,
        "sessions": _scan(paths.sessions_dir()),
        "artifacts": _scan(paths.artifacts_dir()),
        "trace": _scan(paths.trace_dir()),
        "governance": governance.summary(),
        "many": web_channel.send_many_status(),
        "api": api,
        "lifecycle": lifecycle.summary(probe=probe),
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
