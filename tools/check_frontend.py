# -*- coding: utf-8 -*-
"""前端可渲染性验收：证明页面「不只是 HTTP 200」，JS 真的跑起来并把数据画出来。

背景（2026-11-15 实测）：`GET /` 返回 200、`node --check` 通过，但无头浏览器 dump-dom
显示动态区域全空 —— 根因是 `id="badges"` 生成的 `window.badges` 覆盖了同名函数。
仅靠状态码与语法检查无法发现这类缺陷，故固化本工具。

    PYTHONPATH=src python tools/check_frontend.py              # 静态 + JS 语法（无需浏览器）
    PYTHONPATH=src python tools/check_frontend.py --browser    # 追加无头浏览器实渲染

`--browser` 只在显式要求时启动无头 Edge（无窗口、无用户数据、临时目录），
检查 window.onerror / unhandledrejection 与动态 DOM 标记。没有浏览器时明确报 SKIP，
不把「没测」写成「通过」。全程只访问本地 file://，不联网。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agentdesk import state, ui  # noqa: E402

EDGE = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]

PROBE = (
    '<script>window.onerror=function(m,s,l,c,e){'
    'document.documentElement.setAttribute("data-jserr",m+" @"+l+":"+c);};'
    'window.addEventListener("unhandledrejection",function(ev){'
    'document.documentElement.setAttribute("data-jsrej",String(ev.reason));});</script>'
)

RESULTS = []


def ck(ok, name, detail=""):
    RESULTS.append(bool(ok))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                           ("  — " + str(detail)) if detail else ""))


def static_checks(html: str) -> None:
    """纯标准库、无需任何外部工具；这四项必须永远能跑。"""
    fns = set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(", ui._JS))
    ids = set(re.findall(r'\bid="([\w-]+)"', ui._BODY))
    clash = fns & ids
    ck(not clash, "JS 函数名与元素 id 无撞名（撞名会让 window.<id> 覆盖函数）",
       "撞名：%s" % "/".join(sorted(clash)) if clash else "%d 函数 / %d id" % (len(fns), len(ids)))

    ck("__TOKEN__" not in html and "__STATE__" not in html,
       "模板占位符已全部替换")
    ck(html.count("<script>") == 1, "主脚本恰好一份", "%d 处" % html.count("<script>"))

    m = re.search(r"var ST = (\{.*?\});\n", html, re.S)
    try:
        st = json.loads(m.group(1)) if m else None
        ok = isinstance(st, dict) and "counts" in st and "agents" in st
    except (ValueError, AttributeError):
        ok, st = False, None
    ck(ok, "内嵌状态是可解析的合法 JSON",
       "counts=%s" % json.dumps(st.get("counts"), ensure_ascii=False) if isinstance(st, dict) else "解析失败")


def js_of(html: str) -> str:
    m = re.search(r"<script>(.*?)</script>", html, re.S)
    return m.group(1) if m else ""


def node_check(html: str, tmp: Path) -> None:
    node = shutil.which("node")
    if not node:
        print("  [SKIP] node 不可用，跳过 JS 语法检查（未测，不算通过）")
        return
    p = tmp / "ui.js"
    p.write_text(js_of(html), encoding="utf-8")
    r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True, timeout=60)
    ck(r.returncode == 0, "node --check：JS 语法有效",
       (r.stderr or r.stdout).strip()[:160] if r.returncode else "%d 字节" % p.stat().st_size)


def browser_check(html: str, tmp: Path, label: str = "") -> None:
    exe = next((Path(p) for p in EDGE if Path(p).is_file()), None)
    if not exe:
        print("  [SKIP] 未找到 Edge/Chrome，跳过实渲染（未测，不算通过）")
        return
    tag = (label + "/") if label else ""
    tmp.mkdir(parents=True, exist_ok=True)
    page = tmp / "page.html"
    page.write_text(html.replace("<script>", PROBE + "<script>", 1), encoding="utf-8")
    profile = tmp / "edge-profile"
    cmd = [str(exe), "--headless=new", "--disable-gpu", "--no-sandbox",
           "--no-first-run", "--no-default-browser-check",
           "--user-data-dir=" + str(profile),
           "--virtual-time-budget=4000", "--dump-dom", page.as_uri()]
    # Edge 无头偶发 0xC0000005 启动崩溃（连续两次 launch 时更常见）。
    # 空 DOM / 非零 rc 时换一个 profile 重试一次；仍失败才判 FAIL，不把偶发当页面缺陷。
    r, dom = None, ""
    for attempt in (1, 2):
        if attempt == 2:
            profile = tmp / ("edge-profile-retry")
            cmd = [str(exe), "--headless=new", "--disable-gpu", "--no-sandbox",
                   "--no-first-run", "--no-default-browser-check",
                   "--user-data-dir=" + str(profile),
                   "--virtual-time-budget=4000", "--dump-dom", page.as_uri()]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
            dom = r.stdout or ""
        except (OSError, subprocess.TimeoutExpired) as exc:
            ck(False, tag + "无头浏览器完成渲染", "启动失败：%s" % exc)
            return
        if r.returncode == 0 and dom:
            break
        print("  [RETRY] %s第 %d 次渲染异常（rc=%s, DOM %d 字节），重试"
              % (tag, attempt, r.returncode, len(dom)))

    err = re.search(r'data-jserr="([^"]*)"', dom)
    rej = re.search(r'data-jsrej="([^"]*)"', dom)
    ck(r.returncode == 0 and bool(dom), tag + "无头浏览器完成渲染",
       "rc=%d, DOM %d 字节" % (r.returncode, len(dom)))
    ck(not err and not rej, tag + "无 window.onerror / unhandledrejection",
       (err.group(1) if err else "") or (rej.group(1) if rej else "") or "无异常")

    badges = re.search(r'id="badges">(.*?)</div>', dom, re.S)
    ck(bool(badges and "<span" in badges.group(1)),
       tag + "徽章区由 JS 填充（不是空壳）",
       re.sub(r"<[^>]+>", "", badges.group(1)).strip()[:120] if badges else "未找到容器")
    ck("执行体 " in dom and "网页绑定 " in dom and "API 绑定 " in dom,
       tag + "概览/通道计数已渲染")
    ck("未绑定" in dom or "网页" in dom, tag + "名册数据已进入 DOM")


def main() -> int:
    ap = argparse.ArgumentParser(description="AgentDesk 前端可渲染性验收")
    ap.add_argument("--browser", action="store_true", help="追加无头浏览器实渲染")
    a = ap.parse_args()

    print("=" * 74)
    print("元工具-AgentDesk 前端可渲染性验收（纯本地，不联网）")
    print("=" * 74)
    html = ui.render(state.build(probe=False), token="tk-check")
    print("  页面骨架 %d 字节" % len(html.encode("utf-8")))

    # Windows 上无头浏览器/杀软会短暂占住 profile 子目录，TemporaryDirectory 退出时
    # 常以 WinError 5/32/145 失败——那是清理抖动，不是页面缺陷。显式 mkdtemp +
    # 退避清理；只容忍这三种占用错误，其他异常照常抛出，绝不吞。
    def _cleanup_temp(path: Path) -> None:
        for attempt in range(4):
            try:
                shutil.rmtree(path)
                return
            except OSError as exc:
                win = getattr(exc, "winerror", None)
                if win in (5, 32, 145) and attempt < 3:
                    import time
                    time.sleep(0.2 * (2 ** attempt))
                    continue
                if win in (5, 32, 145):
                    print("  [WARN] 临时目录清理被占用，放弃：%s（不影响验收结论）" % exc)
                    return
                raise

    td = tempfile.mkdtemp(prefix="agentdesk-frontend-")
    tmp = Path(td)
    try:
        static_checks(html)
        node_check(html, tmp)
        if a.browser:
            browser_check(html, tmp / "serve", "服务页")
            snap = ROOT / "deliverables" / "管理台-离线快照.html"
            if snap.is_file():
                snap_html = snap.read_text(encoding="utf-8")
                static_checks(snap_html)
                browser_check(snap_html, tmp / "snap", "快照")
            else:
                print("  [SKIP] 快照文件不存在，跳过（先跑 tools/make_snapshot.py）")
        else:
            print("  [SKIP] 未加 --browser，跳过实渲染（未测，不算通过）")
    finally:
        _cleanup_temp(tmp)

    bad = RESULTS.count(False)
    print("\n通过 %d 项，失败 %d 项" % (len(RESULTS) - bad, bad))
    if bad:
        print("前端不可渲染：先修失败项，不要交付页面。")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
