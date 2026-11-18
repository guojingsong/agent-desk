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


def many_dir() -> Path:
    """批量派发的落盘真值：批次状态与历史（服务重启后仍可查）。"""
    return data() / "many"


def settings_dir() -> Path:
    """执行体设定：特殊设定 / 参数 / 限额，按执行体一份 JSON。"""
    return data() / "settings"


def parsers_dir() -> Path:
    """站点解析方式（选择器覆盖），按站点一份 JSON；默认值在代码里。"""
    return data() / "parsers"


def evidence_dir() -> Path:
    """执行体证据链：按执行体一份 JSONL（只追加），三态由它派生。"""
    return data() / "evidence"


def config_file() -> Path:
    """产品级配置（只放引用类信息，绝不放密钥原文）。"""
    return root() / "agentdesk.json"


def ensure() -> dict:
    """建齐运行态目录，返回路径字典（幂等）。"""
    for p in (agents_dir(), artifacts_dir(), trace_dir(), sessions_dir(),
              many_dir(), settings_dir(), parsers_dir(), evidence_dir()):
        p.mkdir(parents=True, exist_ok=True)
    return {
        "root": str(root()),
        "data": str(data()),
        "agents": str(agents_dir()),
        "channels": str(channels_file()),
        "artifacts": str(artifacts_dir()),
        "trace": str(trace_dir()),
        "sessions": str(sessions_dir()),
        "many": str(many_dir()),
        "settings": str(settings_dir()),
        "parsers": str(parsers_dir()),
        "evidence": str(evidence_dir()),
    }


def cdp_port() -> int:
    raw = os.environ.get(ENV_CDP_PORT, "").strip()
    try:
        return int(raw) if raw else 9222
    except ValueError:
        return 9222


def source_sha() -> str:
    """源码指纹：判断「答你的那个进程」跑的是不是最新代码。

    2026-11-17 实测踩到过：同一端口上活着两个进程，页面看到的与命令行拿到的
    不是同一份代码（范例库 README 记过同款「假启动」）。把指纹暴露到 /api/health，
    两边一对就知道有没有第二个实例在服务。
    """
    import hashlib

    h = hashlib.sha1()
    base = Path(__file__).resolve().parent
    for f in sorted(base.glob("*.py")):
        try:
            h.update(f.name.encode("utf-8"))
            h.update(f.read_bytes())
        except OSError:
            continue
    return h.hexdigest()[:8]
