# -*- coding: utf-8 -*-
"""提取正确性静态核对：网页通道选择器/滚动采样逻辑是否与 V1.0 元工具逐字一致。

只做 AST 读取与字符串比对，**不 import V1.0、不连浏览器、不联网**。
本工具是开发期验证，不进交付运行时；V1.0 不在本机时明确报 SKIP，不把「没测」写成「通过」。

    PYTHONPATH=src python tools/verify_selectors.py
    PYTHONPATH=src python tools/verify_selectors.py --v1 L:/githubworkspace/云匠矩阵-V1.0/协同开发-CD/tools/adminconsole.py

判据：两侧 `_JS_*` 常量名集合相等；去行注释后每个常量逐字一致。
注释措辞允许不同，代码逻辑不允许。
"""
from __future__ import annotations

import argparse
import ast
import difflib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_V1 = Path("L:/githubworkspace/云匠矩阵-V1.0/协同开发-CD/tools/adminconsole.py")
AD = ROOT / "src" / "agentdesk" / "web_channel.py"

#: 允许「本工程比 V1 多」的常量：只接受**新增能力**，且必须写明理由。
#: 继承来的常量仍然逐字比对——多出来的不能成为改动 V1 逻辑的借口。
EXTRA_OK = {
    "_JS_CHATS": "AD 新增：读会话列表（web_chats），V1 元工具无此能力",
}


def js_consts(path: Path) -> dict:
    out = {}
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name) and t.id.startswith("_JS_"):
                    try:
                        out[t.id] = ast.literal_eval(n.value)
                    except (ValueError, TypeError):
                        pass
    return out


def strip_comments(s: str) -> list:
    """只删行首/空白后的 // 注释，避开字符串里的 URL；空行也去掉。"""
    lines = []
    for ln in s.splitlines():
        ln = re.sub(r"(^|\s)//.*$", "", ln)
        if ln.strip():
            lines.append(ln.rstrip())
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description="网页通道选择器与 V1.0 的静态一致性核对")
    ap.add_argument("--v1", default=str(DEFAULT_V1), help="V1.0 adminconsole.py 路径")
    a = ap.parse_args()

    print("=" * 74)
    print("网页通道选择器静态一致性核对（AST 只读，不 import V1、不联网）")
    print("=" * 74)
    v1p = Path(a.v1)
    if not v1p.is_file():
        print("  [SKIP] V1.0 源文件不存在：%s" % v1p)
        print("         未比对，不算通过。用 --v1 指向 adminconsole.py 可复跑。")
        return 0
    print("  V1.0 : %s" % v1p)
    print("  本工程: %s" % AD)

    v1, ad = js_consts(v1p), js_consts(AD)
    print("\n  V1 常量 %d 个，本工程 %d 个" % (len(v1), len(ad)))
    missing, extra = sorted(set(v1) - set(ad)), sorted(set(ad) - set(v1))
    problems = []
    undeclared = [k for k in extra if k not in EXTRA_OK]
    if extra and not undeclared:
        for k in extra:
            print("  [PASS] %-16s 新增（已声明）：%s" % (k, EXTRA_OK[k]))
    if missing or undeclared:
        problems.append("常量名集合不一致：缺 %s / 未声明的新增 %s" % (missing, undeclared))

    for k in sorted(set(v1) & set(ad)):
        same_raw = v1[k] == ad[k]
        a_lines, b_lines = strip_comments(v1[k]), strip_comments(ad[k])
        same_code = a_lines == b_lines
        flag = "逐字一致" if same_raw else ("逻辑一致（仅注释不同）" if same_code else "★ 实质差异")
        print("  [%s] %-16s %s  (%d / %d 行有效代码)"
              % ("PASS" if same_code else "FAIL", k, flag, len(a_lines), len(b_lines)))
        if not same_code:
            problems.append(k)
            for line in list(difflib.unified_diff(a_lines, b_lines, lineterm="", n=1))[:14]:
                print("        " + line[:150])

    print()
    if problems:
        print("未通过：%s" % "; ".join(problems))
        print("选择器/采样逻辑被改动，真浏览器验收前必须逐项确认。")
        return 1
    print("通过：%d 个常量的有效代码与 V1.0 逐字一致（注释措辞差异不影响行为）" % len(v1))
    print("注意：这只证明「代码没抄错」，不证明站点当前 DOM 仍匹配；后者只能由真人在登录态浏览器验。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
