# -*- coding: utf-8 -*-
"""统一门禁：一条命令回答「这个仓库现在能不能算收口」。

借鉴 `云匠矩阵-V1.0/范例库` 的做法（`audit.py` 19 项体检 + `--json` + 退出码）：
把散落的判据收成一张表，**输出机器可读结果**，红灯非零退出。
与范例库的五条硬规矩对位：

    可回溯  → 证据链（data/evidence/*.jsonl）必须存在且可指认
    可运行  → 自检/测试/端到端必须真跑，不拿「上次跑过」充数
    带反例  → 模式卡必须能指到具体站点，自动体检项必须有实测站点
    不注水  → 名册写 active 但没证据 = 红灯，不许「看起来能用」
    不漂移  → README 声称的数字必须等于数据算出来的数字

用法：
    python tools/audit.py            # 全量（含 pytest，约 30s）
    python tools/audit.py --quick    # 跳过 pytest / e2e，只查账与静态
    python tools/audit.py --json     # 机器可读
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agentdesk import evidence, paths, patterns, registry, state  # noqa: E402

OUT = ROOT / "out" / "audit.json"


class Reporter:
    def __init__(self) -> None:
        self.items = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.items.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def passed(self) -> int:
        return sum(1 for x in self.items if x["ok"])

    @property
    def ok(self) -> bool:
        return self.total > 0 and self.passed == self.total

    def as_dict(self) -> dict:
        return {"generated_at": registry.now(), "root": str(ROOT),
                "source_sha": paths.source_sha(), "total": self.total,
                "passed": self.passed, "ok": self.ok, "items": self.items}


def _run(args: list, timeout: int = 300) -> tuple:
    """跑子进程判据：返回 (rc, 摘要尾部, 全文)。环境固定 PYTHONPATH=src。

    摘要只用于人看；**判定与计数一律用全文**——2026-11-17 实测：
    只取尾部 2 行会把 pytest 的 "N passed" 切掉，门禁自己造出一个假红灯。
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        p = subprocess.run([sys.executable] + args, cwd=str(ROOT), env=env,
                           capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return 124, "超时 %ds" % timeout, ""
    except OSError as exc:
        return 127, "%s: %s" % (type(exc).__name__, exc), ""
    full = (p.stdout or "") + (p.stderr or "")
    lines = [x for x in full.strip().splitlines() if x.strip()]
    return p.returncode, " | ".join(lines[-3:])[:300], full


def _pytest_summary(text: str) -> int:
    m = re.search(r"(\d+) passed", text or "")
    return int(m.group(1)) if m else -1


def run_audit(quick: bool = False) -> dict:
    r = Reporter()
    paths.ensure()

    # ── 1. 名册合法性 ──────────────────────────────
    try:
        agents = registry.load_agents()
        ids = [a["id"] for a in agents]
        bad_id = [i for i in ids if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", i)]
        bad_st = [a["id"] for a in agents if a.get("status") not in registry.STATUSES]
        bad_kind = [a["id"] for a in agents if a.get("kind") not in registry.KINDS]
        r.check("名册合法性（id / status / kind）",
                not (bad_id or bad_st or bad_kind),
                "坏 id=%s 坏状态=%s 坏类型=%s" % (bad_id[:3], bad_st[:3], bad_kind[:3]))
    except Exception as exc:  # noqa: BLE001
        agents = []
        r.check("名册合法性（id / status / kind）", False,
                "%s: %s" % (type(exc).__name__, exc))

    known = {a["id"] for a in agents}

    # ── 2. 不注水：active 的执行体必须有证据 ─────────
    # 只查「本产品真能派发」的类型（web/api），外部执行体（WorkBuddy/马维斯）不驱动，不要求。
    need = [a for a in agents
            if a.get("status") == "active" and a.get("kind") in ("web", "api")
            and not a["id"].startswith(("dev-", "qa-"))]
    missing = [a["id"] for a in need if not evidence.list_for(a["id"], limit=1)]
    r.check("active 的执行体都有证据", not missing,
            "缺证据：%s（%d/%d 有）" % (",".join(missing[:5]), len(need) - len(missing), len(need)))

    # ── 3. 证据不悬空：有证据文件的执行体必须在名册里 ──
    ev_ids = set(evidence.all_summaries())
    orphan = sorted(ev_ids - known)
    r.check("证据不悬空（无孤儿证据文件）", not orphan, "孤儿：%s" % ",".join(orphan[:5]))

    # ── 4. 三态自洽：verified 必须带回复原文 ────────
    bad_verified = []
    for aid in ev_ids & known:
        s = evidence.summary(aid)
        if s["state"] == "verified":
            rows = evidence.list_for(aid)
            ok = any(x.get("kind") == "send" and x.get("ok")
                     and str(x.get("quote") or "").strip() for x in rows)
            if not ok:
                bad_verified.append(aid)
    r.check("verified 必须带回复原文", not bad_verified, "不合格：%s" % ",".join(bad_verified[:5]))

    # ── 5. 模式卡完整性 ────────────────────────────
    pats = patterns.all_patterns()
    need_fields = ("code", "name", "symptom", "check", "fix", "sites")
    incomplete = [p.get("code", "?") for p in pats
                  if any(not p.get(k) for k in need_fields)]
    r.check("模式卡字段完整（%d 条）" % len(pats), not incomplete,
            "缺字段：%s" % ",".join(incomplete[:5]))

    # ── 6. 模式卡引用不悬空（指到的站点要在名册里）──
    dangling = []
    for p in pats:
        for sid in p.get("sites") or []:
            if ("web-%s" % sid) not in known:
                dangling.append("%s→%s" % (p["code"], sid))
    r.check("模式卡站点引用不悬空", not dangling, "悬空：%s" % ",".join(dangling[:5]))

    # ── 7. 模式卡挂的测试真的存在（带反例）─────────
    tests_src = (ROOT / "tests" / "test_offline.py")
    text = tests_src.read_text(encoding="utf-8") if tests_src.is_file() else ""
    declared = [(p["code"], p["test"]) for p in pats if p.get("test")]
    absent = [c for c, t in declared if ("def %s(" % t) not in text]
    r.check("模式卡的回归测试存在（%d 条挂靠）" % len(declared), not absent,
            "找不到：%s" % ",".join(absent[:5]))
    # 自动体检项必须有实测站点，否则等于「写了规则没人用过」
    auto_no_case = [p["code"] for p in pats if p.get("auto") and not p.get("sites")]
    r.check("自动体检项都有实测站点", not auto_no_case, ",".join(auto_no_case[:5]))

    # ── 8. 解析配置可加载且无空组 ──────────────────
    from agentdesk import catalog, parsers
    bad_parser = []
    for s in catalog.all_sites():
        try:
            sel = parsers.load(s["id"])["selectors"]
        except Exception as exc:  # noqa: BLE001
            bad_parser.append("%s(%s)" % (s["id"], type(exc).__name__))
            continue
        empty = [k for k, v in sel.items() if not v]
        if empty:
            bad_parser.append("%s:空 %s" % (s["id"], ",".join(empty)))
    r.check("解析配置可加载且无空组", not bad_parser, "; ".join(bad_parser[:3]))

    # ── 9. 文书不漂移：README 声称的站数 == 证据算出的站数 ──
    # 口径：只看「真发成功且带回复原文」的行，且 site 必须是网页版站点目录里的站点。
    # 早期实现把该执行体的 preflight 等旁证行的 site 也算进来（还把 agent-loop 写的
    # site='api' 当成站点），会把「已真发验证 N 站」吹大；收窄到真发行本身。
    from agentdesk import catalog
    site_ids = {s["id"] for s in catalog.all_sites()}
    verified_sites = set()
    for aid in ev_ids & known:
        for x in evidence.list_for(aid):
            if (x.get("kind") == "send" and x.get("ok")
                    and str(x.get("quote") or "").strip() and x.get("site") in site_ids):
                verified_sites.add(x["site"])
    readme = (ROOT / "README.md").read_text(encoding="utf-8") if (ROOT / "README.md").is_file() else ""
    m = re.search(r"已真发验证\s*(\d+)\s*站", readme)
    claimed = int(m.group(1)) if m else -1
    r.check("README 站数与证据一致", claimed == len(verified_sites),
            "README=%s 证据=%d（%s）" % (claimed if claimed >= 0 else "未写",
                                       len(verified_sites), ",".join(sorted(verified_sites))))

    # ── 10-14. 可跑判据 ───────────────────────────
    rc, tail, _ = _run(["-m", "agentdesk", "--selftest"], timeout=180)
    r.check("离线自检 --selftest", rc == 0, tail)

    rc, tail, _ = _run(["-m", "agentdesk", "--zero-dep"], timeout=120)
    r.check("零依赖扫描 --zero-dep", rc == 0, tail)

    rc, tail, _ = _run(["tools/check_frontend.py"], timeout=180)
    r.check("前端静态检查", rc == 0, tail)

    rc, tail, _ = _run(["tools/verify_selectors.py"], timeout=180)
    r.check("选择器与 V1 一致", rc == 0, tail)

    if quick:
        print("  [SKIP] pytest / e2e（--quick 未跑，不算通过）")
    else:
        rc, tail, _ = _run(["tools/e2e_coldstart.py"], timeout=300)
        r.check("端到端冷启动", rc == 0, tail)
        # 不要重复加 -q：pyproject 的 addopts 已是 "-q"，再给会变 -qq（只剩点、不出总结行）。
        bt = ROOT / (".pytest_tmp_audit_%s" % registry.now().replace(":", "").replace(" ", "-"))
        rc, tail, full = _run(["-m", "pytest", "tests",
                               "--basetemp", str(bt).replace("\\", "/")], timeout=420)
        n = _pytest_summary(full)
        r.check("离线测试 pytest", rc == 0 and n > 0, "passed=%s | %s" % (n, tail))

    # ── 15. 服务单实例 / 源码指纹 ───────────────────
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:8791/api/health", timeout=3) as resp:
            h = json.loads(resp.read().decode("utf-8"))
        same = h.get("source_sha") == paths.source_sha()
        r.check("服务在跑且源码指纹一致", same,
                "服务=%s 磁盘=%s pid=%s" % (h.get("source_sha"), paths.source_sha(), h.get("pid")))
    except Exception as exc:  # noqa: BLE001 - 服务没起不算代码错，但要明说
        r.check("服务在跑且源码指纹一致", False,
                "连不上 8791：%s（起服务再跑本项）" % str(exc)[:80])

    return r.as_dict()


def main() -> int:
    ap = argparse.ArgumentParser(description="AgentDesk 统一门禁")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    ap.add_argument("--quick", action="store_true", help="跳过 pytest/e2e（更快，但不算全绿）")
    a = ap.parse_args()
    rep = run_audit(quick=a.quick)
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print("AgentDesk 门禁 · %s · src %s" % (rep["generated_at"], rep["source_sha"]))
        print("─" * 72)
        for it in rep["items"]:
            print("  [%s] %s%s" % ("PASS" if it["ok"] else "FAIL", it["name"],
                                   ("  — " + it["detail"]) if it["detail"] else ""))
        print("─" * 72)
        print("%d/%d 通过 · %s" % (rep["passed"], rep["total"],
                                   "全绿" if rep["ok"] else "有待修项"))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
