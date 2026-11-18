# -*- coding: utf-8 -*-
"""执行体设定 —— 状态之外的可配置项（特殊设定 / 参数 / 限额）。

为什么与名册分开：
    名册是「这个执行体是什么」（id/角色/类型/能力），改动少、要可 diff；
    设定是「它怎么工作」（提示词补充、温度、并发、日限额），改动频繁。
    混在 front-matter 里会把名册变成配置垃圾场，也无法做结构校验。

存储：`data/settings/<agent_id>.json`，一份执行体一份，原子写。
纪律：
    1. 不存任何凭据；API key 仍只从环境变量/工程根 .env 读。
    2. 写入先校验，不合法直接 ValueError，不静默截断。
    3. 读不到返回默认值并标注 `exists=false`，不把「没配过」伪装成「配了默认」。
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from . import paths, registry

SCHEMA = "agentdesk-agent-settings/1"
PARAM_KEYS = ("temperature", "max_tokens", "system_prompt_extra")
LIMIT_KEYS = ("concurrency", "daily_quota")


def _path(agent_id: str) -> Path:
    return paths.settings_dir() / ("%s.json" % agent_id)


def defaults(agent_id: str) -> dict:
    return {
        "schema": SCHEMA,
        "agent": agent_id,
        "special": [],              # 特殊设定：行为规则/禁忌/口径（逐条）
        "params": {"temperature": 0.7, "max_tokens": 1600,
                   "system_prompt_extra": ""},
        "limits": {"concurrency": 1, "daily_quota": 0},   # 0 = 不限
        "note": "",
        "updated_at": "",
        "exists": False,
    }


def _clean_items(v, limit: int = 40) -> list:
    if v is None:
        return []
    if isinstance(v, str):
        v = [x.strip() for x in v.replace("\r", "").split("\n")]
    if not isinstance(v, list):
        raise ValueError("special 必须是字符串数组（或按行分隔的文本）")
    out = []
    for x in v:
        s = str(x).strip()
        if not s:
            continue
        if len(s) > 200:
            raise ValueError("单条特殊设定过长（<=200 字）：%s…" % s[:30])
        if s not in out:
            out.append(s)
        if len(out) > limit:
            raise ValueError("特殊设定最多 %d 条" % limit)
    return out


def _num(v, name: str, lo: float, hi: float, integer: bool = False):
    try:
        n = float(v)
    except (TypeError, ValueError):
        raise ValueError("%s 必须是数字" % name)
    if integer and int(n) != n:
        raise ValueError("%s 必须是整数" % name)
    if not (lo <= n <= hi):
        raise ValueError("%s 必须在 %s~%s 之间" % (name, lo, hi))
    return int(n) if integer else n


def validate(data: dict) -> dict:
    """校验并归一化；不合法直接抛 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError("设定必须是对象")
    special = _clean_items(data.get("special"))
    params_in = data.get("params") if isinstance(data.get("params"), dict) else {}
    limits_in = data.get("limits") if isinstance(data.get("limits"), dict) else {}
    unknown = set(params_in) - set(PARAM_KEYS)
    if unknown:
        raise ValueError("params 含未知键：%s" % "、".join(sorted(unknown)))
    unknown2 = set(limits_in) - set(LIMIT_KEYS)
    if unknown2:
        raise ValueError("limits 含未知键：%s" % "、".join(sorted(unknown2)))
    extra = str(params_in.get("system_prompt_extra") or "").strip()
    if len(extra) > 4000:
        raise ValueError("system_prompt_extra 过长（<=4000 字）")
    return {
        "special": special,
        "params": {
            "temperature": _num(params_in.get("temperature", 0.7), "temperature", 0, 2),
            "max_tokens": _num(params_in.get("max_tokens", 1600), "max_tokens", 1, 32000, True),
            "system_prompt_extra": extra,
        },
        "limits": {
            "concurrency": _num(limits_in.get("concurrency", 1), "concurrency", 1, 20, True),
            "daily_quota": _num(limits_in.get("daily_quota", 0), "daily_quota", 0, 1000000, True),
        },
        "note": str(data.get("note") or "").strip()[:500],
    }


def load(agent_id: str) -> dict:
    """读设定；不存在返回默认值（exists=false），不报错。"""
    registry.get_agent(agent_id)
    base = defaults(agent_id)
    p = _path(agent_id)
    if not p.is_file():
        return base
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        base["note"] = "设定文件损坏，已回落默认值"
        return base
    try:
        clean = validate(raw)
    except ValueError as exc:
        base["note"] = "设定不合法（%s），已回落默认值" % exc
        return base
    base.update(clean)
    base["exists"] = True
    base["updated_at"] = str(raw.get("updated_at") or "")
    return base


def save(agent_id: str, data: dict) -> dict:
    """校验后原子写入；返回落盘后的完整设定。"""
    registry.get_agent(agent_id)
    clean = validate(data)
    out = {"schema": SCHEMA, "agent": agent_id, **clean,
           "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    paths.settings_dir().mkdir(parents=True, exist_ok=True)
    p = _path(agent_id)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    out["exists"] = True
    return out


def all_settings() -> dict:
    """全部已配置设定（页面投影用，不逐条读不存在的文件）。"""
    out = {}
    d = paths.settings_dir()
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.json")):
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
            clean = validate(raw)
        except (OSError, ValueError):
            continue
        clean.update({"agent": f.stem, "exists": True,
                      "updated_at": str(raw.get("updated_at") or "")})
        out[f.stem] = clean
    return out
