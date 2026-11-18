# -*- coding: utf-8 -*-
"""站点解析方式（选择器）—— 管理面可读可写、可只读探测。

口径与 pro5 `adapters/generic.py` 一致：9 类选择器 + 站点覆盖。
默认值在代码里（新增站点只登记，不复制 9 份）；用户覆盖落
`data/parsers/<site>.json`，只存差异，读时与默认值合并。

纪律：
    1. 保存前校验：未知键、空选择器、超长、`javascript:` 一律拒绝。
    2. 探测是只读的：只 querySelectorAll 计数与取样本，不点、不发、不滚动。
    3. 选择器是否真的匹配，只能由登录态页面回答；离线测试只验结构。
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from . import catalog, cdp, paths

#: 与 pro5 通用适配器同口径。改这里等于改所有站点的默认解析方式。
DEFAULTS = {
    "input": ['textarea', '[contenteditable="true"]', '[role="textbox"]'],
    "send": ['button[type="submit"]',
             '[aria-label*="发送"]', '[aria-label*="Send"]'],
    "reply": ["[data-testid='assistant-message']",
              "[class*='assistant-message']",
              ".markdown-body",
              "[class*='markdown']",
              "div[class*='message']:not([class*='user'])"],
    "busy": ['[aria-label*="停止"]', '[aria-label*="Stop"]',
             '[data-testid*="stop"]'],
    "new_chat": ['[aria-label*="新建"]', '[aria-label*="New chat"]',
                 'a[href="/"]', 'a[href$="/chat"]'],
    "session_item": ['a[href*="/chat/"]', 'a[href*="/c/"]',
                     'a[href*="/conversation/"]',
                     '[class*="session"] a', '[class*="history"] a'],
    "stop": ['[aria-label*="停止"]', '[aria-label*="Stop"]',
             '[data-testid*="stop"]', '[class*="stop"]'],
    "file_input": ['input[type=file]'],
    "toggle": ['[class*="toggle"]', '[role="switch"]'],
}

#: 站点级覆盖（来自 pro5 catalog 的 selectors，或实测结论）。
SITE_OVERRIDES = {
    "yuanbao": {
        "reply": ["[class*='agent-layout__content']",
                  "[class*='yb-layout__content']"],
    },
}

KEYS = tuple(DEFAULTS)
MAX_SELECTORS = 10
MAX_LEN = 300


def defaults_for(site_id: str) -> dict:
    base = {k: list(v) for k, v in DEFAULTS.items()}
    for k, v in (SITE_OVERRIDES.get(site_id) or {}).items():
        if k in base:
            base[k] = list(v)
    return base


def _path(site_id: str) -> Path:
    return paths.parsers_dir() / ("%s.json" % site_id)


def _clean_selector(s: str) -> str:
    s = str(s or "").strip()
    if not s:
        raise ValueError("选择器不能为空")
    if "\n" in s or "\r" in s:
        raise ValueError("选择器不能含换行（一行一个）")
    if len(s) > MAX_LEN:
        raise ValueError("选择器过长（<=%d 字符）" % MAX_LEN)
    low = s.lower()
    if low.startswith("javascript:") or "<script" in low:
        raise ValueError("拒绝脚本型选择器：%s" % s[:40])
    return s


def _clean_group(v) -> list:
    if isinstance(v, str):
        v = [x.strip() for x in v.replace("\r", "").split("\n")]
    if not isinstance(v, list):
        raise ValueError("选择器组必须是字符串数组（或按行分隔的文本）")
    out = []
    for x in v:
        s = _clean_selector(x)
        if s not in out:
            out.append(s)
        if len(out) > MAX_SELECTORS:
            raise ValueError("每组最多 %d 个选择器" % MAX_SELECTORS)
    if not out:
        raise ValueError("选择器组不能为空")
    return out


def validate(site_id: str, data: dict) -> dict:
    if not catalog.get(site_id):
        raise ValueError("未知站点：%s" % site_id)
    if not isinstance(data, dict):
        raise ValueError("解析配置必须是对象")
    raw = data.get("selectors") if isinstance(data.get("selectors"), dict) else data
    unknown = set(raw) - set(KEYS) - {"note", "selectors"}
    if unknown:
        raise ValueError("未知解析项：%s" % "、".join(sorted(unknown)))
    out = {}
    for k in KEYS:
        if k in raw:
            out[k] = _clean_group(raw[k])
    if not out:
        raise ValueError("没有要保存的解析项")
    return {"selectors": out,
            "note": str(data.get("note") or "").strip()[:300]}


def load(site_id: str) -> dict:
    if not catalog.get(site_id):
        raise ValueError("未知站点：%s" % site_id)
    base = defaults_for(site_id)
    row = {"site": site_id, "selectors": base, "source": "default",
           "exists": False, "updated_at": "", "note": "",
           "verified": bool(catalog.get(site_id).get("verified"))}
    p = _path(site_id)
    if not p.is_file():
        return row
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        row["note"] = "解析配置损坏，已回落默认值"
        return row
    try:
        clean = validate(site_id, raw)
    except ValueError as exc:
        row["note"] = "解析配置不合法（%s），已回落默认值" % exc
        return row
    for k, v in clean["selectors"].items():
        base[k] = v
    row.update({"selectors": base, "source": "custom", "exists": True,
                "updated_at": str(raw.get("updated_at") or ""),
                "note": clean["note"]})
    return row


def save(site_id: str, data: dict) -> dict:
    clean = validate(site_id, data)
    out = {"schema": "agentdesk-site-parser/1", "site": site_id,
           "selectors": clean["selectors"], "note": clean["note"],
           "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    paths.parsers_dir().mkdir(parents=True, exist_ok=True)
    p = _path(site_id)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return load(site_id)


def summary(full: bool = False) -> list:
    """全部站点的解析配置概况；full=True 时带上选择器（页面渲染用）。"""
    out = []
    for s in catalog.all_sites():
        p = _path(s["id"])
        item = {"site": s["id"], "name": s["name"], "url": s.get("url") or "",
                "verified": bool(s.get("verified")),
                "custom": p.is_file(), "updated_at": "", "keys": len(KEYS)}
        if full:
            conf = load(s["id"])
            item["selectors"] = conf["selectors"]
            item["source"] = conf["source"]
        if p.is_file():
            try:
                item["updated_at"] = str(json.loads(p.read_text(encoding="utf-8"))
                                         .get("updated_at") or "")
            except (OSError, ValueError):
                item["custom"] = False
        out.append(item)
    return out


_PROBE_JS = r"""(() => {
  const cfg = %s, out = {};
  for (const k in cfg) {
    const rows = [];
    for (const s of cfg[k]) {
      try {
        const els = [...document.querySelectorAll(s)];
        rows.push({sel: s, n: els.length,
                   sample: els.length ? (els[els.length - 1].innerText || '')
                     .trim().slice(0, 80) : ''});
      } catch (e) {
        rows.push({sel: s, n: -1, sample: '非法选择器'});
      }
    }
    out[k] = rows;
  }
  return JSON.stringify({href: location.href, groups: out});
})()"""


def fingerprint(site_id: str) -> str:
    """解析配置指纹：选择器一变就换值，用来判「旧证据还作不作数」。

    不加这一层的话，「改完选择器、旧 verified 继续挂着」就是最隐蔽的假绿：
    页面照旧显示已验证，实际早就不匹配了。
    """
    import hashlib

    try:
        sel = load(site_id)["selectors"]
    except (ValueError, KeyError):
        return ""
    raw = json.dumps(sel, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def probe(site_id: str, port: int = 0) -> dict:
    """只读探测：当前打开的站点页面上，每组选择器能命中多少。"""
    meta = catalog.get(site_id)
    if not meta:
        raise ValueError("未知站点：%s" % site_id)
    cfg = load(site_id)["selectors"]
    host = urlparse(meta.get("url") or "").netloc.replace("www.", "")
    if not host:
        return {"ok": False, "site": site_id, "why": "该站点没有 URL（自定义站点）"}
    port = port or paths.cdp_port()
    try:
        sess = cdp.Session(port, match=host, timeout=8)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "site": site_id, "why": "页面未打开或连不上：%s" % str(exc)[:120],
                "href": "", "groups": {}}
    try:
        raw = sess.eval(_PROBE_JS % json.dumps(cfg, ensure_ascii=False), 10)
    finally:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {"ok": False, "site": site_id, "why": "探测结果解析失败", "groups": {}}
    groups = data.get("groups") or {}
    matched = {k: [r for r in v if r.get("n", 0) > 0] for k, v in groups.items()}
    return {"ok": True, "site": site_id, "href": data.get("href", ""),
            "mode": "read-only", "groups": groups,
            "matched_keys": [k for k, v in matched.items() if v],
            "empty_keys": [k for k, v in matched.items() if not v],
            "note": "只读：仅计数与取样，不点击、不发送、不滚动"}
