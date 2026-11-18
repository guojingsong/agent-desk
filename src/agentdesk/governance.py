# -*- coding: utf-8 -*-
"""项目治理只读投影 —— 把工程底座的阶段机/评审票/签收纳入统一管理视图。

设计红线（与 V2 的 D2/D3「运行时零 V1 import」同口径）：
    · 纯标准库（sqlite3），**不 import** V1/V2 任何模块，不执行其任何代码；
    · 只以 `mode=ro` 打开治理库，绝不写、不建票、不投票、不签收；
    · 库路径只从 agentdesk.json 的 governance.db 读引用，不硬编码产品数据；
    · 库缺失 / 表缺失 / 读失败一律返回 available=False + note，如实降级，不伪造进度；
    · 本模块只回答「现在什么状态、该不该签」，签收权永远在 human-owner。

为什么是只读投影而不是把治理链搬进来：
    治理真值只有一份（V2 的 engineering.db），搬过来就成第二份状态，必漂移。
    管理面要做的是「把多份真值并排摆给人看」，不是复制它们。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from . import paths

#: 状态机里算「在岗」的状态；其余（done/pending/left）不算当前阶段
ACTIVE_STATES = ("active", "in_progress", "claimed")
#: 闸门阶段（gate=1）；展示时标出来，提示这些阶段必须过评审才能推进
GATE_ACTIVE = 1


def _config() -> dict:
    try:
        raw = json.loads(paths.config_file().read_text(encoding="utf-8"))
        gov = raw.get("governance") or {}
        return {"db": str(gov.get("db") or ""), "label": str(gov.get("label") or "项目治理")}
    except (OSError, ValueError):
        return {"db": "", "label": "项目治理"}


def db_path() -> Path:
    return Path(_config()["db"]).expanduser()


def _connect_ro():
    """以只读模式打开；库不存在返回 (None, 原因)。"""
    raw = str(_config()["db"] or "").strip()
    if not raw:
        return None, "未配置治理库（agentdesk.json → governance.db）"
    p = db_path()
    if not p.is_file():
        return None, "治理库不存在：%s" % p
    try:
        con = sqlite3.connect("file:%s?mode=ro" % str(p).replace("\\", "/"), uri=True)
        con.row_factory = sqlite3.Row
        return con, ""
    except sqlite3.Error as exc:
        return None, "治理库只读打开失败：%s" % exc


def _rows(con, sql, params=()):
    try:
        return [dict(r) for r in con.execute(sql, params).fetchall()]
    except sqlite3.Error:
        return None            # 表缺失 → 与「空」区分开


def _table_exists(con, name: str) -> bool:
    try:
        row = con.execute("select 1 from sqlite_master where type='table' and name=?", (name,)).fetchone()
        return bool(row)
    except sqlite3.Error:
        return False


def summary() -> dict:
    """治理总览：进度、当前阶段、闸门、本阶段票、最近事件。

    返回结构固定（字段恒定），库不可用时字段仍在、值为空 + available=False，
    这样页面契约不随数据源抖动而崩。
    """
    base = {
        "available": False, "note": "", "label": _config()["label"],
        "db": str(db_path()), "stages": [], "current": "", "current_name": "",
        "total": 0, "done": 0, "gate_open": 0, "finished": False,
        "reviews": [], "pending_sign": 0, "my_action": "", "events": [],
    }
    con, why = _connect_ro()
    if con is None:
        base["note"] = why
        return base
    try:
        if not _table_exists(con, "stages"):
            base["note"] = "治理库缺少 stages 表（不是 V2 工程库？）"
            return base

        stages = _rows(con, "select stage_id,seq,name,gate,rule,status from stages order by seq") or []
        done = sum(1 for s in stages if s.get("status") == "done")
        active = [s for s in stages if s.get("status") in ACTIVE_STATES]
        cur = active[0] if active else None
        base.update({
            "available": True,
            "stages": [{"id": s["stage_id"], "seq": s["seq"], "name": s["name"],
                        "gate": bool(s["gate"]), "rule": s["rule"],
                        "status": s["status"]} for s in stages],
            "total": len(stages), "done": done,
            "current": cur["stage_id"] if cur else "",
            "current_name": cur["name"] if cur else "",
            "gate_open": sum(1 for s in active if s.get("gate")),
            # 全部 done 且没有任何 active → 结项（与 V2 的 engine plan「工程已完成」同口径）
            "finished": bool(stages) and done == len(stages) and not active,
        })

        # 评审票：本阶段（含重评命名空间）在前，其余不混入「该不该签」判断
        if _table_exists(con, "reviews"):
            revs = _rows(con, "select code,kind,stage_id,verdict,reviewer,deliverer,"
                              "signer,signed_at,pack_ref,updated_at from reviews "
                              "order by updated_at desc limit 60") or []
            prefix = base["current"]
            def _relevant(r):
                sid = str(r.get("stage_id") or "")
                return bool(prefix) and (sid == prefix or sid.startswith(prefix + "R"))
            base["reviews"] = [{**r, "relevant": _relevant(r)} for r in revs]
            base["pending_sign"] = sum(
                1 for r in base["reviews"]
                if r["relevant"] and r.get("verdict") == "approve" and not r.get("signer"))
            base["my_action"] = _action_hint(base)

        if _table_exists(con, "events"):
            base["events"] = _rows(con, "select ts,actor,kind,entity_type,entity_id "
                                        "from events order by id desc limit 12") or []
        return base
    finally:
        con.close()


def _action_hint(st: dict) -> str:
    """人话提示：现在这一阶段，owner 该做什么。只描述、不执行。"""
    if st["finished"]:
        return "工程已结项（18 阶段全 done），无待签项；治理记录只读可查。"
    if not st["current"]:
        return "阶段表没有 active 行，状态异常，需人工核对工程库。"
    if st["pending_sign"]:
        return "本阶段有 %d 张 approve 票待 owner 署名签收。" % st["pending_sign"]
    if st["gate_open"]:
        return "当前是评审闸门阶段，需先拿到非交付人的 approve 结论，再由 owner 签收。"
    return "当前非闸门阶段，按阶段规则推进即可，无需签收。"


def selfcheck() -> int:
    """离线自检：只验纯函数与降级路径，不依赖真实治理库存在。"""
    import os
    fails = []

    def ck(cond, name, extra=""):
        print(("  [PASS] " if cond else "  [FAIL] ") + name + (("：" + extra) if extra and not cond else ""))
        if not cond:
            fails.append(name)

    old = os.environ.get(paths.ENV_ROOT)
    import tempfile
    tmp = tempfile.mkdtemp(prefix="agentdesk-gov-")
    try:
        os.environ[paths.ENV_ROOT] = tmp
        paths.ensure()
        # 无配置 → available=False，字段齐全，不抛栈
        p = paths.config_file()
        p.write_text(json.dumps({}), encoding="utf-8")
        s = summary()
        ck(s["available"] is False and "未配置" in s["note"], "无配置 → 如实降级")
        ck({"stages", "reviews", "events", "my_action"} <= set(s), "降级时字段契约不缺口")

        # 造一个最小治理库（临时），验阶段/票/签收派生
        (paths.root() / "agentdesk.json").write_text(
            json.dumps({"governance": {"db": str(Path(tmp) / "g.db"), "label": "测试治理"}}),
            encoding="utf-8")
        con = sqlite3.connect(str(Path(tmp) / "g.db"))
        con.executescript(
            "create table stages(stage_id text,seq int,name text,gate int,rule text,status text);"
            "create table reviews(code text,kind text,stage_id text,verdict text,reviewer text,"
            "deliverer text,signer text,signed_at text,pack_ref text,updated_at text);"
            "create table events(ts text,actor text,kind text,entity_type text,entity_id text);"
            "insert into stages values('S00',0,'立项',0,'x','done'),"
            "('S01',1,'需求',1,'x','active');"
            "insert into reviews values('R1','requirement','S01','approve','expert','me',NULL,NULL,'p','t'),"
            "('R2','requirement','S00','approve','expert','me','owner','t2','p','t2');"
            "insert into events values('t','workbuddy','eng_advance','stage','S00');")
        con.commit()
        con.close()

        s = summary()
        ck(s["available"] and s["label"] == "测试治理", "最小库 → available")
        ck(s["current"] == "S01" and s["gate_open"] == 1, "当前阶段/闸门派生")
        ck(s["pending_sign"] == 1, "approve 未签收才算待签（已签的不算）")
        ck("署名签收" in s["my_action"], "人话提示指向签收")
        ck(len(s["reviews"]) == 2 and any(r["relevant"] for r in s["reviews"])
           and any(not r["relevant"] for r in s["reviews"]), "票按当前阶段分相关/历史")

        # 结项口径
        con = sqlite3.connect(str(Path(tmp) / "g.db"))
        con.execute("update stages set status='done'")
        con.commit()
        con.close()
        ck(summary()["finished"] is True, "全 done 且无 active → 结项")
    finally:
        if old is None:
            os.environ.pop(paths.ENV_ROOT, None)
        else:
            os.environ[paths.ENV_ROOT] = old
    print("治理投影自检：%d 项，失败 %d 项" % (9, len(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(selfcheck())
