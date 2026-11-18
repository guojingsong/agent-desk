#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""逐站只读复核登录态，并把结果写回 AgentDesk 名册。

判据与 pro5 `sites_admin.probe` / agent-desk `sites.assess` 同一套：
    可用 / 落地页 / 游客态 / 需登录 / 非对话页 / 待核 / 未打开

只做：打开站点 URL → 等 readyState → 读 DOM 判定 → 关标签页。
不做：点击、输入、发送、滚动；不读凭据。

用法：
    python tools/check_sites.py                # 复核并写回名册
    python tools/check_sites.py --dry          # 只复核，不写回
    python tools/check_sites.py --timeout 12   # 单站等待上限
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))

from agentdesk import catalog, cdp, paths, registry, sites  # noqa: E402

SITES_FILE = Path(r"L:/githubworkspace/_运行时数据/sites/sites.json")


def enabled_sites() -> list:
    try:
        d = json.loads(SITES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for sid, v in (d.get("sites") or {}).items():
        if isinstance(v, dict) and v.get("enabled") and sid != "custom":
            out.append(sid)
    return sorted(out)


def _close_tab(port: int, tab_id: str) -> None:
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/json/close/%s" % (port, tab_id),
                               timeout=3).read()
    except Exception:  # noqa: BLE001 - 关不掉不影响结果
        pass


def probe_one(port: int, site_id: str, timeout: float = 10.0,
              settle: float = 5.0) -> dict:
    meta = catalog.get(site_id)
    if not meta or not meta.get("url"):
        return {"site": site_id, "ok": False, "verdict": "无 URL",
                "why": "站点没有可打开的地址", "href": "", "title": ""}
    try:
        tab = cdp.new_tab(port, meta["url"], timeout=8)
    except Exception as exc:  # noqa: BLE001
        return {"site": site_id, "ok": False, "verdict": "未打开",
                "why": "新开标签页失败：%s" % str(exc)[:100], "href": "", "title": ""}
    ws = str((tab or {}).get("webSocketDebuggerUrl") or "")
    tid = str((tab or {}).get("id") or "")
    sess = None
    try:
        sess = cdp.Session(port, ws_url=ws, timeout=8)
        deadline = time.time() + max(2.0, float(timeout))
        while time.time() < deadline:
            try:
                if sess.eval("document.readyState", 3) == "complete":
                    break
            except Exception:  # noqa: BLE001 - 导航中
                pass
            time.sleep(0.4)
        time.sleep(max(0.0, float(settle)))    # SPA 首屏渲染余量
        dom = json.loads(sess.eval(sites._PROBE_JS, 8) or "{}")
        judged = sites.assess({"url": meta["url"]}, dom)
        return {"site": site_id, "name": meta.get("name") or site_id,
                "ok": judged["verdict"] == "可用", "verdict": judged["verdict"],
                "why": judged["why"], "input": judged["input"],
                "login_btn": judged["login_btn"],
                "href": dom.get("href", ""), "title": ""}
    except Exception as exc:  # noqa: BLE001
        return {"site": site_id, "ok": False, "verdict": "未打开",
                "why": "探测失败：%s" % str(exc)[:100], "href": "", "title": ""}
    finally:
        if sess is not None:
            try:
                sess.close()
            except Exception:  # noqa: BLE001
                pass
        if tid:
            _close_tab(port, tid)


def _status_of(r: dict) -> str:
    """状态看「登录且可用」，不看是否停在入口页。

    通道未接入是另一件事，写进 note；不能因为通道没接就把已登录的智能体标成离线。
    """
    if r.get("verdict") == "可用":
        return "active"
    if r.get("input") and not r.get("login_btn"):
        return "active"          # 入口页但有输入框、无登录键 = 已登录可用
    if r.get("login_btn") or r.get("verdict") in ("游客态", "需登录"):
        return "paused"
    if r.get("verdict") == "未打开":
        return "offline"
    return "standby"


def write_back(results: list) -> list:
    changed = []
    for r in results:
        aid = "web-%s" % r["site"]
        try:
            a = registry.get_agent(aid)
        except ValueError:
            continue
        status = _status_of(r)
        bits = ["2026-11-16 复核：%s" % r["verdict"]]
        bits.append("输入框在" if r.get("input") else "未见输入框")
        bits.append("未见登录键" if not r.get("login_btn") else "有登录键")
        bits.append("站点通道未接入")
        note = "；".join(bits)
        if a.get("status") == status and a.get("note") == note:
            continue
        registry.update_agent(aid, status=status, note=note[:300])
        changed.append({"id": aid, "status": status, "verdict": r["verdict"]})
    return changed


def main(argv: list = None) -> int:
    ap = argparse.ArgumentParser(description="逐站只读复核登录态")
    ap.add_argument("--dry", action="store_true", help="只复核，不写回名册")
    ap.add_argument("--timeout", type=float, default=10.0, help="单站等待秒数")
    ap.add_argument("--settle", type=float, default=5.0, help="readyState 完成后再等几秒（SPA）")
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args(argv)
    port = a.port or paths.cdp_port()
    if not cdp.port_open(port):
        print("CDP %d 没开：先启动带 --remote-debugging-port=%d 的浏览器" % (port, port))
        return 2

    ids = enabled_sites()
    if not ids:
        print("sites.json 没有启用站点（%s）" % SITES_FILE)
        return 2

    results = []
    for sid in ids:
        r = probe_one(port, sid, a.timeout, a.settle)
        results.append(r)
        print("%-10s %-6s %s" % (sid, r["verdict"], (r.get("why") or "")[:60]))

    out_dir = paths.data() / "site-checks"
    out_dir.mkdir(parents=True, exist_ok=True)
    record = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "mode": "read-only",
              "total": len(results), "usable": sum(1 for r in results if r["ok"]),
              "results": results}
    (out_dir / "latest.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not a.dry:
        changed = write_back(results)
        print("\n写回名册：%d 个状态更新" % len(changed))
        for c in changed:
            print("  %-12s -> %s (%s)" % (c["id"], c["status"], c["verdict"]))
    print("\n可用 %d / %d；记录：%s" % (record["usable"], record["total"],
                                       out_dir / "latest.json"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
