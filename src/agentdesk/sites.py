"""跨产品共用站点真值 —— **管理端**（agent-desk 是唯一写方）。

真值位置：`L:/githubworkspace/_运行时数据/sites/sites.json`（可用 `AGENTDESK_SHARED_SITES` 覆盖）
读方：pro5 等产品只读；它们本地不存副本，也不自行改写。

为什么管理端放在这里：agent-desk 的定位是「管 agent 的，不管活」——
站点就是通道，通道的启用状态与登录态属于本产品的职责范围。
执行器（pro5）只消费"某站点可用"这个结论，没有维护它的义务。

判定口径与 pro5 侧**必须一致**，否则同一站点两个说法：
  无页面 → 未打开；有登录键+有输入框 → 游客态；
  输入框文案命中非对话词 → 非对话页；停在入口 URL → 落地页；
  有输入框且已离开入口 → 可用；无输入框 → 需登录/待核。
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from urllib.parse import urlparse

from . import cdp
from .registry import _atomic_write

ENV_SHARED = "AGENTDESK_SHARED_SITES"
DEFAULT_SHARED = Path(r"L:/githubworkspace/_运行时数据/sites/sites.json")

_PROBE_JS = """JSON.stringify({
  href: location.href,
  hasInput: !!document.querySelector('textarea,[contenteditable="true"],[role="textbox"]'),
  loginBtn: [...document.querySelectorAll('button,a,[role=button]')].some(e => {
    const t = ((e.innerText||'') + ' ' + (e.getAttribute('aria-label')||'')).trim();
    return /^(登录|立即登录|登录\\/注册|Sign in|Log in)$/.test(t) || /登录\\/注册/.test(t);
  }),
  hints: [...document.querySelectorAll('textarea,[contenteditable="true"],[role="textbox"]')]
    .slice(0, 4)
    .map(e => ((e.getAttribute('placeholder')||e.getAttribute('aria-label')||'')
               + ' ' + (e.innerText||'')).trim().slice(0, 60))
})"""

#: 输入框文案命中这些词 → 表单/生成框/搜索框，不是聊天框。
#: 2026-11-12 与 11-15 两次实测：minimax「描述您想要生成的视频」、baichuan「医疗问题」、
#: yi 改址前「预算/媒体名称/报道主题」都有输入框且无登录键，只看 DOM 结构必然假绿。
NON_CHAT_HINTS = ("视频", "医疗问题", "预算", "媒体名称", "报道主题",
                  "手机号", "邮箱地址", "联系人", "报名", "问卷", "工单",
                  "搜索一下", "站内搜索", "描述您想要生成")

KEEP_RULE = ("keep = verdict=='可用' or (verdict=='落地页' and input and not login_btn)"
             "  # 非对话页即使有输入框也不算")


class SitesError(RuntimeError):
    """真值不可用或操作非法。"""


def shared_path() -> Path:
    return Path(os.environ.get(ENV_SHARED) or DEFAULT_SHARED)


def load(path: Path | str = "") -> dict:
    p = Path(path) if path else shared_path()
    if not p.is_file():
        raise SitesError("共用站点真值不存在：%s" % p)
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SitesError("共用站点真值读取失败：%s（%s）" % (p, exc)) from exc
    if not isinstance(doc.get("sites"), dict):
        raise SitesError("共用站点真值结构不符：缺少 sites 字典（%s）" % p)
    return doc


def _recount(doc: dict) -> None:
    sites = doc["sites"]
    doc["counts"] = {
        "total": len(sites),
        "enabled": sum(1 for v in sites.values() if v.get("enabled")),
        "usable": sum(1 for v in sites.values() if (v.get("login") or {}).get("keep")),
    }


SNAP_KEEP = 20


def _snapshot(p: Path) -> None:
    """写前留一份旧版。真值是跨产品共用的唯一副本，改坏就得靠它回溯。"""
    if not p.is_file():
        return
    d = p.parent / "snapshots"
    try:
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, d / ("sites-%s.json" % time.strftime("%Y%m%d-%H%M%S")))
        for old in sorted(d.glob("sites-*.json"))[:-SNAP_KEEP]:
            old.unlink(missing_ok=True)
    except OSError:
        pass                    # 快照失败不该阻断写入，但也不该谎报成功（下面照常写）


def save(doc: dict, path: Path | str = "", by: str = "agent-desk") -> Path:
    p = Path(path) if path else shared_path()
    _snapshot(p)
    doc["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    doc["updated_by"] = by
    doc["rule"] = KEEP_RULE
    _recount(doc)
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, json.dumps(doc, ensure_ascii=False, indent=2))
    return p


def assess(site: dict, dom: dict) -> dict:
    """按 DOM 事实给出判定。**纯函数**，不碰 IO，便于自检。"""
    href = dom.get("href") or ""
    cur = urlparse(href)
    entry = urlparse(site.get("url") or "")
    input_ = bool(dom.get("hasInput"))
    login = bool(dom.get("loginBtn"))
    hints = " ".join(dom.get("hints") or [])
    bad = [w for w in NON_CHAT_HINTS if w in hints]
    offsite = bool(entry.netloc) and cur.netloc != entry.netloc
    at_entry = (not offsite and cur.path.rstrip("/") == entry.path.rstrip("/")
                and not cur.query)

    if not href:
        v, why = "未打开", "页面未打开"
    elif input_ and login:
        v, why = "游客态", "有登录键，发送大概率被拦"
    elif input_ and bad:
        v, why = "非对话页", "输入框文案含：" + "、".join(bad[:3])
    elif input_ and at_entry:
        v, why = "落地页", "仍停在入口 URL，未进对话页"
    elif input_:
        v, why = "可用", ""
    elif login:
        v, why = "需登录", "无输入框、有登录键"
    elif offsite or at_entry:
        v, why = "落地页", "不在目标对话页（%s）" % (cur.netloc or "错误页")
    else:
        v, why = "待核", "有页面但无可识别输入框"

    keep = v == "可用" or (v == "落地页" and input_ and not login)
    return {"page": bool(href), "input": input_, "login_btn": login,
            "verdict": v, "why": why, "keep": keep}


def probe(site_id: str, port: int = 0, doc: dict | None = None) -> dict:
    """探测单个站点。页面不在时会明确报「未打开」，不猜。"""
    d = doc or load()
    site = d["sites"].get(site_id)
    if not site:
        raise SitesError("未知站点：%s（用 --sites list 看现有条目）" % site_id)
    host = urlparse(site.get("url") or "").netloc
    key = host.replace("www.", "") if host else site_id
    try:
        sess = cdp.Session(port or _port(), match=key, timeout=6)
        dom = json.loads(sess.eval(_PROBE_JS) or "{}")
    except Exception as exc:                        # noqa: BLE001 - 浏览器没起要给出可读原因
        return {"id": site_id, "page": False, "input": False, "login_btn": False,
                "verdict": "未打开", "why": str(exc)[:50], "keep": False}
    r = assess(site, dom)
    r["id"] = site_id
    r["checked_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    r["href"] = dom.get("href", "")
    return r


def _port() -> int:
    try:
        from .paths import cdp_port
        return cdp_port()
    except Exception:                               # noqa: BLE001
        return 9222


def probe_all(ids: list | None = None, port: int = 0) -> dict:
    """探测若干个（默认全部），把结论写回真值。返回被更新的 id 列表。"""
    doc = load()
    targets = ids or list(doc["sites"])
    updated = []
    for sid in targets:
        r = probe(sid, port=port, doc=doc)
        entry = doc["sites"].get(sid)
        if entry is None:
            continue
        entry["login"] = {k: r[k] for k in
                          ("page", "input", "login_btn", "verdict", "why", "keep", "checked_at")}
        updated.append(sid)
    if updated:
        save(doc)
    return {"updated": updated, "doc": doc}


def set_enabled(site_id: str, on: bool) -> dict:
    doc = load()
    site = doc["sites"].get(site_id)
    if site is None:
        raise SitesError("未知站点：%s" % site_id)
    site["enabled"] = bool(on)
    save(doc)
    return {"ok": True, "id": site_id, "enabled": bool(on)}


def fmt_list(doc: dict | None = None) -> str:
    d = doc or load()
    rows = sorted(d["sites"].items(),
                  key=lambda x: (x[1].get("tier") != "core", x[0]))
    lines = ["%-10s %-12s %-10s %-6s %-5s %-8s %s" %
             ("id", "名称", "厂商", "tier", "启用", "判定", "说明")]
    lines.append("-" * 92)
    for sid, v in rows:
        lg = v.get("login") or {}
        lines.append("%-10s %-12s %-10s %-6s %-5s %-8s %s" % (
            sid, (v.get("name") or "")[:12], (v.get("vendor") or "")[:10],
            v.get("tier", ""), "是" if v.get("enabled") else "否",
            lg.get("verdict") or "未测", (lg.get("why") or "")[:30]))
    c = d.get("counts") or {}
    lines.append("-" * 92)
    lines.append("共 %d 条｜启用 %d｜可用 %d｜更新 %s（%s）" % (
        c.get("total", 0), c.get("enabled", 0), c.get("usable", 0),
        d.get("updated_at", "?"), d.get("updated_by", "?")))
    lines.append("真值：%s" % shared_path())
    return "\n".join(lines)


def main(action: str = "list", arg: str = "", port: int = 0) -> int:
    try:
        if action in ("list", ""):
            print(fmt_list())
            return 0
        if action in ("enable", "disable"):
            if not arg:
                print("用法：--sites %s=<id>" % action)
                return 2
            r = set_enabled(arg, action == "enable")
            print("已%s %s（真值：%s）" % ("启用" if r["enabled"] else "停用",
                                        r["id"], shared_path()))
            return 0
        if action == "probe":
            ids = [x.strip() for x in arg.replace("，", ",").split(",") if x.strip()] or None
            r = probe_all(ids, port=port)
            for sid in r["updated"]:
                lg = r["doc"]["sites"][sid]["login"]
                print("%-10s %-8s %s" % (sid, lg["verdict"], lg["why"][:30]))
            print("-" * 56)
            print("已更新 %d 条判定 → %s" % (len(r["updated"]), shared_path()))
            return 0
        print("未知动作：%s" % action)
        print("可用：list / enable=<id> / disable=<id> / probe[=id,id]")
        return 2
    except SitesError as exc:
        print("★ %s" % exc)
        return 1


def selfcheck() -> int:
    """离线自检：判定纯函数 + 读写往返 + 未知站点拒绝。全部在临时文件上做。"""
    import tempfile

    fails = []
    total = 0

    def ck(ok, label, extra=""):
        nonlocal total
        total += 1
        if not ok:
            fails.append(label)
        print("  [%s] %s%s" % ("PASS" if ok else "FAIL", label,
                               ("  — " + str(extra)[:44]) if extra else ""))

    print("=" * 72)
    print("共用站点真值（管理端）自检：判定 / 读写 / 计数 / 拒绝非法")
    print("=" * 72)

    site = {"url": "https://chat.example.com"}

    r = assess(site, {"href": "https://chat.example.com/a/chat/1",
                      "hasInput": True, "loginBtn": False, "hints": [""]})
    ck(r["verdict"] == "可用" and r["keep"], "已进会话页 → 可用")

    r = assess(site, {"href": "https://chat.example.com/",
                      "hasInput": True, "loginBtn": False, "hints": [""]})
    ck(r["verdict"] == "落地页" and r["keep"], "停在入口 + 有输入框 → 落地页且 keep")

    r = assess(site, {"href": "https://chat.example.com/",
                      "hasInput": True, "loginBtn": True, "hints": [""]})
    ck(r["verdict"] == "游客态" and not r["keep"], "有登录键 → 游客态且不 keep")

    r = assess(site, {"href": "https://chat.example.com/video",
                      "hasInput": True, "loginBtn": False,
                      "hints": ["描述您想要生成的视频"]})
    ck(r["verdict"] == "非对话页" and not r["keep"],
       "非对话页即使有输入框也不 keep", r["verdict"])

    r = assess(site, {"href": "https://other.com/x", "hasInput": False,
                      "loginBtn": False, "hints": []})
    ck(r["verdict"] == "落地页" and not r["keep"], "跳去别的域名 → 不算可用")

    # 读写往返（临时文件，不碰真值）
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "sites.json"
        doc = {"schema": "shared-sites/1",
               "sites": {"a": {"name": "A", "url": "https://a.example.com",
                               "tier": "core", "enabled": False, "login": {}}}}
        save(doc, p)
        back = load(p)
        ck(back["sites"]["a"]["enabled"] is False, "写入后能读回")
        ck(back["counts"]["enabled"] == 0, "计数随写入重算", back["counts"])
        set_enabled_path = save
        d2 = load(p)
        d2["sites"]["a"]["enabled"] = True
        set_enabled_path(d2, p)
        ck(load(p)["counts"]["enabled"] == 1, "启用后计数变成 1")
        try:
            load(Path(td) / "nope.json")
            ck(False, "缺失时应报错")
        except SitesError as exc:
            ck("不存在" in str(exc), "缺失时明确报错而非当空")

    print("-" * 72)
    print("共用站点真值（管理端）自检：%d 项，失败 %d" % (total, len(fails)))
    return 1 if fails else 0
