# -*- coding: utf-8 -*-
"""API 通道 —— 不经过浏览器的第二通道，以及带围栏的 agent loop。

血缘：V1.0 `adminconsole.py::api_status / api_activate / api_restore_web / _ds_chat_api`
与 `tools/apiagent.py`（已整份私有化为本包 `agentloop.py`）。

为什么两条通道要放在一个产品里：
    网页版通道便宜、能干长活，但会被人机验证、页面改版、限流打断；
    API 通道稳定、可算 token，但没有「网页版那套上下文」。派同一件活时能切边，
    比只有一条通道时「等它好」要可靠。切边必须可逆（`prev_web` 备份），否则等于单向烧桥。

三条边界：
    1. 密钥只从 `DEEPSEEK_API_KEY`、工程根 `.env` 或显式引用的外部 `.env` 读
       （`agentdesk.json [api].key_file`，只存路径）；页面只给掩码。
    2. API 通道写历史到 `data/sessions/<agent>-api.json`，不写 V1.0 的 collab。
    3. agent loop 的写盘只能落在 `data/work/<agent>/` 内（由 agentloop 的围栏强制）。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import agentloop, paths, registry

API_URL = "https://api.deepseek.com/v1/chat/completions"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_MAX_TOKENS = 1600
HIST_KEEP = 20


# ── 密钥 ─────────────────────────────────────────────────

def _key_file_ref() -> str:
    """API key 文件引用：环境变量优先，其次产品配置 `agentdesk.json`。

    只存路径，不存密钥；密钥的唯一真值仍在外部 .env。
    """
    ref = os.environ.get("AGENTDESK_API_KEY_FILE", "").strip()
    if ref:
        return ref
    try:
        raw = json.loads(paths.config_file().read_text(encoding="utf-8"))
        return str((raw.get("api") or {}).get("key_file") or "").strip()
    except (OSError, ValueError):
        return ""


def _key_from_file(path: str) -> str:
    if not path or not os.path.isfile(path):
        return ""
    try:
        for line in open(path, encoding="utf-8-sig", errors="replace"):
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            if k.strip() in ("DEEPSEEK_API_KEY", "DEEPSEEK_KEY"):
                return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def api_key() -> str:
    """复用 agentloop 的读取口径（env 优先，其次工程根 .env）；
    都没有时读显式引用的外部 .env（不复制、不进页面）。"""
    try:
        k = str(agentloop._api_key() or "")
        if k:
            return k
    except Exception:  # noqa: BLE001
        pass
    return _key_from_file(_key_file_ref())


def key_source() -> str:
    try:
        if str(agentloop._api_key() or ""):
            return "env"
    except Exception:  # noqa: BLE001
        pass
    return "file" if _key_from_file(_key_file_ref()) else ""


def mask(key: str) -> str:
    if not key:
        return ""
    return (key[:5] + "…" + key[-4:]) if len(key) >= 12 else ("…" + key[-4:])


def status() -> dict:
    k = api_key()
    return {"ok": True, "configured": bool(k), "key_mask": mask(k), "key_len": len(k),
            "source": key_source(), "model": DEFAULT_MODEL,
            "base_url": "https://api.deepseek.com",
            "note": "key 只从环境变量、工程根 .env 或显式引用的外部 .env 读；"
                    "不复制、不落盘、本页不显示明文"}


# ── 调用 ─────────────────────────────────────────────────

def call(messages: list, model: str = DEFAULT_MODEL, max_tokens: int = DEFAULT_MAX_TOKENS,
         temperature: float = 0.7, timeout: float = 120) -> tuple:
    """调 chat/completions。先走默认 opener，失败再试无代理（本机代理常拦 HTTPS）。"""
    key = api_key()
    if not key:
        raise ValueError("没有 DeepSeek API Key：设置环境变量 DEEPSEEK_API_KEY 或写入工程根 .env")
    body = json.dumps({"model": model, "messages": messages,
                       "max_tokens": int(max_tokens), "temperature": temperature,
                       "stream": False}).encode("utf-8")
    req = urllib.request.Request(API_URL, data=body,
                                 headers={"Authorization": "Bearer " + key,
                                          "Content-Type": "application/json"})
    last = None
    for opener in (urllib.request.build_opener(),
                   urllib.request.build_opener(urllib.request.ProxyHandler({}))):
        try:
            with opener.open(req, timeout=timeout) as r:
                j = json.load(r)
            msg = ((j.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            return msg, (j.get("usage") or {})
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:200]
            raise ValueError("API HTTP %s：%s" % (exc.code, detail))
        except Exception as exc:  # noqa: BLE001 - 代理不通就换无代理再试
            last = exc
    raise ValueError("API 调用失败：%s" % str(last)[:200])


# ── 历史 ─────────────────────────────────────────────────

def _hist_file(agent_id: str) -> Path:
    return paths.sessions_dir() / ("%s-api.json" % agent_id)


def hist_load(agent_id: str) -> list:
    p = _hist_file(agent_id)
    if not p.is_file():
        return []
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        msgs = d.get("messages") if isinstance(d, dict) else d
        return [m for m in (msgs or []) if isinstance(m, dict) and m.get("role")]
    except (OSError, ValueError):
        return []


def hist_save(agent_id: str, msgs: list) -> None:
    p = _hist_file(agent_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"schema": "agentdesk-api-chat/1", "agent": agent_id,
                             "updated_at": registry.now(), "messages": msgs[-40:]},
                            ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def system_prompt(agent_id: str, ch: dict) -> str:
    agent = registry.get_agent(agent_id)
    rk = ch.get("role_key") or agent.get("role_key") or ""
    lines = ["你是「%s」（角色：%s），由 AgentDesk 通过 API 通道接管。"
             % (agent.get("name") or agent_id, registry.role_name(rk))]
    if agent.get("note"):
        lines.append("长期约束：%s" % agent["note"])
    if ch.get("prompt"):
        lines.append("接管时约定的开场约束：%s" % str(ch["prompt"])[:800])
    lines.append("回答要具体、可执行；不要声称已经跑过任何东西，也不要编造文件内容。")
    return "\n".join(lines)


def chat(agent_id: str, text: str, wait: float = 120) -> dict:
    """API 通道的一轮对话：带人设 + 历史，同步返回。"""
    body = str(text or "").strip()
    if not body:
        raise ValueError("没有内容要发")
    ch = registry.get_channel(agent_id)
    if ch.get("mode") != "api-real":
        raise ValueError("执行体 %s 当前不在 API 通道：先 api_activate" % agent_id)
    agent = registry.get_agent(agent_id)
    if str(agent.get("status") or "active") in ("paused", "offline"):
        raise ValueError("执行体 %s 已停止（status=%s）：先在管控页启动"
                         % (agent_id, agent.get("status")))
    t0 = time.time()
    hist = hist_load(agent_id)
    msgs = ([{"role": "system", "content": system_prompt(agent_id, ch)}]
            + [m for m in hist if m.get("role") in ("user", "assistant")][-HIST_KEEP:]
            + [{"role": "user", "content": body}])
    reply, usage = call(msgs, model=str(ch.get("model") or DEFAULT_MODEL),
                        max_tokens=int(ch.get("max_tokens") or DEFAULT_MAX_TOKENS),
                        timeout=max(20.0, min(float(wait or 120), 300.0)))
    reply = (reply or "").strip()
    if not reply:
        raise ValueError("API 返回空内容（检查 key / 额度 / 模型名）")
    hist_save(agent_id, hist + [{"role": "user", "content": body},
                                {"role": "assistant", "content": reply}])
    registry.touch(agent_id, last_question=body[:500], last_reply=reply[:4000])
    return {"ok": True, "id": agent_id, "mode": "api-real", "asked": body[:300],
            "reply": reply[:20000], "chars": len(reply), "stable": True,
            "waited": round(time.time() - t0, 1), "usage": usage,
            "note": "API 通道本身是同步的：stable 恒为 true，不代表内容经过评审"}


# ── 通道切换 ─────────────────────────────────────────────

def activate(agent_id: str, model: str = DEFAULT_MODEL, max_tokens: int = DEFAULT_MAX_TOKENS) -> dict:
    """把执行体切到 API 通道；切前把网页绑定备份进 prev_web，可逆。"""
    registry.get_agent(agent_id)
    if not api_key():
        raise ValueError("没有 DeepSeek API Key：设置 DEEPSEEK_API_KEY 或写入工程根 .env")
    cur = registry.get_channel(agent_id)
    row = {**cur, "site": "api", "mode": "api-real",
           "chat_id": "api-%s-%s" % (agent_id, time.strftime("%Y%m%d%H%M%S")),
           "url": "https://api.deepseek.com", "activated": True,
           "model": str(model or DEFAULT_MODEL), "max_tokens": int(max_tokens or DEFAULT_MAX_TOKENS)}
    if cur.get("chat_id") and cur.get("mode") != "api-real":
        row["prev_web"] = {k: cur.get(k) for k in
                           ("site", "chat_id", "url", "title", "prompt", "mode", "role_key")}
    if not row.get("title"):
        row["title"] = registry.get_agent(agent_id).get("name") or agent_id
    out = registry.bind(agent_id, **row)
    return {"ok": True, "id": agent_id, "mode": "api-real", "chat_id": out["chat_id"],
            "model": out["model"], "prev_web": bool(out.get("prev_web")),
            "note": "已切到 API 通道；历史存 data/sessions/%s-api.json" % agent_id}


def restore_web(agent_id: str) -> dict:
    """切回切换前的网页绑定。没有备份就报错，不猜一个 chat_id 出来。"""
    cur = registry.get_channel(agent_id)
    prev = cur.get("prev_web")
    if not isinstance(prev, dict) or not prev.get("chat_id"):
        raise ValueError("执行体 %s 没有可恢复的网页绑定：先用 web_activate 或 bind_manual" % agent_id)
    row = registry.bind(agent_id, **prev)
    return {"ok": True, "id": agent_id, "mode": row.get("mode") or "web-real",
            "chat_id": row.get("chat_id"), "note": "已切回网页通道"}


# ── agent loop（受围栏）───────────────────────────────────

def work_root(agent_id: str) -> Path:
    """agent loop 的作业根：data/work/<agent>/。围栏之外的事一律不允许。"""
    return paths.data() / "work" / agent_id


def _with_api_key_env():
    """把本通道解析到的 key 临时注入 `DEEPSEEK_API_KEY`，供 agentloop 使用。

    为什么需要这一层：`api_channel.call()` 自己有两级回退（env → 工程根 .env →
    agentdesk.json 引用的外部 .env），但 `agentloop._chat()` **只认环境变量**。
    实测后果（2026-12-14）：API 通道单轮对话正常，`run_loop` 却直接
    「没有 DeepSeek API Key」——第二条执行通道卡在这里，而不是卡在模型能力上。

    分层立场：凭据来源是**通道层**的事，引擎层只认环境变量；不把
    agentdesk.json 的知识塞进 agentloop（它要保持可独立私有化）。
    用完必须还原，不留全局污染（同 P1-7 的教训：全局状态残留会污染后续调用）。
    """
    key = api_key()
    if not key:
        return None
    prev = os.environ.get("DEEPSEEK_API_KEY")
    os.environ["DEEPSEEK_API_KEY"] = key
    return prev


def _restore_api_key_env(prev) -> None:
    if prev is None:
        os.environ.pop("DEEPSEEK_API_KEY", None)
    else:
        os.environ["DEEPSEEK_API_KEY"] = prev


def allowed_roots() -> list:
    """允许的作业根：默认 `data/work`，外加 `AGENTDESK_WORK_ROOTS` 显式授权的工程根。

    为什么不是「任意路径」：围栏的意义是**默认拒绝**。真实工程要派活，必须由
    调用方在环境里点名授权（分号分隔）——给路径 = 授权，不给 = 不干活。
    这和 SSH authorized_keys 同一口径，不是「配置一次就全放开」。
    """
    roots = [(paths.data() / "work").resolve()]
    raw = os.environ.get("AGENTDESK_WORK_ROOTS", "").strip()
    for part in raw.replace("\n", ";").split(";"):
        s = part.strip()
        if not s:
            continue
        try:
            roots.append(Path(s).expanduser().resolve())
        except (OSError, ValueError):
            continue
    return roots


def _root_allowed(r: Path) -> bool:
    for base in allowed_roots():
        try:
            r.relative_to(base)
            return True
        except ValueError:
            continue
    return False


def run_loop(agent_id: str, task: str, allow_write: bool = True,
             max_steps: int = 0, root: str = "", model: str = DEFAULT_MODEL) -> dict:
    """跑一次带围栏的工具循环。trace 由 agentloop 落到作业根的 collab/agent-runs/。"""
    body = str(task or "").strip()
    if not body:
        raise ValueError("没有任务要跑")
    # 围栏先于外部依赖：越界根必须在读密钥之前就被拒，否则「没有 key」会掩盖越权请求。
    r = Path(root).expanduser().resolve() if root else work_root(agent_id)
    if not _root_allowed(r):
        raise ValueError(
            "作业根不在允许范围（拒绝越过围栏）：%s\n"
            "  默认只允许 %s 之内；要派到真实工程，用 AGENTDESK_WORK_ROOTS "
            "显式列出授权根（分号分隔，如 D:/proj/a;D:/proj/b）。"
            % (r, (paths.data() / "work").resolve()))
    if not api_key():
        raise ValueError("没有 DeepSeek API Key：设置 DEEPSEEK_API_KEY 或写入工程根 .env")
    r.mkdir(parents=True, exist_ok=True)
    agent = registry.get_agent(agent_id)
    prev_key = _with_api_key_env()
    try:
        res = agentloop.run(
            str(r), body,
            role_name=registry.role_name(agent.get("role_key") or agent_id),
            proj_name=agent.get("name") or agent_id,
            goal=str(agent.get("note") or ""),
            allow_write=bool(allow_write),
            max_steps=int(max_steps or agentloop.MAX_STEPS_DEFAULT),
            model=str(model or DEFAULT_MODEL),
        )
    finally:
        _restore_api_key_env(prev_key)
    res["agent"] = agent_id
    res["work_root"] = str(r)
    res["mode"] = "agent-loop"
    return res


def list_runs(agent_id: str, limit: int = 20) -> dict:
    """列出该执行体的运行痕迹（只读文件名 + 首行，不解析全文）。"""
    d = work_root(agent_id) / "collab" / "agent-runs"
    out = []
    if d.is_dir():
        for fn in sorted(d.glob("*.md"), reverse=True)[:limit]:
            try:
                head = fn.read_text(encoding="utf-8", errors="replace").splitlines()[:6]
            except OSError:
                head = []
            out.append({"file": fn.name, "head": " / ".join(x.strip() for x in head if x.strip())[:300],
                        "bytes": fn.stat().st_size})
    return {"ok": True, "id": agent_id, "runs": out, "root": str(d)}
