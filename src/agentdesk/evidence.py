# -*- coding: utf-8 -*-
"""执行体证据链：回答「这个执行体到底验证到什么程度」。

借鉴云匠案例库的三态口径（`verified / seed / rejected`）：

- `verified`：有可复跑凭据——真发成功 + 真实回复原文 + 归档位置；
- `seed`：只有单点证据（只读预检通过、解析探测命中）→ 只作旁证，不算能派发；
- `rejected`：最近一次尝试失败，**保留否掉理由**，当反例库用。

一条证据 = 一次可指认的观测，字段：

    at       观测时间
    kind     preflight | send | pull | parser | manual
    ok       这次观测是否通过
    site     站点 id（可空）
    locator  证据位置：归档相对路径 / 页面 href / 日志行
    quote    原文摘录（回复内容、页面文案、失败原因）
    note     人写的一句说明

落盘：`data/evidence/<agent_id>.jsonl`，**只追加不覆盖**。
状态由记录派生，不靠人手改状态字段——避免「名册写着 active、实际发不出去」。
"""
import hashlib
import json

from . import paths, registry

KINDS = ("preflight", "send", "pull", "parser", "manual", "verify")
KIND_LABELS = {
    "preflight": "只读预检",
    "send": "真发",
    "pull": "收件",
    "parser": "解析探测",
    "manual": "人工登记",
    "verify": "运行验证",
}

#: 三态 + none（还没有任何证据）+ stale（有验证，但解析配置改过，需复验）
STATES = ("verified", "seed", "rejected", "stale", "none")
STATE_LABELS = {
    "verified": "已验证",
    "seed": "种子",
    "rejected": "已否掉",
    "stale": "需复验",
    "none": "无证据",
}

MAX_RECORDS = 200          # 单个执行体保留条数上限（超出截断最旧的）
QUOTE_MAX = 400


def _path(agent_id: str):
    return paths.evidence_dir() / ("%s.jsonl" % agent_id)


def _fp(row: dict) -> str:
    """同一条证据的指纹：用于「同一观测重复写入」去重。"""
    raw = "|".join(str(row.get(k) or "") for k in
                   ("kind", "ok", "site", "locator", "quote"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def add(agent_id: str, kind: str, ok: bool, locator: str = "", quote: str = "",
        note: str = "", site: str = "", ctx_fp: str = "") -> dict:
    """追加一条证据。kind 必须是 KINDS 之一；重复观测不重复落盘。

    `ctx_fp` 记录「当时的解析配置指纹」：配置一变，这条证据就过期，
    不再被算作当前可用——否则改完选择器、旧 verified 会继续骗人。
    """
    aid = str(agent_id or "").strip()
    if not aid:
        raise ValueError("证据必须指明执行体")
    k = str(kind or "").strip()
    if k not in KINDS:
        raise ValueError("kind 必须是 %s 之一" % "/".join(KINDS))
    registry.get_agent(aid)          # 执行体不存在就直接报错，不写野证据
    site = str(site or "")
    if not ctx_fp and site:
        try:
            from . import parsers        # 延迟导入，避免 paths↔parsers 的初始化顺序问题
            ctx_fp = parsers.fingerprint(site)
        except Exception:  # noqa: BLE001 - 指纹取不到就不写，宁可当作未知上下文
            ctx_fp = ""
    row = {
        "at": registry.now(),
        "kind": k,
        "ok": bool(ok),
        "site": site,
        "ctx": str(ctx_fp or ""),
        "locator": str(locator or "")[:300],
        "quote": str(quote or "").strip().replace("\r", "")[:QUOTE_MAX],
        "note": str(note or "")[:300],
    }
    row["fp"] = _fp(row)
    p = _path(aid)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = list_for(aid, limit=MAX_RECORDS)
    if rows and rows[-1].get("fp") == row["fp"]:
        return dict(row, duplicate=True)
    rows.append(row)
    rows = rows[-MAX_RECORDS:]
    body = "\n".join(json.dumps({k2: v for k2, v in r.items() if k2 != "duplicate"},
                                ensure_ascii=False) for r in rows) + "\n"
    p.write_text(body, encoding="utf-8", newline="\n")
    return row


def list_for(agent_id: str, limit: int = 50) -> list:
    """读证据（按时间升序，最多 limit 条；坏行跳过不抛栈）。"""
    p = _path(str(agent_id or ""))
    if not p.is_file():
        return []
    out = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
    except OSError:
        return []
    return out[-limit:] if limit > 0 else out


def derive(rows: list, fps: dict = None) -> dict:
    """由证据派生状态，返回 {state, verified_ever, counts, stale_*, last_*}。

    `fps` 是 `{site: 当前解析指纹}`；证据里记的 `ctx` 与当前不一致 → 该条过期。
    过期证据不参与「当前可用」判定，但 `verified_ever` 仍保留历史。

    口径（宁可保守）：
      - 新鲜证据里最近一条失败 → `rejected`（当前不可用，保留反例）；
      - 新鲜证据有「真发成功 + 有回复原文」→ `verified`；
      - 新鲜证据只有单点通过 → `seed`；
      - 只有过期证据 → `stale`（配过、但配置变了，需复验）；
      - 什么都没有 → `none`。
    """
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    fps = fps or {}
    counts = {k: 0 for k in KINDS}
    for r in rows:
        k = r.get("kind")
        if k in counts:
            counts[k] += 1

    def is_stale(r: dict) -> bool:
        site, ctx = str(r.get("site") or ""), str(r.get("ctx") or "")
        if not ctx or not site or site not in fps or not fps[site]:
            return False          # 没记上下文/没有当前指纹：无法判断，按新鲜处理
        return ctx != fps[site]

    stale_rows = [r for r in rows if is_stale(r)]
    fresh = [r for r in rows if not is_stale(r)]
    stale_sites = sorted({str(r.get("site")) for r in stale_rows if r.get("site")})

    def verified_in(group: list) -> bool:
        return any(r.get("kind") == "send" and r.get("ok")
                   and str(r.get("quote") or "").strip() for r in group)

    verified_ever = verified_in(rows)
    last = rows[-1] if rows else {}
    state = "none"
    if fresh:
        if last is fresh[-1] and last.get("ok") is False:
            state = "rejected"
        elif verified_in(fresh):
            state = "verified"
        elif any(r.get("ok") for r in fresh):
            state = "seed"
        else:
            state = "rejected"
    elif rows:
        state = "stale"
    return {
        "state": state,
        "state_label": STATE_LABELS.get(state, state),
        "verified_ever": verified_ever,
        "counts": counts,
        "total": len(rows),
        "stale_count": len(stale_rows),
        "stale_sites": stale_sites,
        "last_at": str(last.get("at") or ""),
        "last_kind": str(last.get("kind") or ""),
        "last_ok": last.get("ok"),
        "last_quote": str(last.get("quote") or "")[:200],
        "last_note": str(last.get("note") or "")[:200],
        "last_locator": str(last.get("locator") or "")[:200],
    }


def _current_fps(rows: list) -> dict:
    """行里出现过的站点 → 当前解析指纹（取不到的不放进去，视为未知上下文）。"""
    from . import parsers
    out = {}
    for r in rows:
        site = str(r.get("site") or "")
        if site and site not in out:
            try:
                out[site] = parsers.fingerprint(site)
            except Exception:  # noqa: BLE001
                out[site] = ""
    return out


def summary(agent_id: str) -> dict:
    rows = list_for(agent_id)
    return derive(rows, _current_fps(rows))


def all_summaries() -> dict:
    """{agent_id: summary}，只含有证据文件的执行体。"""
    out = {}
    d = paths.evidence_dir()
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.jsonl")):
        rows = list_for(p.stem)
        out[p.stem] = derive(rows, _current_fps(rows))
    return out


def compact(agent_id: str) -> dict:
    """投影用精简版：页面只需要状态、条数、过期与最后一条摘要。"""
    s = summary(agent_id)
    return {"state": s["state"], "label": s["state_label"],
            "verified_ever": s["verified_ever"], "total": s["total"],
            "stale_count": s["stale_count"], "stale_sites": s["stale_sites"],
            "last_at": s["last_at"], "last_kind": s["last_kind"],
            "last_ok": s["last_ok"], "last_quote": s["last_quote"][:80]}


def selfcheck() -> int:
    """离线自检：三态派生 + 去重 + 坏行容错（不碰浏览器）。"""
    import tempfile
    from pathlib import Path
    import os

    fails = []

    def ck(cond, name, extra=""):
        print(("  [PASS] " if cond else "  [FAIL] ") + name + (("：" + extra) if extra and not cond else ""))
        if not cond:
            fails.append(name)

    old = os.environ.get(paths.ENV_ROOT)
    tmp = tempfile.mkdtemp(prefix="agentdesk-ev-")
    os.environ[paths.ENV_ROOT] = tmp
    try:
        paths.ensure()
        registry.save_agent({"id": "ev-1", "name": "证据一号", "role_key": "dev"})
        ck(derive([])["state"] == "none", "空证据 → none")
        add("ev-1", "preflight", True, locator="https://x", quote="输入框在")
        ck(derive(list_for("ev-1"))["state"] == "seed", "只有预检 → seed")
        add("ev-1", "send", True, locator="sessions/a.md", quote="收到")
        s = derive(list_for("ev-1"))
        ck(s["state"] == "verified" and s["verified_ever"], "真发带原文 → verified")
        # 无原文的「真发成功」不能算 verified（负向对照）——但仍算单点旁证 seed。
        registry.save_agent({"id": "ev-2", "name": "证据二号", "role_key": "dev"})
        add("ev-2", "send", True, locator="sessions/b.md", quote="")
        s2 = derive(list_for("ev-2"))
        ck(s2["state"] == "seed" and not s2["verified_ever"],
           "真发成功但没有回复原文 → 不算 verified（负对照）",
           "state=%s verified_ever=%s" % (s2["state"], s2["verified_ever"]))
        # 最后一条失败 → rejected，但 verified_ever 仍为真
        add("ev-1", "send", False, note="配额受限")
        s = derive(list_for("ev-1"))
        ck(s["state"] == "rejected" and s["verified_ever"],
           "最近失败 → rejected，且保留曾经验证过")
        # 重复观测不重复落盘
        n0 = len(list_for("ev-2"))
        add("ev-2", "send", True, locator="sessions/b.md", quote="")
        ck(len(list_for("ev-2")) == n0, "同一观测重复写入被去重")
        # 坏行容错
        p = Path(tmp) / "data" / "evidence" / "ev-1.jsonl"
        with p.open("a", encoding="utf-8") as f:
            f.write("{不是 JSON}\n")
        ck(len(list_for("ev-1")) >= 3, "坏行不影响读取")
        # 未登记执行体拒绝写野证据
        try:
            add("nosuch", "preflight", True)
            ck(False, "未登记执行体必须拒绝")
        except ValueError:
            ck(True, "未登记执行体必须拒绝")
        ck(all_summaries().get("ev-1", {}).get("state") == "rejected", "all_summaries 汇总")

        # ── 证据过期：解析配置一变，旧证据必须失效 ──
        from . import parsers
        registry.save_agent({"id": "ev-5", "name": "证据五号", "role_key": "dev"})
        add("ev-5", "send", True, site="kimi", locator="sessions/d.md", quote="收到")
        ck(summary("ev-5")["state"] == "verified", "带上下文的真发证据 → verified")
        parsers.save("kimi", {"selectors": {"reply": ["div.改过了"]}})
        s = summary("ev-5")
        ck(s["state"] == "stale" and s["stale_count"] >= 1 and s["verified_ever"],
           "解析配置改了 → 旧证据过期（stale），但保留曾验证过",
           "state=%s stale=%s" % (s["state"], s["stale_count"]))
        add("ev-5", "preflight", True, site="kimi", quote="新配置预检通过")
        ck(summary("ev-5")["state"] == "seed", "改配置后重新取证 → 回到 seed（不再是 verified）")
    finally:
        if old is None:
            os.environ.pop(paths.ENV_ROOT, None)
        else:
            os.environ[paths.ENV_ROOT] = old
    print("证据链自检：13 项，失败 %d 项" % len(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(selfcheck())
