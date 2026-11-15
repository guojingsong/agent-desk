# -*- coding: utf-8 -*-
"""生成可脱离服务进程打开的管理台离线快照（只读）。

用法（在工程根执行）：
    PYTHONPATH=src python tools/make_snapshot.py

产物：deliverables/管理台-离线快照.html
说明：把页面里的 /api/state 取数改为读内嵌 JSON，把写动作改为明确拒绝，
      使交付审阅无需启动 HTTP 服务；不替代真实管理台。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agentdesk import state, ui  # noqa: E402


def build_html() -> str:
    st = state.build(probe=False)  # 不探测 CDP，纯读 data/ 真值
    html = ui.render(st, token="")

    # `state()` 是单行函数：正则必须锁死在单行内。早期写成 `.*?\\n\\}`（re.S），
    # 会一路吞到下一个函数的结尾 `}`，把 renderBadges 定义整段删掉，快照变成死页面。
    html, n_state = re.subn(
        r"function state\(\)\{[^\n]*\}",
        "function state(){ return Promise.resolve(ST); }",
        html, count=1)
    html, n_post = re.subn(
        r"function post\(a,p\)\{.*?\n\}",
        "function post(a,p){ return Promise.resolve({ok:false,why:'离线快照：写动作需启动管理台服务'}); }",
        html, count=1, flags=re.S)
    if n_state != 1 or n_post != 1:
        raise RuntimeError("页面结构变化，快照补丁失配：state=%d post=%d" % (n_state, n_post))

    # 补丁不得吞并/新增任何函数定义：函数名集合必须与源 JS 完全一致。
    # 这一条是上一段正则缺陷的回归闸门，比「HTTP 200 / 语法通过」更早发现问题。
    def fn_names(js: str) -> set:
        return set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(", js))

    src_names = fn_names(ui._JS)
    m = re.search(r"<script>(.*?)</script>", html, re.S)
    out_names = fn_names(m.group(1)) if m else set()
    if src_names != out_names:
        raise RuntimeError("快照补丁改变了函数定义集合：缺 %s / 多 %s"
                           % (sorted(src_names - out_names), sorted(out_names - src_names)))
    if "fetch('/api/state" in html or "fetch('/api/action" in html:
        raise RuntimeError("快照仍含 HTTP 取数，离线补丁未生效")

    # 页面本身在 token 为空时会渲染只读横幅；复用它而不是再叠一条，
    # 只把文案换成快照说明。横幅消失即视为页面契约变化，显式报错。
    old = "只读模式 · 本页未获写令牌，或服务端以 --read-only 启动；写动作会被拒绝（403）"
    new = "离线快照 · 只读预览，数据为生成时的真值投影；写动作需启动管理台服务"
    if 'id="ro-banner"' not in html or old not in html:
        raise RuntimeError("页面只读横幅结构变化，快照文案补丁失配")
    return html.replace(old, new, 1)


def main() -> int:
    out = ROOT / "deliverables" / "管理台-离线快照.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_html(), encoding="utf-8")
    st = state.build(probe=False)
    print("已生成：%s（%d 字节）" % (out, out.stat().st_size))
    print("投影计数：" + json.dumps(st["counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
