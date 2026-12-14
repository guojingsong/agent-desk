# -*- coding: utf-8 -*-
"""工人进程：消费 CD 派发目录里的工作单，干完把证据写回同一目录。

## 为什么是「目录契约」而不是 RPC

CD 的派发闭环（`dispatch.claim_next`）已经把工单落成两个文件：

    collab/dispatch/<CODE>.md            自包含工作包（人/执行体都读得懂）
    collab/dispatch/<CODE>.order.json    机器读的工单（package / lease / assignee）

本模块**只读这两个文件、只写一个证据文件**，不 import CD 的任何代码：

    collab/dispatch/<CODE>.evidence.json 工人交的证据（主控用 collect 收）

这样两个仓库零耦合，远程机只要能看到这个目录就能当工人；CD 那边换了实现也不影响。

## 三条纪律

1. **显式授权**：作业根必须由调用方显式给出（`--worker <path>`），不靠环境猜。
   给路径 = 授权；不给 = 不干活。这是 SSH authorized_keys 的口径，不是"默认允许"。
2. **失败也交证据**：跑挂了要写 `ok=false` + 原因。空手不交会让主控只能看到
   "卡在 claimed"，分不清是工人没干还是干砸了。
3. **幂等**：已有 `.evidence.json` 的工单默认跳过（除非 --force），避免重复跑烧 token。

## 与 agentloop 的关系

本模块只负责「找活、喂活、收活」，真正的工具循环在 `agentloop`（带围栏）。
围栏由此处的作业根决定：agent 的写入仍受 `WRITE_DIRS` 约束，不会因为换了工程根
就获得越权写盘能力。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

DISPATCH_DIR = ("collab", "dispatch")
EVIDENCE_SUFFIX = ".evidence.json"
ORDER_SUFFIX = ".order.json"


def dispatch_dir(project_root) -> Path:
    return Path(project_root).resolve().joinpath(*DISPATCH_DIR)


def scan(project_root, include_done: bool = False) -> list:
    """列出待办工单。按 order.json 的 mtime 升序（先来的先干）。

    `include_done=True` 时把已有证据的也列出来（只读盘点用）。
    """
    d = dispatch_dir(project_root)
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*%s" % ORDER_SUFFIX), key=lambda x: x.stat().st_mtime):
        code = p.name[:-len(ORDER_SUFFIX)]
        ev = d / (code + EVIDENCE_SUFFIX)
        done = ev.is_file()
        if done and not include_done:
            continue
        try:
            order = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            out.append({"code": code, "order_path": str(p), "broken": str(exc)[:200]})
            continue
        out.append({"code": code, "order_path": str(p), "evidence_path": str(ev),
                    "done": done, "order": order})
    return out


def _brief(order: dict) -> dict:
    """工单摘要（给 --dry 和返回体用，不含正文）。"""
    return {"code": order.get("code") or "", "task_id": order.get("task_id") or "",
            "title": order.get("title") or "", "assignee": order.get("assignee") or "",
            "legacy": bool(order.get("legacy")),
            "cases": order.get("cases") or {}}


def _read_package(project_root, order: dict) -> str:
    rel = str(order.get("package") or "").strip()
    if not rel:
        raise ValueError("工单缺 package 字段（不知道工作包在哪）")
    p = Path(project_root).resolve() / rel
    if not p.is_file():
        raise ValueError("工作包不存在：%s" % rel)
    return p.read_text(encoding="utf-8")


def _prompt(package: str, order: dict) -> str:
    """把工作包喂给 agent 的完整指令。强调「按判据自证」和「边界」。"""
    return (
        package.rstrip()
        + "\n\n---\n\n"
        + "你现在是这张卡的执行工人。要求：\n"
        + "1. 严格按上面的「边界」写盘，越界会被工具拒绝；\n"
        + "2. 做完必须自己跑一遍「完成标准与证据」里的命令，把真实输出留在结论里；\n"
        + "3. 不要声称没跑过的结果，不要编造文件内容；\n"
        + "4. 无法完成时，说清卡在哪一步、缺什么，不要硬撑。\n"
        + "5. 结束时给一段「结论」：做了什么 / 产出位置 / 运行证据 / 没做什么。\n"
    )


def work_one(project_root, agent_id: str, item: dict, max_steps: int = 10,
             allow_write: bool = True) -> dict:
    """干一张工单：跑 agentloop → 写证据。**失败也写证据**。"""
    from . import api_channel

    root = Path(project_root).resolve()
    order = item.get("order") or {}
    code = item.get("code") or "unknown"
    ev_path = Path(item.get("evidence_path") or (dispatch_dir(root) / (code + EVIDENCE_SUFFIX)))

    if item.get("broken"):
        payload = {"ok": False, "agent": agent_id, "code": code,
                   "error": "工单读不出来：%s" % item["broken"],
                   "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        ev_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
        return payload

    try:
        package = _read_package(root, order)
    except (OSError, ValueError) as exc:
        payload = {"ok": False, "agent": agent_id, "code": code,
                   "error": str(exc), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        ev_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
        return payload

    t0 = time.time()
    try:
        loop = api_channel.run_loop(agent_id, _prompt(package, order),
                                    allow_write=allow_write, max_steps=max_steps,
                                    root=str(root))
        ok = bool(loop.get("ok"))
        payload = {
            "ok": ok,
            "agent": agent_id,
            "code": code,
            "task_id": order.get("task_id") or "",
            "mode": "agent-loop",
            "artifacts": loop.get("artifacts") or [],
            "steps": loop.get("steps") or 0,
            "trace": loop.get("trace") or [],
            "usage": loop.get("usage") or {},
            "final": str(loop.get("final") or "")[:6000],
            "error": str(loop.get("error") or "")[:1000],
            "elapsed_s": round(time.time() - t0, 1),
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "note": "由 worker 领取 %s 后自动落盘；主控用 task --action collect 收" % code,
        }
    except Exception as exc:  # noqa: BLE001 - 工人崩了也必须留下可核原因
        payload = {"ok": False, "agent": agent_id, "code": code,
                   "error": "%s: %s" % (type(exc).__name__, str(exc)[:500]),
                   "elapsed_s": round(time.time() - t0, 1),
                   "at": time.strftime("%Y-%m-%d %H:%M:%S")}

    ev_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
    return payload


def work(project_root, agent_id: str, max_tasks: int = 1, dry: bool = False,
         force: bool = False, max_steps: int = 10, any_assignee: bool = False) -> dict:
    """扫描并干活。返回 {ok, scanned, worked, skipped, items:[...]}。

    `dry=True` 只列待办，不读包不跑模型——用于确认「有没有活」而不烧 token。

    **不抢别人的活**：工单的 `assignee` 非空且不是自己时跳过（留给那个工人）。
    `any_assignee=True` 才领所有——用于单工人兜底，不能让多工人并发时互相抢单。
    assignee 为空的老工单视为「谁都能领」。
    """
    root = Path(project_root).resolve()
    items = scan(root, include_done=force)
    pending = [x for x in items if force or not x.get("done")]
    if not any_assignee:
        pending = [x for x in pending
                   if not (x.get("order") or {}).get("assignee")
                   or (x.get("order") or {}).get("assignee") == agent_id]
    out = {"ok": True, "root": str(root), "scanned": len(items),
           "worked": 0, "skipped": 0, "items": []}

    if dry:
        out["items"] = [_brief(x.get("order") or {}) for x in pending]
        return out

    for item in pending[:max(1, int(max_tasks))]:
        payload = work_one(root, agent_id, item, max_steps=max_steps)
        out["worked"] += 1 if payload.get("ok") else 0
        out["skipped"] += 0 if payload.get("ok") else 1
        out["items"].append({"code": payload.get("code"), "ok": payload.get("ok"),
                             "error": payload.get("error") or "",
                             "steps": payload.get("steps") or 0,
                             "evidence": str(item.get("evidence_path") or "")})
    return out


def selfcheck() -> int:
    """离线自检：目录契约的扫描/跳过/证据落盘，全在临时目录。"""
    import tempfile
    ok = bad = 0

    def ck(cond, label):
        nonlocal ok, bad
        if cond:
            ok += 1
            print("  ✓", label)
        else:
            bad += 1
            print("  ✗", label)

    print("agentdesk.worker 自检")
    print("-" * 52)
    with tempfile.TemporaryDirectory(prefix="agentdesk_worker_") as td:
        root = Path(td)
        d = dispatch_dir(root)
        d.mkdir(parents=True)
        (d / "A-1.order.json").write_text(json.dumps({
            "task_id": "tk-1", "code": "A-1", "title": "样例",
            "package": "collab/dispatch/A-1.md", "assignee": "ds-qa-1"}), encoding="utf-8")
        (d / "A-1.md").write_text("# 工作包\n", encoding="utf-8")

        ck(len(scan(root)) == 1, "扫描到 1 张待办")
        ck(scan(root)[0]["code"] == "A-1", "工单 code 正确")
        (d / "A-1.evidence.json").write_text("{}", encoding="utf-8")
        ck(len(scan(root)) == 0, "已有证据默认跳过")
        ck(len(scan(root, include_done=True)) == 1, "include_done 能看到已完成")

        out = work(root, "ds-qa-1", dry=True)
        ck(out["items"] == [] or isinstance(out["items"], list), "dry 返回列表")
        out2 = work(root, "ds-qa-1", dry=True, force=True)
        ck(out2["items"][0]["code"] == "A-1", "force+dry 能看到已完成工单")
        ck(out2["items"][0]["cases"] == {}, "摘要携带 cases 字段")

        (d / "B-2.order.json").write_text("{bad json", encoding="utf-8")
        scanned = scan(root, include_done=True)
        ck(any(x.get("broken") for x in scanned), "坏工单被标记而不是抛栈")
    print("-" * 52)
    print("通过 %d 项，失败 %d 项" % (ok, bad))
    return 0 if bad == 0 else 1
