# -*- coding: utf-8 -*-
"""名册与通道绑定 —— 本产品唯一的「谁被接进来了」真值。

为什么从 V1.0 搬出来：
    V1.0 把名册放在 `collab/agents/*.yaml`、绑定放在 `collab/groups/groups.json`，
    而这两处同时被项目卡池、评审、专家团复用。AgentDesk 只需要「通道」这一层，
    继续共用会让「改一次绑定影响三个功能」。故本产品自建 `data/`：

        data/agents/<id>.md     执行体名册（front-matter，人可读可 diff）
        data/channels.json      通道绑定与运行态（机器读写，只存指针）

三条纪律：
    1. `channels.json` 只存指针与运行态，不存对话正文（正文在 data/sessions/ 与 artifacts/）。
    2. 名册是「能力描述」，绑定是「接线状态」，两者分开：删绑定不删名册。
    3. 一切写入走 `_atomic_write`，避免进程被杀留下半个 JSON。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path

from . import paths

SCHEMA_CHANNELS = "agentdesk-channels/1"
SCHEMA_AGENT = "agentdesk-agent/1"

#: 角色目录（对齐 V1 角色矩阵 `vendor/matrix.py` 的 key/title/层级/三脑）。
#: title 即 V1 的 `CC-*-INST` 分身码；brain 取值：思 / 做 / 省 / 思做省。
ROLE_CATALOG = [
    {"key": "board", "name": "董事会", "title": "CC-USER", "duty": "顶层决策：定方向、批预算、验收交付",
     "parent": None, "level": 0, "brain": "思做省"},
    {"key": "gm", "name": "总经理", "title": "CC-GM", "duty": "统筹交付、拆解任务、对董事会负责",
     "parent": "board", "level": 1, "brain": "思做省"},
    {"key": "arch", "name": "架构教官", "title": "CC-ARCH-INST", "duty": "架构与技术规范（SA / SD / RE）",
     "parent": "gm", "level": 2, "brain": "做"},
    {"key": "pm", "name": "PM教官", "title": "CC-PM-INST", "duty": "项目与排期（PM / TL）",
     "parent": "gm", "level": 2, "brain": "做"},
    {"key": "dev", "name": "开发教官", "title": "CC-DEV-INST", "duty": "研发实现（BE / FE / IM）",
     "parent": "gm", "level": 2, "brain": "做"},
    {"key": "doc", "name": "文档教官", "title": "CC-DOC-INST", "duty": "文档标准与白皮书维护",
     "parent": "gm", "level": 2, "brain": "做"},
    {"key": "qa", "name": "测试教官", "title": "CC-QA-INST", "duty": "质量保障（QA / TE）",
     "parent": "gm", "level": 2, "brain": "做"},
]

#: 通道形态：web-real 网页版（CDP）/ api-real API / dir-real 目录契约（外部桌面执行体，如马维斯：
#: 本机没有可接的 API，通道 = collab/dispatch 下的工作包 + 证据文件，人转达、主控收件验收）
MODES = ("web-real", "api-real", "dir-real")
#: 执行体大类：网页版 / API / 组合（web+api 自定义智能体，如 pro5）/ 外部（本地程序、平台分身）
KINDS = ("web", "api", "hybrid", "external")
#: 状态口径：在岗 / 待命 / 暂停 / 离线。V1 默认「待命」，此处默认在岗。
STATUSES = ("active", "standby", "paused", "offline")


# ── 基础读写 ──────────────────────────────────────────────

def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def fm_parse(text: str) -> dict:
    """极简 front-matter 解析：`key: value` 与 `key: [a, b]`。

    不用 yaml 是因为本产品坚持零第三方依赖；名册字段也都是扁平的。
    """
    out: dict = {}
    if not text.startswith("---"):
        return out
    end = text.find("\n---", 3)
    if end < 0:
        return out
    for line in text[3:end].splitlines():
        s = line.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        k, _, v = s.partition(":")
        k, v = k.strip(), v.strip()
        if v.startswith("[") and v.endswith("]"):
            out[k] = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
        elif v in ("true", "false"):
            out[k] = (v == "true")
        elif v.isdigit():
            out[k] = int(v)
        else:
            out[k] = v.strip("'\"")
    return out


def _fm_render(meta: dict, body: str) -> str:
    lines = ["---"]
    for k, v in meta.items():
        if isinstance(v, list):
            lines.append("%s: [%s]" % (k, ", ".join(str(x) for x in v)))
        elif isinstance(v, bool):
            lines.append("%s: %s" % (k, "true" if v else "false"))
        else:
            lines.append("%s: %s" % (k, v))
    lines.append("---")
    return "\n".join(lines) + "\n" + (body or "")


def _slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[\\/:*?\"<>|\s]+", "-", str(text or "").strip())
    return (re.sub(r"-+", "-", s).strip("-") or "untitled")[:limit]


# ── 名册 ─────────────────────────────────────────────────

def load_agents() -> list:
    """读取全部执行体。按 id 排序，坏文件跳过而不是让整页报错。"""
    out = []
    d = paths.agents_dir()
    if not d.is_dir():
        return out
    for fn in sorted(d.glob("*.md")):
        try:
            meta = fm_parse(fn.read_text(encoding="utf-8"))
        except OSError:
            continue
        if not meta.get("id"):
            continue
        out.append({
            "id": str(meta["id"]),
            "name": str(meta.get("name") or meta["id"]),
            "role_key": str(meta.get("role_key") or ""),
            "model": str(meta.get("model") or "deepseek-chat"),
            "site": str(meta.get("site") or "deepseek"),
            "kind": str(meta.get("kind") or "web"),
            "vendor": str(meta.get("vendor") or ""),
            "instance_of": str(meta.get("instance_of") or ""),
            "capabilities": meta.get("capabilities") if isinstance(meta.get("capabilities"), list) else [],
            "functions": meta.get("functions") if isinstance(meta.get("functions"), list) else [],
            "status": str(meta.get("status") or "active"),
            "note": str(meta.get("note") or ""),
        })
    return out


def get_agent(agent_id: str) -> dict:
    for a in load_agents():
        if a["id"] == agent_id:
            return a
    raise ValueError("名册里没有执行体：%s" % agent_id)


def _clean_list(v) -> list:
    """front-matter 的列表用逗号分隔，条目里不能带逗号，否则读回会被拆碎。"""
    out = []
    for x in (v or []):
        s = str(x).strip().replace(",", "，")
        if s and s not in out:
            out.append(s)
    return out


def save_agent(meta: dict) -> dict:
    """新增或更新一个执行体。id 必填且会做文件名安全化。

    更新时未给的字段沿用原值：界面上的「保存」不能把 kind/vendor/functions 悄悄清空。
    """
    aid = str(meta.get("id") or "").strip()
    if not aid:
        raise ValueError("执行体必须有 id")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", aid):
        raise ValueError("id 只允许字母数字与 . _ -（<=40）")
    p = paths.agents_dir() / ("%s.md" % aid)
    old = {}
    if p.is_file():
        try:
            old = fm_parse(p.read_text(encoding="utf-8"))
        except OSError:
            old = {}

    def pick(key, default=None):
        v = meta.get(key)
        return old.get(key, default) if v is None or v == "" else v

    kind = str(pick("kind", "web") or "web").strip()
    if kind not in KINDS:
        raise ValueError("kind 必须是 %s 之一" % "/".join(KINDS))
    status = str(pick("status", "active") or "active").strip()
    if status not in STATUSES:
        raise ValueError("status 必须是 %s 之一" % "/".join(STATUSES))
    inst = str(pick("instance_of", "") or "").strip()
    if inst and not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", inst):
        raise ValueError("instance_of 形态不对（<=40，字母数字 . _ -）")
    row = {
        "id": aid,
        "name": str(pick("name", aid) or aid),
        "role_key": str(pick("role_key", "") or ""),
        "model": str(pick("model", "deepseek-chat") or "deepseek-chat"),
        "site": str(pick("site", "deepseek") or "deepseek"),
        "kind": kind,
        "vendor": str(pick("vendor", "") or ""),
        "instance_of": inst,
        "capabilities": _clean_list(meta.get("capabilities")
                                    if meta.get("capabilities") is not None
                                    else old.get("capabilities")),
        "functions": _clean_list(meta.get("functions")
                                 if meta.get("functions") is not None
                                 else old.get("functions")),
        "status": status,
        "note": str(pick("note", "") or ""),
    }
    body = "\n## 笔记\n\n- 由 AgentDesk 名册维护，正文只记与「怎么派活」有关的事。\n"
    # 更新已有名册时保留正文（笔记里记着怎么派活、工作包路径等）；
    # 早期实现每次保存都重写 body，改一次状态就把笔记冲掉——实测踩过，别再犯。
    if p.is_file():
        try:
            old_text = p.read_text(encoding="utf-8")
            m = re.match(r"^---\s*\n.*?\n---\s*\n", old_text, re.S)
            if m and old_text[m.end():].strip():
                body = old_text[m.end():]
        except OSError:
            pass
    _atomic_write(p, _fm_render(row, body))
    return row


def update_agent(agent_id: str, **fields) -> dict:
    """局部更新名册字段（状态 / 特殊功能 / 类型 / 分身归属），未给的字段原样保留。"""
    cur = get_agent(agent_id)
    merged = dict(cur)
    for k in ("name", "role_key", "model", "site", "kind", "vendor",
              "instance_of", "status", "note", "capabilities", "functions"):
        if k in fields and fields[k] is not None:
            merged[k] = fields[k]
    return save_agent(merged)


def role_catalog() -> list:
    return [dict(r) for r in ROLE_CATALOG]


def role_name(key: str) -> str:
    for r in ROLE_CATALOG:
        if r["key"] == key:
            return r["name"]
    return key or "未命名"


# ── 通道绑定 ─────────────────────────────────────────────

def load_channels() -> dict:
    p = paths.channels_file()
    if not p.is_file():
        return {"schema": SCHEMA_CHANNELS, "updated_at": "", "channels": {}}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": SCHEMA_CHANNELS, "updated_at": "", "channels": {}}
    if not isinstance(d, dict) or not isinstance(d.get("channels"), dict):
        return {"schema": SCHEMA_CHANNELS, "updated_at": "", "channels": {}}
    return d


def _save_channels(d: dict) -> None:
    d["schema"] = SCHEMA_CHANNELS
    d["updated_at"] = now()
    _atomic_write(paths.channels_file(), json.dumps(d, ensure_ascii=False, indent=2) + "\n")


def get_channel(agent_id: str) -> dict:
    return dict(load_channels()["channels"].get(agent_id) or {})


def bind(agent_id: str, **fields) -> dict:
    """写入/更新一条通道绑定。已有字段做浅合并，不整体覆盖。"""
    d = load_channels()
    cur = dict(d["channels"].get(agent_id) or {})
    cur.update({k: v for k, v in fields.items() if v is not None})
    cur["id"] = agent_id
    cur.setdefault("site", "deepseek")
    cur.setdefault("mode", "web-real")
    cur["bound_at"] = cur.get("bound_at") or now()
    cur["last_seen"] = now()
    d["channels"][agent_id] = cur
    _save_channels(d)
    return cur


def unbind(agent_id: str) -> dict:
    """只删绑定，不动名册，也不动已落盘的会话与产物。"""
    d = load_channels()
    if agent_id not in d["channels"]:
        raise ValueError("没有绑定：%s" % agent_id)
    old = d["channels"].pop(agent_id)
    _save_channels(d)
    return {"id": agent_id, "chat_id": old.get("chat_id"), "removed": True}


def touch(agent_id: str, **fields) -> dict:
    """只刷运行态（last_seen / last_reply / health），不创建新绑定。"""
    d = load_channels()
    cur = d["channels"].get(agent_id)
    if cur is None:
        return {}
    cur.update({k: v for k, v in fields.items() if v is not None})
    cur["last_seen"] = now()
    d["channels"][agent_id] = cur
    _save_channels(d)
    return dict(cur)


def bound_ids(mode: str = "") -> list:
    ch = load_channels()["channels"]
    return [k for k, v in sorted(ch.items())
            if v.get("chat_id") and (not mode or v.get("mode") == mode)]
