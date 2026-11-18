#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把现有智能体纳入 AgentDesk 管理面（幂等）。

范围（2026-11-16 用户口径）：
    web    DeepSeek 现有会话（只读列出，逐个建执行体并绑定 chat_id）
    web    站点目录里已启用的站点（仅登记，通用通道未接入 → status=standby）
    hybrid pro5（Web + API 组合的自定义智能体）
    external WorkBuddy / 马维斯（可多分身：建基础体 + 1 号分身，更多用界面 clone）

原则：
    - 只创建缺失项，不覆盖已存在的名册（用户改过的状态/设定不能被脚本冲掉）。
    - 站点通道未实测的，能力留空、状态 standby，note 明说，不伪装可派发。
    - 不读凭据、不发消息。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))

from agentdesk import catalog, registry, web_channel  # noqa: E402

SITES_FILE = Path(os.environ.get("AGENTDESK_SHARED_SITES")
                  or r"L:/githubworkspace/_运行时数据/sites/sites.json")

ROLE_BY_TITLE = (
    ("测试", "qa"), ("架构", "arch"), ("需求", "pm"), ("PM", "pm"),
    ("文档", "doc"), ("总经理", "gm"), ("人格", "gm"), ("协作", "gm"),
)


def _role_of(title: str) -> str:
    for k, v in ROLE_BY_TITLE:
        if k in (title or ""):
            return v
    return "dev"


def _existing() -> set:
    return {a["id"] for a in registry.load_agents()}


def _create(row: dict, dry: bool) -> str:
    if dry:
        return "would-create"
    registry.save_agent(row)
    return "created"


def _enabled_sites() -> list:
    try:
        d = json.loads(SITES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for sid, v in (d.get("sites") or {}).items():
        if not isinstance(v, dict) or not v.get("enabled"):
            continue
        if sid in ("deepseek", "custom"):
            continue
        out.append(sid)
    return sorted(out)


def plan() -> dict:
    """返回待建清单；不写盘，供 --dry 与正式执行共用。"""
    have = _existing()
    items = []

    # 1) DeepSeek 现有会话（浏览器没开时跳过，不阻断其余纳管）
    try:
        chats = web_channel.list_chats()
    except Exception as exc:  # noqa: BLE001 - 浏览器没开是正常情况
        chats = {"ok": False, "why": str(exc)[:160], "items": []}
    if chats.get("ok"):
        bound = {str(v.get("chat_id") or "")
                 for v in (registry.load_channels().get("channels") or {}).values()}
        counts = {}
        for c in chats.get("items") or []:
            cid = str(c.get("id") or "")
            if not cid or cid in bound:
                continue                      # 已绑定的会话不再重复建执行体
            role = _role_of(c.get("title"))
            counts[role] = counts.get(role, 0) + 1
            aid = "ds-%s-%d" % (role, counts[role])
            items.append({
                "id": aid, "name": c.get("title") or aid, "role_key": role,
                "model": "deepseek-chat", "site": "deepseek", "kind": "web",
                "vendor": "deepseek", "instance_of": "", "capabilities": ["chat"],
                "functions": [], "status": "active",
                "note": "DeepSeek 会话已纳管（chat_id=%s）" % cid,
                "bind": {"chat_id": cid, "title": c.get("title") or aid,
                         "mode": "web-real", "site": "deepseek"},
            })

    # 2) 站点目录（仅已启用且非 DeepSeek）
    for sid in _enabled_sites():
        meta = catalog.get(sid)
        if not meta:
            continue
        items.append({
            "id": "web-%s" % sid, "name": meta.get("name") or sid,
            "role_key": "dev", "model": "deepseek-chat", "site": sid,
            "kind": "web", "vendor": sid, "instance_of": "",
            "capabilities": [], "functions": [], "status": "standby",
            "note": "站点已登记；通用通道未接入（当前仅 DeepSeek 可派发）。%s"
                    % (meta.get("note") or ""),
        })

    # 3) 组合体与外部平台分身的基础体
    items += [
        {"id": "pro5", "name": "pro5 组合智能体", "role_key": "dev",
         "model": "deepseek-chat", "site": "hybrid", "kind": "hybrid",
         "vendor": "pro5", "instance_of": "",
         "capabilities": ["web", "api", "browser-exec"], "functions": ["浏览器执行", "API 协调"],
         "status": "active",
         "note": "Web 智能体 + API 组合的自定义智能体；agent-desk 的管理对象，使用面在 pro5 工程"},
        {"id": "workbuddy", "name": "WorkBuddy 基础体", "role_key": "dev",
         "model": "deepseek-chat", "site": "external", "kind": "external",
         "vendor": "workbuddy", "instance_of": "", "capabilities": ["desktop", "files"],
         "functions": ["桌面执行", "文件读写"], "status": "standby",
         "note": "WorkBuddy 基础体；分身用界面 clone 生成"},
        {"id": "workbuddy-1", "name": "WorkBuddy 1 号", "role_key": "dev",
         "model": "deepseek-chat", "site": "external", "kind": "external",
         "vendor": "workbuddy", "instance_of": "workbuddy",
         "capabilities": ["desktop", "files"], "functions": ["桌面执行", "文件读写"],
         "status": "active", "note": "WorkBuddy 分身 1；可 clone 更多"},
        {"id": "mavis", "name": "马维斯 基础体", "role_key": "dev",
         "model": "deepseek-chat", "site": "external", "kind": "external",
         "vendor": "mavis", "instance_of": "", "capabilities": ["agent"],
         "functions": ["待补充"], "status": "standby",
         "note": "马维斯基础体；分身用界面 clone 生成"},
        {"id": "mavis-1", "name": "马维斯 1 号", "role_key": "dev",
         "model": "deepseek-chat", "site": "external", "kind": "external",
         "vendor": "mavis", "instance_of": "mavis", "capabilities": ["agent"],
         "functions": ["待补充"], "status": "active",
         "note": "马维斯分身 1；可 clone 更多"},
    ]

    todo = [x for x in items if x["id"] not in have]
    return {"ok": True, "catalog_chats": chats.get("ok", False),
            "chat_why": chats.get("why", ""), "total": len(items),
            "todo": len(todo), "items": todo}


def apply() -> dict:
    p = plan()
    created, bound, failed = [], [], []
    for row in p["items"]:
        bind = row.pop("bind", None)
        try:
            registry.save_agent(row)
            created.append(row["id"])
            if bind:
                registry.bind(row["id"], **bind)
                bound.append(row["id"])
        except Exception as exc:  # noqa: BLE001 - 单个失败不拖垮整批
            failed.append({"id": row.get("id"), "why": str(exc)[:200]})
    return {"ok": not failed, "created": created, "bound": bound,
            "failed": failed, "total": p["total"], "todo": p["todo"],
            "catalog_chats": p["catalog_chats"], "chat_why": p["chat_why"]}


def main(argv: list = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    dry = "--dry" in argv
    out = plan() if dry else apply()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
