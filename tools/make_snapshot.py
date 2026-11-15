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

    html, n_state = re.subn(
        r"function state\(\)\{.*?\n\}",
        "function state(){ return Promise.resolve(ST); }",
        html, count=1, flags=re.S)
    html, n_post = re.subn(
        r"function post\(a,p\)\{.*?\n\}",
        "function post(a,p){ return Promise.resolve({ok:false,why:'离线快照：写动作需启动管理台服务'}); }",
        html, count=1, flags=re.S)
    if n_state != 1 or n_post != 1:
        raise RuntimeError("页面结构变化，快照补丁失配：state=%d post=%d" % (n_state, n_post))

    banner = (
        '<div style="background:#fff8e1;border-bottom:1px solid #e6c86a;color:#6b5310;'
        'padding:8px 16px;font:13px/1.6 system-ui,sans-serif">'
        '离线快照 · 只读预览，数据为生成时的真值投影；写动作需启动管理台服务'
        '</div>')
    html = html.replace("<body>", "<body>" + banner, 1)
    return html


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
