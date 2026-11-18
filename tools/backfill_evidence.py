# -*- coding: utf-8 -*-
"""回填证据链：把「已经发生过的验证」转成结构化证据。

来源只有两处，都是既有事实，不新编：

1. `data/sessions/<agent>-<stamp>.md` 归档 —— **硬证据**：
   有问有答、有站点、有时间，转成 `kind=send, ok=true, quote=答文`。
2. 名册 note 里写明「真发验证」的执行体 —— **单点证据**：
   当时是页面上只读确认到回复，没留归档文件，转成 `kind=manual`，
   note 明写「无归档，仅会话内确认」，**不冒充 verified**。

幂等：同一 (agent, kind, locator, quote) 只写一次（evidence.add 自带指纹去重）。

用法：
    python tools/backfill_evidence.py --dry
    python tools/backfill_evidence.py
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agentdesk import evidence, paths, registry  # noqa: E402

FM = re.compile(r"^---\s*$(.*?)^---\s*$", re.S | re.M)


def parse_archive(p: Path) -> dict:
    text = p.read_text(encoding="utf-8", errors="replace")
    meta = {}
    m = FM.search(text)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
    body = text[m.end():] if m else text
    ans = ""
    if "## 答" in body:
        ans = body.split("## 答", 1)[1]
        ans = ans.split("\n", 1)[1] if "\n" in ans else ""
    return {"agent": meta.get("agent", ""), "site": meta.get("site", ""),
            "at": meta.get("asked_at", ""), "reply": ans.strip(),
            "stable": meta.get("stable", ""), "path": p}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只打印计划，不写盘")
    a = ap.parse_args()
    paths.ensure()
    known = {x["id"] for x in registry.load_agents()}

    plan = []
    # 1) 归档 → send 硬证据
    for p in sorted(paths.sessions_dir().glob("*.md")):
        info = parse_archive(p)
        if info["agent"] in known and info["reply"]:
            plan.append({"agent": info["agent"], "kind": "send", "ok": True,
                         "site": info["site"], "locator":
                         "sessions/%s" % p.name,
                         "quote": info["reply"][:400],
                         "note": "由归档回填（stable=%s）" % info["stable"]})

    # 2) 名册 note 里的真发记录 → manual 单点证据（只补没有 send 证据的）
    #    注意：note 里写「真发受阻/失败/游客态」的是**失败**，必须记 ok=False，
    #    否则回填本身就在注水（Kimi 的「真发受阻」曾被子串匹配误判成通过）。
    NEG = ("受阻", "失败", "重定向", "游客", "需登录", "不可用", "未发送", "发不出去")
    have_send = {x["agent"] for x in plan}
    for ag in registry.load_agents():
        aid, note = ag["id"], str(ag.get("note") or "")
        if aid in have_send or "真发" not in note:
            continue
        if ag.get("kind") not in ("web", "api"):
            continue
        ok = not any(k in note for k in NEG)
        plan.append({"agent": aid, "kind": "manual", "ok": ok,
                     "site": ag.get("site", ""), "locator": "agents/%s.md" % aid,
                     "quote": note[:400],
                     "note": ("由名册 note 回填：真发受阻，留作反例" if not ok
                              else "由名册 note 回填：无归档文件，仅会话内只读确认，不冒充 verified")})

    if a.dry:
        for x in plan:
            print("[DRY] %-12s %-8s ok=%-5s %s | %s" % (x["agent"], x["kind"],
                                                        x["ok"], x["locator"],
                                                        x["quote"][:60]))
        print("合计 %d 条待回填" % len(plan))
        return 0

    wrote = skipped = 0
    for x in plan:
        try:
            row = evidence.add(x["agent"], x["kind"], x["ok"], locator=x["locator"],
                               quote=x["quote"], note=x["note"], site=x["site"])
        except Exception as exc:  # noqa: BLE001
            print("跳过 %s：%s" % (x["agent"], str(exc)[:80]))
            skipped += 1
            continue
        if row.get("duplicate"):
            skipped += 1
        else:
            wrote += 1
            print("写入 %-12s %-8s %s" % (x["agent"], x["kind"], x["locator"]))
    print("回填完成：写入 %d 条，跳过 %d 条（已存在）" % (wrote, skipped))

    for aid in sorted({x["agent"] for x in plan}):
        s = evidence.summary(aid)
        print("  %-12s %-8s 证据 %d 条" % (aid, s["state_label"], s["total"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
