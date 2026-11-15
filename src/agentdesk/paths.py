# -*- coding: utf-8 -*-
"""路径口径 —— 全工程唯一来源。

V1.0 的已知缺陷之一是「路径口径多份实现」（事实录 §6 记录）：同一个项目根在
`adminconsole.py` / `webconsole.py` / `portal.py` 里各算一遍，任一改动就漂移。
本产品只有这一个模块能回答「东西在哪」，其余模块一律从这里取。
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_ROOT = "AGENTDESK_ROOT"
ENV_CDP_PORT = "AGENTDESK_CDP_PORT"


def root() -> Path:
    """工程根：环境变量优先，否则按包位置回溯两层。"""
    env = os.environ.get(ENV_ROOT, "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parents[2]


def data() -> Path:
    return root() / "data"


def agents_dir() -> Path:
    return data() / "agents"


def channels_file() -> Path:
    return data() / "channels.json"


def artifacts_dir() -> Path:
    return data() / "artifacts"


def trace_dir() -> Path:
    return data() / "trace"


def sessions_dir() -> Path:
    """网页版会话的落盘历史（按 agent × 时间分文件）。"""
    return data() / "sessions"


def ensure() -> dict:
    """建齐运行态目录，返回路径字典（幂等）。"""
    for p in (agents_dir(), artifacts_dir(), trace_dir(), sessions_dir()):
        p.mkdir(parents=True, exist_ok=True)
    return {
        "root": str(root()),
        "data": str(data()),
        "agents": str(agents_dir()),
        "channels": str(channels_file()),
        "artifacts": str(artifacts_dir()),
        "trace": str(trace_dir()),
        "sessions": str(sessions_dir()),
    }


def cdp_port() -> int:
    raw = os.environ.get(ENV_CDP_PORT, "").strip()
    try:
        return int(raw) if raw else 9222
    except ValueError:
        return 9222
