# -*- coding: utf-8 -*-
"""CLI 入口：`python -m agentdesk <动作>`。

    --selftest          离线自检（不需要浏览器、不需要网络、不读真实密钥）
    --list              名册 + 绑定的一行式视图
    --state             完整状态 JSON（与页面同源）
    --bind ID --chat-id X   手工挂接已有网页会话（不碰浏览器）
    --unbind ID        解除绑定，不删名册
    --zero-dep          零依赖扫描（AC-02）
    --serve             启动管理台
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import tempfile
from pathlib import Path

from . import api_channel, lifecycle, paths, registry, state, ui, web_channel
from . import cdp


def _utf8_out() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - 非 tty 或旧版本
        pass


# ── 零依赖扫描 ───────────────────────────────────────────

FORBIDDEN = {"adminconsole", "webconsole", "webgroup", "apiagent", "pro5_agent",
             "rhgc", "rhgc_core", "_pro5loc"}


def scan_zero_dep(root: Path = None) -> list:
    """扫 src/ 下所有 import：命中 V1.0 模块名即失败。返回违规列表（空=通过）。"""
    base = (root or paths.root()) / "src"
    bad = []
    for f in base.rglob("*.py"):
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"))
        except (OSError, SyntaxError) as exc:
            bad.append({"file": str(f), "why": "解析失败：%s" % exc})
            continue
        for n in ast.walk(tree):
            names = []
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
                names = [n.module]
            for name in names:
                top = name.split(".")[0]
                if top in FORBIDDEN:
                    bad.append({"file": str(f.relative_to(base.parent)), "module": top})
    return bad


# ── 自检 ─────────────────────────────────────────────────

def selftest() -> int:
    """全离线自检。用临时根，绝不写用户真实 data/。"""
    print("=" * 74)
    print("元工具-AgentDesk 自检（离线：不连浏览器、不联网、不读真实密钥）")
    print("=" * 74)
    results = []

    def ck(ok, name, detail=""):
        results.append(bool(ok))
        print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                               ("  — " + str(detail)) if detail else ""))

    tmp = tempfile.mkdtemp(prefix="agentdesk-selftest-")
    old_root = os.environ.get(paths.ENV_ROOT)
    os.environ[paths.ENV_ROOT] = tmp
    try:
        # 1. 路径与目录
        info = paths.ensure()
        ck(Path(info["agents"]).is_dir() and Path(info["artifacts"]).is_dir(),
           "运行态目录可建（agents / artifacts / trace / sessions）")

        # 2. 名册往返
        registry.save_agent({"id": "qa-1", "name": "测试一号", "role_key": "qa",
                             "model": "deepseek-chat", "capabilities": ["review", "evidence"],
                             "note": "只认可跑证据"})
        got = registry.load_agents()
        ck(len(got) == 1 and got[0]["id"] == "qa-1" and got[0]["capabilities"] == ["review", "evidence"],
           "名册 front-matter 往返一致", "%d 条" % len(got))

        # 3. 绑定往返 + 解除
        registry.bind("qa-1", chat_id="abcdef123456", mode="web-real", role_key="qa",
                      title="测试一号")
        row = registry.get_channel("qa-1")
        ck(row.get("chat_id") == "abcdef123456" and row.get("mode") == "web-real",
           "通道绑定可写可读")
        registry.unbind("qa-1")
        ck(not registry.get_channel("qa-1") and len(registry.load_agents()) == 1,
           "解除绑定不删名册")

        # 4. 回执清洗三类噪声
        dirty = ("正文第一行\nmarkdown\n复制\npython复制下载\n```\ncode\n```\n"
                 "本回答由 AI 生成，内容仅供参考，请仔细甄别")
        clean = web_channel.clean_reply(dirty)
        ck("复制" not in clean and "AI 生成" not in clean and "正文第一行" in clean
           and "```" in clean, "回执清洗：工具栏/连写/AI 免责声明", clean.replace("\n", "\\n")[:60])

        # 5. 未写完判定
        ck(web_channel.looks_open("还没写完（") and web_channel.looks_open("```py\nx=1")
           and not web_channel.looks_open("已完成。")
           and not web_channel.looks_open("```py\nx=1\n```"), "未写完判定：开口标点与未闭合代码块")

        # 6. chat_id 解析
        ck(web_channel.chat_id_of("https://chat.deepseek.com/a/chat/s/abc-123_XY") == "abc-123_XY"
           and web_channel.chat_id_of("https://chat.deepseek.com/") == "",
           "chat_id 解析（含非法输入返回空）")

        # 7. CDP 帧编解码
        payload = "你好 CDP".encode("utf-8")
        fin, op, data, used = cdp.decode_frame(cdp.encode_frame(payload))
        big = ("x" * 500).encode("utf-8")
        fin2, op2, data2, used2 = cdp.decode_frame(cdp.encode_frame(big))
        ck(fin and op == 0x1 and data == payload and used == len(cdp.encode_frame(payload))
           and fin2 and data2 == big, "CDP 文本帧编解码（含 >125 字节大帧）")

        # 8. 状态投影结构
        st = state.build(probe=False)
        need = {"product", "agents", "channels", "roles", "sessions", "artifacts",
                "trace", "many", "api", "browser", "counts"}
        ck(need <= set(st), "状态投影字段齐全", "缺：%s" % (need - set(st)) if need - set(st) else "")

        # 9. 页面渲染：带令牌时脚本内嵌，空令牌时只读
        html = ui.render(st, token="tk-123")
        ck("元工具-AgentDesk" in html and "tk-123" in html and "__TOKEN__" not in html
           and "adminconsole" not in html, "页面渲染与令牌注入（无 V1.0 字样）")
        ck("__STATE__" not in ui.render(st, token=""), "状态占位符已全部替换")

        # 10. 三道闸：LAN 无令牌必须拒绝启动
        from . import server as srv
        try:
            probe_srv = srv.make_server("127.0.0.1", 0, token="", allow_write=True, lan=True)
            probe_srv.server_close()   # 万一闸失效，也别把 socket 留在自检进程里
            ck(False, "LAN 模式缺令牌应拒绝启动")
        except ValueError:
            ck(True, "LAN 模式缺令牌拒绝启动（不静默放开）")

        # 11. Host 校验
        ck(srv.host_ok("127.0.0.1") and srv.host_ok("localhost") and srv.host_ok("::1")
           and not srv.host_ok("evil.example.com") and not srv.host_ok(""),
           "Host 校验：只认 IP 字面量与 localhost")

        # 12. 未知动作与只读保护
        try:
            srv.apply_action("no_such_action", {})
            ck(False, "未知动作应报错")
        except KeyError:
            ck(True, "未知动作明确报错（不静默）")

        # 13. API 通道状态字段齐全且不带明文；投影里连掩码与长度也去掉
        a = api_channel.status()
        ck({"ok", "configured", "key_mask", "key_len", "model", "base_url"} <= set(a)
           and "key" not in a, "API 状态字段齐全且不含明文 key",
           "字段：%s" % "/".join(sorted(a)))
        ck(not ({"key", "key_mask", "key_len"} & set(st["api"])),
           "投影里不带 key / 掩码 / 长度")

        # 14. agent loop 围栏：作业根越界必须拒绝
        try:
            api_channel.run_loop("qa-1", "whatever", root="C:/Windows")
            ck(False, "越界作业根应拒绝")
        except ValueError as exc:
            ck("围栏" in str(exc) or "之内" in str(exc), "agent loop 拒绝越界作业根", str(exc)[:60])

        # 15. 零依赖扫描
        bad = scan_zero_dep()
        ck(not bad, "零依赖扫描：src/ 不 import V1.0 任何模块", str(bad[:3]) if bad else "0 违规")

        # 16. 共用站点真值（管理端，唯一写方）
        from . import sites as sites_mod
        try:
            rc_sites = sites_mod.selfcheck()
            ck(rc_sites == 0, "共用站点真值（管理端）：判定 / 读写 / 拒绝非法", "明细见上")
        except Exception as exc:                      # noqa: BLE001
            ck(False, "共用站点真值（管理端）", "%s: %s" % (type(exc).__name__, exc))

        # 17. 执行体设定：往返 + 非法拒绝（负对照）
        from . import settings as settings_mod
        settings_mod.save("qa-1", {"special": ["先给结论"],
                                   "params": {"temperature": 0.2},
                                   "limits": {"concurrency": 2}})
        s = settings_mod.load("qa-1")
        ck(s["exists"] and s["special"] == ["先给结论"]
           and s["limits"]["concurrency"] == 2, "执行体设定往返（特殊设定/限额）")
        try:
            settings_mod.save("qa-1", {"params": {"temperature": 9}})
            ck(False, "非法设定应拒绝")
        except ValueError:
            ck(True, "非法设定拒绝（负对照）")

        # 18. 角色目录对齐 V1（分身码 / 三脑 / 层级）
        roles = {r["key"]: r for r in registry.role_catalog()}
        ck(roles.get("board", {}).get("title") == "CC-USER"
           and roles.get("dev", {}).get("brain") == "做"
           and roles.get("gm", {}).get("level") == 1,
           "角色目录对齐 V1（title/brain/level）")

        # 19. 站点解析方式：9 类默认值 + 脚本型选择器拒绝
        from . import parsers as parsers_mod
        p = parsers_mod.load("kimi")
        ck(len(p["selectors"]) == 9 and p["selectors"]["input"][0] == "textarea",
           "站点解析默认值齐全（9 类选择器）")
        try:
            parsers_mod.save("kimi", {"selectors": {"reply": ["javascript:alert(1)"]}})
            ck(False, "脚本型选择器应拒绝")
        except ValueError:
            ck(True, "脚本型选择器拒绝（负对照）")
    finally:
        if old_root is None:
            os.environ.pop(paths.ENV_ROOT, None)
        else:
            os.environ[paths.ENV_ROOT] = old_root

    bad = results.count(False)
    print("\n通过 %d 项，失败 %d 项" % (len(results) - bad, bad))
    if bad:
        print("自检未通过：先修失败项，不要继续接真浏览器。")
    return 0 if bad == 0 else 1


# ── 视图 ─────────────────────────────────────────────────

def show_list() -> int:
    rows = state.build(probe=False)["channels"]
    if not rows:
        print("名册为空：先 `--serve` 打开管理台新增执行体，或直接写 data/agents/<id>.md")
        return 0
    print("%-14s %-12s %-8s %-9s %s" % ("id", "名称", "角色", "通道", "chat_id"))
    for r in rows:
        print("%-14s %-12s %-8s %-9s %s" % (
            r["id"][:14], (r["name"] or "")[:12], (r["role_key"] or "—")[:8],
            ("目录" if r["mode"] == "dir-real" else
             ("网页" if r["mode"] == "web-real" else ("API" if r["mode"] == "api-real" else "未绑定"))),
            r["chat_id"] or "—"))
    return 0


def cmd_bind(agent_id: str, chat_id: str, url: str, title: str) -> int:
    """手工挂接已有网页会话。不碰浏览器，只写 data/channels.json。"""
    if not chat_id:
        print("拒绝绑定：--bind 必须同时给 --chat-id（/a/chat/s/ 后面那段）")
        return 2
    try:
        out = web_channel.bind_manual(agent_id, chat_id, url=url, title=title)
    except (ValueError, KeyError) as exc:
        print("绑定失败：%s" % exc)
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_unbind(agent_id: str) -> int:
    try:
        out = web_channel.unbind(agent_id)
    except (ValueError, KeyError) as exc:
        print("解除失败：%s" % exc)
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def main(argv: list = None) -> int:
    _utf8_out()
    ap = argparse.ArgumentParser(prog="agentdesk", description="元工具-AgentDesk：web 版 agent 管理")
    ap.add_argument("--selftest", action="store_true", help="离线自检")
    ap.add_argument("--zero-dep", action="store_true", help="零依赖扫描")
    ap.add_argument("--list", action="store_true", help="名册与绑定一览")
    ap.add_argument("--state", action="store_true", help="打印完整状态 JSON")
    ap.add_argument("--bind", metavar="ID", help="手工绑定：--bind <id> --chat-id <chat_id>")
    ap.add_argument("--unbind", metavar="ID", help="解除绑定（不删名册）")
    ap.add_argument("--preflight", nargs="?", const="", metavar="IDS",
                    help="只读预检（不发消息）：可给逗号分隔的 id，留空=全部已绑定")
    ap.add_argument("--evidence", nargs="?", const="", metavar="IDS",
                    help="证据态：给 id 看该执行体证据链，留空=全部汇总")
    ap.add_argument("--patterns", action="store_true", help="列出失败模式库（PAT-xx）")
    ap.add_argument("--enroll", action="store_true",
                    help="把现有智能体纳入管理面（幂等；配合 --dry 先看清单）")
    ap.add_argument("--dry", action="store_true", help="配合 --enroll：只列待建项，不写盘")
    ap.add_argument("--chat-id", default="", help="配合 --bind：网页会话 id 或完整 URL")
    ap.add_argument("--url", default="", help="配合 --bind：会话 URL，留空则由 chat_id 推出")
    ap.add_argument("--title", default="", help="配合 --bind：会话标题")
    ap.add_argument("--lifecycle", action="store_true",
                    help="受管单元（六个马维斯 + 三个 WorkBuddy + DeepSeek API）状态一览")
    ap.add_argument("--start", metavar="ID", help="启动受管单元：--start mavis-1 / deepseek-api")
    ap.add_argument("--stop", metavar="ID", help="停止受管单元（槽位置暂停；API 成员置 paused）")
    ap.add_argument("--restart", metavar="ID", help="重启受管单元：stop → start")
    ap.add_argument("--verify", nargs="?", const="all", metavar="ID",
                    help="验证受管单元：给单元 id，留空/给 all = 全部（含 DeepSeek API 真调用）")
    ap.add_argument("--host-control", metavar="VENDOR:ACTION[:force]",
                    help="本机宿主客户端进程控制：mavis:start / mavis:stop:force / workbuddy:start")
    ap.add_argument("--prompt", nargs="?", const="all", metavar="ID",
                    help="打印启动提示词（管理路径 + 智能体名称 + 能力规则；给单元 id，留空/all = 全部）")
    ap.add_argument("--set-rules", nargs=2, metavar=("ID", "TEXT"),
                    help="设置单元能力规则（TEXT 为 :default 时恢复默认模板）")
    ap.add_argument("--mcp", action="store_true",
                    help="以 MCP stdio 服务运行（给马维斯等 MCP 客户端接入；stdin/stdout JSON-RPC）")
    ap.add_argument("--serve", action="store_true", help="启动管理台")
    ap.add_argument("--host", default="0.0.0.0",
                    help="监听地址（默认 0.0.0.0 = 局域网可访问；只给本机用请传 127.0.0.1）")
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--token", default="", help="写动作令牌；留空则自动生成（仅回环）")
    ap.add_argument("--lan", action="store_true", help="允许局域网访问（必须同时给 --token）")
    ap.add_argument("--read-only", action="store_true", help="只读模式：禁用所有写动作")
    ap.add_argument("--sites", default="", metavar="动作",
                    help="共用站点真值（管理端，唯一写方）："
                         "list / enable=<id> / disable=<id> / probe[=id,id]")
    ap.add_argument("--worker", nargs="?", const=".", metavar="PROJECT_ROOT",
                    help="工人模式：消费该工程的 collab/dispatch/ 工作单，干完写证据")
    ap.add_argument("--worker-agent", default="", help="以哪个执行体身份领活（默认 ds-qa-1）")
    ap.add_argument("--worker-max", type=int, default=1, help="本次最多干几张（默认 1）")
    ap.add_argument("--worker-dry", action="store_true", help="只列待办工单，不跑模型")
    ap.add_argument("--worker-force", action="store_true", help="重干已有证据的工单")
    ap.add_argument("--worker-any", action="store_true",
                    help="领所有工单（默认只领 assignee 为空或自己的，避免抢活）")
    ap.add_argument("--worker-steps", type=int, default=10, help="单张最多几步（默认 10）")
    ap.add_argument("--worker-loop", action="store_true",
                    help="常驻轮询：有活就干，没活等 --worker-interval 秒")
    ap.add_argument("--worker-interval", type=float, default=30.0, help="空闲轮询间隔秒（默认 30）")
    ap.add_argument("--worker-idle-exit", type=int, default=0,
                    help="连续 N 轮无活则退出（0 = 永不退出）")
    ap.add_argument("--worker-max-total", type=int, default=0,
                    help="累计干满 N 张则退出（0 = 不限）")
    ap.add_argument("--worker-selftest", action="store_true", help="工人模式离线自检")
    a = ap.parse_args(argv)

    if a.mcp:
        from . import mcp_server
        return mcp_server.serve()
    if a.worker_selftest:
        from . import worker
        return worker.selfcheck()
    if a.worker is not None:
        from . import worker
        agent_id = (a.worker_agent or "ds-qa-1").strip()
        try:
            if a.worker_loop:
                import signal
                import threading
                stop = threading.Event()

                def _on_term(signum, frame):     # noqa: ARG001 - 回调签名固定
                    stop.set()

                for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
                    if sig is not None:
                        try:
                            signal.signal(sig, _on_term)
                        except (ValueError, OSError):
                            pass          # 非主线程 / 平台不支持时忽略
                out = worker.loop(a.worker, agent_id, interval=a.worker_interval,
                                  idle_exit=a.worker_idle_exit,
                                  max_total=a.worker_max_total,
                                  max_steps=a.worker_steps,
                                  dry=a.worker_dry, stop_event=stop)
            else:
                out = worker.work(a.worker, agent_id, max_tasks=a.worker_max,
                                  dry=a.worker_dry, force=a.worker_force,
                                  max_steps=a.worker_steps,
                                  any_assignee=a.worker_any)
        except KeyboardInterrupt:
            print(json.dumps({"ok": True, "why_stop": "用户中断"}, ensure_ascii=False))
            return 0
        except Exception as exc:  # noqa: BLE001 - 工人启动失败要给可读原因
            print(json.dumps({"ok": False,
                              "why": "%s: %s" % (type(exc).__name__, str(exc)[:400])},
                             ensure_ascii=False, indent=2))
            return 1
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 1
    if a.selftest:
        return selftest()
    if a.zero_dep:
        bad = scan_zero_dep()
        print(json.dumps(bad, ensure_ascii=False, indent=2))
        print("零依赖扫描：%s" % ("通过（0 违规）" if not bad else "未通过（%d 违规）" % len(bad)))
        return 0 if not bad else 1
    if a.sites:
        from . import sites as sites_mod
        act, _, arg = a.sites.partition("=")
        return sites_mod.main(act, arg)      # CDP 端口由 paths.cdp_port() 决定
    if a.list:
        return show_list()
    if a.state:
        print(state.dump(probe=False))
        return 0
    if a.bind:
        return cmd_bind(a.bind, a.chat_id, a.url, a.title)
    if a.unbind:
        return cmd_unbind(a.unbind)
    if a.evidence is not None:
        from . import evidence
        ids = [x.strip() for x in str(a.evidence or "").split(",") if x.strip()]
        if not ids:
            out = {"ok": True, "items": evidence.all_summaries()}
        else:
            out = {"ok": True, "items": {
                i: {"summary": evidence.summary(i),
                    "records": evidence.list_for(i, limit=20)} for i in ids}}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if a.patterns:
        from . import patterns
        print(json.dumps({"ok": True, "items": patterns.all_patterns()},
                         ensure_ascii=False, indent=2))
        return 0
    if a.preflight is not None:
        try:
            out = web_channel.preflight(a.preflight)
        except Exception as exc:  # noqa: BLE001 - 预检失败要给可读原因，不抛栈
            print(json.dumps({"ok": False, "why": "%s: %s" % (type(exc).__name__, exc)},
                             ensure_ascii=False, indent=2))
            return 1
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 1
    if a.enroll:
        sys.path.insert(0, str(paths.root() / "tools"))
        try:
            import enroll_agents
        except Exception as exc:  # noqa: BLE001
            print("无法加载纳管脚本 tools/enroll_agents.py：%s" % exc)
            return 2
        return enroll_agents.main(["--dry"] if a.dry else [])
    if a.lifecycle:
        out = lifecycle.summary(probe=True)
        print("%-12s %-9s %-22s %-8s %s" % ("单元", "状态", "宿主", "批次", "最近验证"))
        for u in out["units"]:
            print(lifecycle.render_line(u))
        print(json.dumps(out["counts"], ensure_ascii=False))
        return 0
    if a.start:
        print(json.dumps(lifecycle.start(a.start), ensure_ascii=False, indent=2))
        return 0
    if a.stop:
        print(json.dumps(lifecycle.stop(a.stop), ensure_ascii=False, indent=2))
        return 0
    if a.restart:
        print(json.dumps(lifecycle.restart(a.restart), ensure_ascii=False, indent=2))
        return 0
    if a.verify is not None:
        out = lifecycle.verify(a.verify or "all")
        for it in out["items"]:
            print("[%s] %-12s %s" % ("通过" if it["ok"] else "失败", it["id"], it["summary"]))
        print("验证 %d/%d 通过" % (out["passed"], out["total"]))
        return 0 if out["ok"] else 1
    if a.host_control:
        parts = [x.strip() for x in str(a.host_control).split(":")]
        try:
            out = lifecycle.host_control(parts[0], parts[1] if len(parts) > 1 else "",
                                         force="force" in parts[2:])
        except (ValueError, IndexError) as exc:
            print(json.dumps({"ok": False, "why": str(exc)}, ensure_ascii=False, indent=2))
            return 2
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 1
    if a.prompt is not None:
        want = str(a.prompt or "all").strip()
        ids = ([u["id"] for u in lifecycle.UNITS] if want == "all"
               else [lifecycle.find_unit(want)["id"]])
        for i, uid in enumerate(ids):
            if i:
                print()
            print(lifecycle.launch_prompt(uid)["prompt"])
        return 0
    if a.set_rules:
        uid, text = a.set_rules
        try:
            out = lifecycle.set_rules(
                uid, text, reset=str(text).strip().lower() in (":default", ":reset"))
        except ValueError as exc:
            print(json.dumps({"ok": False, "why": str(exc)}, ensure_ascii=False, indent=2))
            return 2
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if a.serve:
        from . import server
        # --lan 只认显式 --token：自动生成的令牌没人知道，等于网段内谁都能写。
        if a.lan and not a.token:
            print("拒绝启动：--lan 必须显式给 --token（拒绝自动生成后静默放开）")
            return 2
        token = a.token or ("" if a.read_only else server.new_token())
        try:
            server.serve(a.host, a.port, token=token,
                         allow_write=not a.read_only, lan=a.lan)
        except ValueError as exc:
            print("拒绝启动：%s" % exc)
            return 2
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
