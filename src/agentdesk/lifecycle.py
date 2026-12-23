# -*- coding: utf-8 -*-
"""生命周期管理 —— 把九个执行体槽位 + DeepSeek API 正式管起来。

## 管什么

受管单元（`UNITS`，与 `_runtime/dispatch/RESOURCES.md` 对齐）：

    mavis-1..6      马维斯槽位（本机 1~3 / 移动云电脑 4~6）
    workbuddy-1..3  WorkBuddy 槽位（本机 1 / 移动云电脑 2 / 腾讯云 3）
    deepseek-api    DeepSeek API 单元（成员 api-chat / api-reasoner）

对每个单元提供四个动作：

    start   启动：槽位置为「在岗」；本机宿主客户端没开时尝试拉起；API 单元校验 Key 后启用成员
    stop    停止：槽位置为「暂停」（不杀宿主客户端）；API 单元把成员置 paused（API 对话被拒）
    restart 重启：stop → start
    verify  验证：逐项核对 名册 / 通道 / 派工目录 / 工作包 / 交付目录 / 宿主客户端（或 API 真调用），
            结果落 `data/lifecycle.json` 并追加一条证据（kind=verify，幂等去重）

宿主客户端进程控制（`host_control`）单独一层：同一台机器上的 3 个槽位共用 1 个客户端进程，
所以进程级启停按 vendor（mavis / workbuddy）而不是按槽位。停止必须显式 `force=True`：
它会中断该机上该客户端的全部对话；本机 WorkBuddy 还承载当前工作会话与 AgentDesk 自身。

## 三条边界

1. **不谎报**：进程探测不到就写「未探测」，不写成通过；远程机只经已配置的 SSH 别名探测。
2. **不越权**：启动/停止只改 AgentDesk 自己的名册状态与 API 门禁，不替外部客户端点 UI。
3. **状态单一真值**：启停的直接真值是名册 `status`（active / paused），本模块只缓存验证结果与事件，
   不另存一份「运行态」——避免两个状态源互相撒谎。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from . import api_channel, evidence, paths, registry

SCHEMA = "agentdesk-lifecycle/1"

#: 受管单元定义。`package` 是派工目录下的工作包文件名（不含 .md），`batch` 是交付目录名。
UNITS = (
    {"id": "mavis-1", "name": "马维斯 1 号", "kind": "slot", "vendor": "mavis",
     "host": "local", "batch": "M1", "package": "M1",
     "duty": "F-RS-09 模型接入与网关 + T-10 六张待立卡"},
    {"id": "mavis-2", "name": "马维斯 2 号", "kind": "slot", "vendor": "mavis",
     "host": "local", "batch": "M2", "package": "M2",
     "duty": "T-13 评测 / 可观测四张待立卡"},
    {"id": "mavis-3", "name": "马维斯 3 号", "kind": "slot", "vendor": "mavis",
     "host": "local", "batch": "M3", "package": "M3",
     "duty": "四张契约卡（P-15 / P-17 / P-18 / P-19）"},
    {"id": "mavis-4", "name": "马维斯 4 号", "kind": "slot", "vendor": "mavis",
     "host": "cloudpc", "batch": "M4", "package": "M4",
     "duty": "31 张 verified 卡三态核验（第一批）"},
    {"id": "mavis-5", "name": "马维斯 5 号", "kind": "slot", "vendor": "mavis",
     "host": "cloudpc", "batch": "M5", "package": "M5",
     "duty": "32 张 verified 卡三态核验（第二批）"},
    {"id": "mavis-6", "name": "马维斯 6 号", "kind": "slot", "vendor": "mavis",
     "host": "cloudpc", "batch": "M6", "package": "M6",
     "duty": "65 个未作主参照项目深筛"},
    {"id": "workbuddy-1", "name": "WorkBuddy 1 号", "kind": "slot", "vendor": "workbuddy",
     "host": "local", "batch": "W1", "package": "README", "delivery": "",
     "duty": "主控：派工 / 验收 / 唯一提交人"},
    {"id": "workbuddy-2", "name": "WorkBuddy 2 号", "kind": "slot", "vendor": "workbuddy",
     "host": "cloudpc", "batch": "W2", "package": "WB2",
     "duty": "独立验收 + 回归测试站（移动云电脑）"},
    {"id": "workbuddy-3", "name": "WorkBuddy 3 号", "kind": "slot", "vendor": "workbuddy",
     "host": "tccloud", "batch": "W3", "package": "WB3",
     "duty": "远程独立复核（腾讯云，经 SSH 别名 tccloud）"},
    {"id": "deepseek-api", "name": "DeepSeek API", "kind": "api", "vendor": "deepseek",
     "host": "api", "members": ["api-chat", "api-reasoner"],
     "duty": "API 通道：deepseek-chat / deepseek-reasoner"},
)

HOSTS = {
    "local": {"key": "local", "name": "本机 TTT002"},
    "cloudpc": {"key": "cloudpc", "name": "移动云电脑（共享盘 Z: ＝ 本机 L:）"},
    "tccloud": {"key": "tccloud", "name": "腾讯云 10_2_0_8"},
    "api": {"key": "api", "name": "DeepSeek API"},
}

#: 跨机盘符映射：同一份共享盘，本机是 L:，移动云电脑上是 Z:。
#: 只用于「展示给云端执行体看的启动提示词」，本机读写/校验仍用 L:。
HOST_DRIVE_MAP = {"cloudpc": {"L": "Z"}}


def _host_path_text(host: str, text: str) -> str:
    """把提示词里的盘符按目标机器映射（如 cloudpc: L:\\... → Z:\\...）。"""
    out = str(text or "")
    for src, dst in (HOST_DRIVE_MAP.get(str(host or "")) or {}).items():
        out = re.sub(r"(?i)(?<![A-Za-z0-9_])%s:(?=[\\/])" % re.escape(src),
                     dst + ":", out)
    return out

#: 宿主客户端（按 vendor）：procs=存活判据（任一进程在即算在跑）；kill=停止时结束的映像名
LOCAL_APP = {
    "mavis": {"label": "马维斯客户端",
              "procs": ("Marvis.exe", "MarvisHost.exe", "MarvisAgent.exe"),
              "kill": ("Marvis.exe", "MarvisHost.exe", "MarvisAgent.exe",
                       "MarvisKnowledgebase.exe", "MarvisMCP.exe")},
    "workbuddy": {"label": "WorkBuddy 客户端",
                  "procs": ("WorkBuddy-app.exe", "WorkBuddy.exe"),
                  "kill": ("WorkBuddy-app.exe", "WorkBuddy.exe")},
}

#: 腾讯云探测：目录 + 客户端进程，一条 SSH 命令回来
TC_SSH_ALIAS = "tccloud"
TC_DIR = "C:/rhgc/w3"
TC_CMD = ('if exist C:/rhgc/w3 echo LG_W3_YES & tasklist | findstr /I workbuddy')

_PROC_CACHE = {"at": 0.0, "names": set()}
_PROC_TTL = 3.0


# ── 基础读写 ──────────────────────────────────────────────

def state_file() -> Path:
    return paths.data() / "lifecycle.json"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load() -> dict:
    p = state_file()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    d.setdefault("schema", SCHEMA)
    if not isinstance(d.get("verify"), dict):
        d["verify"] = {}
    if not isinstance(d.get("events"), list):
        d["events"] = []
    return d


def _save(d: dict) -> None:
    d["schema"] = SCHEMA
    d["updated_at"] = registry.now()
    d["events"] = (d.get("events") or [])[-200:]
    _atomic_write(state_file(), json.dumps(d, ensure_ascii=False, indent=2) + "\n")


def _record(d: dict, unit_id: str, action: str, ok: bool, detail: str = "") -> None:
    d["events"].append({"at": registry.now(), "unit": unit_id, "action": action,
                        "ok": bool(ok), "detail": str(detail or "")[:300]})


def find_unit(unit_id: str) -> dict:
    """按单元 id 或成员 id（api-chat / api-reasoner）找单元定义。"""
    uid = str(unit_id or "").strip()
    if uid == "all" or uid == "":
        raise ValueError("需要具体单元 id")
    for u in UNITS:
        if u["id"] == uid or uid in (u.get("members") or []):
            return dict(u)
    raise ValueError("未知受管单元：%s（可选：%s）"
                     % (uid, "/".join(u["id"] for u in UNITS)))


# ── 进程探测（纯标准库，不引第三方库）──────────────────────

def _win_proc_names() -> set:
    try:
        import ctypes
        from ctypes import wintypes as wt

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", wt.WCHAR * 260),
            ]

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        k.CreateToolhelp32Snapshot.restype = wt.HANDLE
        k.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k.Process32FirstW.restype = wt.BOOL
        k.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k.Process32NextW.restype = wt.BOOL
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.CloseHandle.restype = wt.BOOL

        snap = k.CreateToolhelp32Snapshot(0x2, 0)      # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return set()
        names = set()
        try:
            ent = PROCESSENTRY32W()
            ent.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = k.Process32FirstW(snap, ctypes.byref(ent))
            while ok:
                if ent.szExeFile:
                    names.add(ent.szExeFile)
                ok = k.Process32NextW(snap, ctypes.byref(ent))
        finally:
            k.CloseHandle(snap)
        return names
    except Exception:  # noqa: BLE001 - 探测失败返回空集，由上层写「未探测」
        return set()


def _posix_proc_names() -> set:
    try:
        out = subprocess.run(["ps", "-eo", "comm="], capture_output=True, text=True,
                             timeout=5).stdout
        return {line.strip().split("/")[-1] for line in out.splitlines() if line.strip()}
    except Exception:  # noqa: BLE001
        return set()


def process_names(max_age: float = _PROC_TTL) -> set:
    now = time.time()
    if _PROC_CACHE["names"] and (now - _PROC_CACHE["at"]) < max_age:
        return set(_PROC_CACHE["names"])
    names = _win_proc_names() if os.name == "nt" else _posix_proc_names()
    _PROC_CACHE["at"] = now
    _PROC_CACHE["names"] = names
    return set(names)


def host_status(probe: bool = True) -> dict:
    """本机宿主客户端状态；probe=False（快照）不列进程，三项都标未探测。"""
    apps = {}
    names = {str(x).lower() for x in (process_names() if probe else set())}
    for vendor, spec in LOCAL_APP.items():
        running = None
        if probe:
            running = any(p.lower() in names for p in spec["procs"])
        apps[vendor] = {"label": spec["label"], "running": running,
                        "procs": list(spec["procs"]), "probed": bool(probe)}
    return {
        "local": {"key": "local", "name": HOSTS["local"]["name"], "probed": bool(probe),
                  "apps": apps},
        "cloudpc": {"key": "cloudpc", "name": HOSTS["cloudpc"]["name"], "probed": False,
                    "note": "共享盘跨机生效（本机 L: ＝ 云电脑 Z:）；槽位状态跨机生效，进程需机上人员确认"},
        "tccloud": {"key": "tccloud", "name": HOSTS["tccloud"]["name"], "probed": False,
                    "note": "经 SSH 别名 %s 探测（验证时现测）" % TC_SSH_ALIAS},
    }


# ── 宿主客户端启停 ─────────────────────────────────────────

def _app_exe(vendor: str):
    if vendor == "mavis":
        roots = [Path("L:/Program Files/Tencent/Marvis/Application"),
                 Path("C:/Program Files/Tencent/Marvis/Application"),
                 Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Marvis"]
        for root in roots:
            if root.is_dir():
                hits = sorted(root.glob("*/Marvis.exe")) or sorted(root.glob("Marvis.exe"))
                if hits:
                    return hits[-1]
        return None
    if vendor == "workbuddy":
        p = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "WorkBuddy" / "WorkBuddy.exe"
        return p if p.is_file() else None
    return None


def launch_local_app(vendor: str) -> tuple:
    """拉起本机客户端（不等待其初始化）。返回 (ok, note)。"""
    exe = _app_exe(vendor)
    if exe is None:
        return False, "找不到 %s 客户端可执行文件" % LOCAL_APP.get(vendor, {}).get("label", vendor)
    try:
        flags = 0
        if os.name == "nt":
            flags = 0x00000008 | 0x00000200        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            subprocess.Popen([str(exe)], cwd=str(exe.parent), close_fds=True,
                             creationflags=flags)
        else:
            subprocess.Popen([str(exe)], cwd=str(exe.parent), close_fds=True,
                             start_new_session=True)
        return True, "已拉起 %s（%s）" % (LOCAL_APP[vendor]["label"], exe.name)
    except Exception as exc:  # noqa: BLE001 - 拉起失败要如实回报
        return False, "拉起失败：%s: %s" % (type(exc).__name__, str(exc)[:120])


def host_control(vendor: str, action: str, force: bool = False) -> dict:
    """宿主客户端进程控制。只作用于本机；停止必须显式 force=True（会中断该机全部对话）。"""
    vendor = str(vendor or "").strip()
    action = str(action or "").strip()
    if vendor not in LOCAL_APP:
        raise ValueError("未知宿主：%s（可选：%s）" % (vendor, "/".join(LOCAL_APP)))
    if action not in ("start", "stop"):
        raise ValueError("action 只能是 start / stop")
    cur = host_status()["local"]["apps"].get(vendor, {})
    if action == "start":
        if cur["running"]:
            return {"ok": True, "vendor": vendor, "action": "start", "running": True,
                    "note": "%s 已在运行" % cur["label"]}
        ok, note = launch_local_app(vendor)
        if ok:
            time.sleep(0.8)
        now = host_status()["local"]["apps"].get(vendor, {})
        return {"ok": bool(ok), "vendor": vendor, "action": "start",
                "running": now["running"], "note": note}
    # stop
    if not cur["running"]:
        return {"ok": True, "vendor": vendor, "action": "stop", "running": False,
                "note": "%s 未在运行" % cur["label"]}
    if not force:
        extra = ""
        if vendor == "workbuddy":
            extra = "；且本机 WorkBuddy 承载当前工作会话与 AgentDesk 服务，停止会立即中断本次会话"
        raise ValueError("拒绝停止 %s：会使该机全部对话中断%s。确需停止请显式 force=true。"
                         % (cur["label"], extra))
    killed = []
    for img in LOCAL_APP[vendor]["kill"]:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/IM", img, "/T", "/F"],
                               capture_output=True, timeout=15)
            else:
                subprocess.run(["pkill", "-f", img], capture_output=True, timeout=15)
            killed.append(img)
        except Exception:  # noqa: BLE001 - 个别映像不在运行不影响其余
            continue
    time.sleep(0.6)
    now = host_status()["local"]["apps"].get(vendor, {})
    return {"ok": not now["running"], "vendor": vendor, "action": "stop",
            "running": now["running"], "killed": killed,
            "note": "已停止 %s" % cur["label"] if not now["running"]
                    else "%s 仍有进程未退出，请人工检查" % cur["label"]}


# ── 单元启停 ──────────────────────────────────────────────

def _unit_targets(u: dict) -> list:
    return list(u.get("members") or [u["id"]])


def start(unit_id: str) -> dict:
    u = find_unit(unit_id)
    d = _load()
    targets = _unit_targets(u)
    launched = False
    note = ""
    if u["kind"] == "api":
        if not api_channel.api_key():
            raise ValueError("没有 DeepSeek API Key：设置 DEEPSEEK_API_KEY、工程根 .env，"
                             "或检查 agentdesk.json [api].key_file")
        for m in targets:
            registry.update_agent(m, status="active")
        note = "API 单元已启用（成员：%s）" % " / ".join(targets)
    else:
        registry.update_agent(u["id"], status="active")
        if u["host"] == "local":
            app = host_status()["local"]["apps"].get(u["vendor"], {})
            if app.get("running") is False:
                launched, hnote = launch_local_app(u["vendor"])
                note = hnote if launched else ("槽位已置为在岗；" + hnote)
            elif app.get("running"):
                note = "槽位已置为在岗；本机%s在运行" % app.get("label", u["vendor"])
            else:
                note = "槽位已置为在岗"
        else:
            note = "槽位已置为在岗（%s 通过共享盘生效）" % HOSTS.get(u["host"], {}).get("name", u["host"])
    res = {"ok": True, "unit": u["id"], "action": "start", "state": "running",
           "targets": targets, "host": u["host"], "host_launched": launched, "note": note}
    _record(d, u["id"], "start", True, note)
    _save(d)
    return res


def stop(unit_id: str) -> dict:
    u = find_unit(unit_id)
    d = _load()
    targets = _unit_targets(u)
    for m in targets:
        registry.update_agent(m, status="paused")
    note = ("API 单元已停止（成员 paused，api_chat 会被拒绝）" if u["kind"] == "api"
            else "槽位已停止（paused）；未结束宿主客户端进程（客户端级启停见宿主控制）")
    res = {"ok": True, "unit": u["id"], "action": "stop", "state": "stopped",
           "targets": targets, "host": u["host"], "note": note}
    _record(d, u["id"], "stop", True, note)
    _save(d)
    return res


def restart(unit_id: str) -> dict:
    u = find_unit(unit_id)
    stop(u["id"])
    res = start(u["id"])
    res["action"] = "restart"
    d = _load()
    _record(d, u["id"], "restart", True, res.get("note", ""))
    _save(d)
    return res


# ── 验证 ──────────────────────────────────────────────────

def _ck(name: str, ok: bool, detail: str = "") -> dict:
    return {"name": name, "ok": bool(ok), "detail": str(detail or "")[:240]}


def _ssh_probe_tccloud() -> dict:
    """腾讯云：探测工作目录与客户端进程。用 SSH 别名 tccloud（密钥不入代码/数据）。"""
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", TC_SSH_ALIAS, TC_CMD]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=15,
                           encoding="utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001 - 探测失败要如实回报
        return {"ok": False, "dir_ok": False, "app_running": False,
                "detail": "SSH 探测失败：%s: %s" % (type(exc).__name__, str(exc)[:100])}
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    dir_ok = "LG_W3_YES" in out
    app_running = "workbuddy" in out.lower()
    flag = []
    flag.append("目录 %s %s" % (TC_DIR, "存在" if dir_ok else "不可达"))
    flag.append("客户端 %s" % ("在运行" if app_running else "未见进程"))
    return {"ok": bool(dir_ok and app_running), "dir_ok": dir_ok,
            "app_running": app_running, "detail": "；".join(flag)}


def _verify_slot(u: dict) -> list:
    checks = []
    try:
        agent = registry.get_agent(u["id"])
        checks.append(_ck("名册", True, "status=%s · %s" % (agent.get("status"), agent.get("name"))))
    except ValueError as exc:
        checks.append(_ck("名册", False, str(exc)))

    ch = registry.get_channel(u["id"])
    chat_id = ch.get("chat_id") or ""
    mode = ch.get("mode") or ""
    checks.append(_ck("通道", bool(chat_id), "%s · %s" % (mode or "未绑定", chat_id or "缺 chat_id")))

    disp = Path(str(ch.get("dir") or "")) if ch.get("dir") else None
    dir_ok = bool(disp) and disp.is_dir()
    checks.append(_ck("派工目录", dir_ok, str(disp) if disp else "通道未登记 dir"))
    if dir_ok:
        pkg = disp / ("%s.md" % u.get("package", ""))
        checks.append(_ck("工作包", pkg.is_file(), str(pkg)))
        dv = u.get("delivery", u.get("batch") or "")
        if dv == "":
            checks.append(_ck("交付目录", True, "主控：产出直接落主干，无独立交付目录"))
        else:
          ddir = disp.parent / "deliveries" / str(dv)
          if ddir.is_dir():
            marks = [x for x in ("STARTED", "BLOCKED", "DONE") if (ddir / x).is_file()]
            checks.append(_ck("交付目录", True, "%s（%s）" % (
                ddir.name, "/".join(marks) if marks else "尚无 STARTED")))
          else:
            checks.append(_ck("交付目录", False, str(ddir)))
    else:
        checks.append(_ck("工作包", False, "派工目录不存在，无法核对"))
        checks.append(_ck("交付目录", False, "派工目录不存在，无法核对"))

    if u["host"] == "local":
        app = host_status()["local"]["apps"].get(u["vendor"], {})
        running = app.get("running")
        checks.append(_ck("宿主客户端", bool(running),
                          "%s · %s" % (app.get("label", u["vendor"]),
                                       "运行中" if running else ("未运行" if running is False else "未探测"))))
    elif u["host"] == "cloudpc":
        checks.append(_ck("宿主客户端", True,
                          "未探测：移动云电脑走共享盘（本机 L: ＝ 云电脑 Z:），本机不可直接探测其进程（需机上人员确认）"))
    elif u["host"] == "tccloud":
        r = _ssh_probe_tccloud()
        checks.append(_ck("宿主客户端", r["ok"], r["detail"]))
    return checks


def _verify_api(u: dict) -> list:
    checks = []
    key = api_channel.api_key()
    checks.append(_ck("密钥", bool(key), "source=%s" % (api_channel.key_source() or "none")))
    if not key:
        return checks
    for model in ("deepseek-chat", "deepseek-reasoner"):
        t0 = time.time()
        text, usage, err, tries = "", {}, "", 0
        for tries in (1, 2):                      # 网络抖动重试一次；两次都败才算失败
            try:
                msg, usage = api_channel.call(
                    [{"role": "user", "content": "只回复：OK"}], model=model,
                    max_tokens=(64 if model.endswith("reasoner") else 16),
                    temperature=0, timeout=45)
                text = str(msg or "").strip()
                usage = usage or {}
                if text:
                    err = ""
                    break
                err = "API 返回空内容"
            except Exception as exc:  # noqa: BLE001 - 失败原因要原样带回
                err = str(exc)[:160]
            if tries == 1:
                time.sleep(0.5)
        if text:
            checks.append(_ck(model, True, "%.1fs · 回复=%r · tokens=%s%s"
                              % (time.time() - t0, text[:16], usage.get("total_tokens", "?"),
                                 " · 重试后成功" if tries > 1 else "")))
        else:
            checks.append(_ck(model, False, "%s（尝试 %d 次）" % (err, tries)))
    return checks


def verify(unit_id: str = "all") -> dict:
    """验证一个或全部受管单元；结果写 data/lifecycle.json 并追加证据（kind=verify）。"""
    if unit_id and str(unit_id).strip() not in ("", "all"):
        targets = [find_unit(unit_id)]
    else:
        targets = [dict(u) for u in UNITS]
    d = _load()
    results = []
    for u in targets:
        checks = _verify_api(u) if u["kind"] == "api" else _verify_slot(u)
        ok = bool(checks) and all(c["ok"] for c in checks)
        summary_txt = "；".join("%s %s" % ("✓" if c["ok"] else "✗", c["name"]) for c in checks)
        rec = {"ok": ok, "at": registry.now(), "checks": checks, "summary": summary_txt}
        d["verify"][u["id"]] = rec
        for m in _unit_targets(u):
            try:
                evidence.add(m, "verify", ok, locator="lifecycle:%s" % u["id"],
                             quote=summary_txt[:300],
                             note="运行验证（启动/停止管理面口径）")
            except ValueError:
                pass
        _record(d, u["id"], "verify", ok, summary_txt)
        results.append({"id": u["id"], "name": u["name"], **rec})
    _save(d)
    return {"ok": all(r["ok"] for r in results), "total": len(results),
            "passed": sum(1 for r in results if r["ok"]), "items": results}


# ── 启动提示词与能力规则（管控页可设置）────────────────────

#: 通道未登记 dir 时的管理路径兜底（与 _runtime/dispatch/README.md 对齐）
DISPATCH_FALLBACK = "L:/githubworkspace/云匠矩阵-V2.0/_runtime/dispatch"


def _winpath(p) -> str:
    """展示给人看的 Windows 路径（正斜杠转反斜杠，去尾部斜杠）。"""
    s = str(p or "").strip().replace("/", "\\")
    return s.rstrip("\\")


def _unit_mgmt_dir(u: dict) -> str:
    """单元的管理路径：槽位取通道登记 dir（腾讯云无 L 盘，走远端 w3 目录）；API 走 AgentDesk 工程根。
    云电脑槽位按 HOST_DRIVE_MAP 展示其机上盘符（Z:）。"""
    if u["kind"] == "api":
        return _winpath(paths.root().resolve())
    if u["host"] == "tccloud":
        return _winpath(TC_DIR)
    ch = registry.get_channel(_unit_targets(u)[0])
    p = _winpath(ch.get("dir") or DISPATCH_FALLBACK)
    return _host_path_text(u.get("host", ""), p)


def default_rules(u: dict) -> str:
    """默认能力规则（按单元职责与机器）；可在管控页改，自定义规则存 data/lifecycle.json 的 rules。"""
    pkg = u.get("package") or u.get("batch") or ""
    if u["kind"] == "api":
        return "\n".join([
            "1. 凭证只从环境或本机文件读取；不把密钥/令牌写进对话、文件或画面。",
            "2. api-chat 用 deepseek-chat；api-reasoner 用 deepseek-reasoner；均由 AgentDesk 留痕。",
            "3. 回答先结论后证据；调用失败原样回报，不伪造成功；不代 owner 决策。",
            "4. 单元停止（paused）时 api_chat 会被拒绝：先在管控页「启动」。",
        ])
    if u["host"] == "tccloud":
        return "\n".join([
            "1. 腾讯云看不到 L 盘：材料在 C:\\rhgc\\w3\\inbox\\（主控投放），结论写 C:\\rhgc\\w3\\outbox\\。",
            "2. 只读复核：按快照独立复跑测试、核对 file:line 与证据；不改 inbox、不执行未审脚本。",
            "3. 结论三档（通过 / 有条件通过 / 退回），附复跑命令与输出；探测不到写「未探测」。",
            "4. 不把任何密钥/令牌写进交付物；不代 owner 决策；不自行 git 提交。",
        ])
    if u["id"] == "workbuddy-1":
        return "\n".join([
            "1. 主控：派工 / 验收 / 唯一提交人；批次材料看管理路径下 README.md 与 RESOURCES.md。",
            "2. 验收按「写范围 / 可复跑 / 判据闭环 / 整洁」四项，结论三档；不达标退回。",
            "3. 只有主控可提交三仓、改卡状态与登记 catalog；完成后写入消息箱 outbox。",
            "4. 不代 owner 决策（OD-01~OD-12 留白）；不虚报验证、不虚构证据。",
        ])
    if u["id"] == "workbuddy-2":
        return "\n".join([
            "1. 先读管理路径下 README.md 与本槽位工作包 WB2.md；开工先在交付目录写 STARTED。",
            "2. 独立验收：不信自述，只看写范围核验 / 独立复跑 / 判据闭环；只读，只写自己的交付目录。",
            "3. 结论三档（通过 / 有条件通过 / 退回），附复跑命令与结果；证据不符直接退回。",
            "4. 交付 report.md / evidence.json / DONE；不自行 git 提交；不代 owner 决策。",
        ])
    if u["vendor"] == "mavis" and u.get("batch") in ("M4", "M5", "M6"):
        return "\n".join([
            "1. 先读管理路径下 README.md 与本槽位工作包 %s.md；开工先在交付目录写 STARTED。" % pkg,
            "2. 只读核验：不改产品代码、模式卡与共享文件；只写自己的交付目录。",
            "3. 每条结论带 file:line 或复跑命令与输出；探测不到写「未探测」，不虚构、不谎报。",
            "4. 交付 report.md / evidence.json / DONE；不自行 git 提交（主控唯一提交）。",
            "5. 不代 owner 决策（OD-01~OD-12 留白）；新卡只出草稿、不带编号；被卡住写 BLOCKED.md。",
        ])
    # 实现类槽位 M1~M3（兜底）
    return "\n".join([
        "1. 先读管理路径下 README.md 与本槽位工作包 %s.md；开工先在交付目录写 STARTED。" % pkg,
        "2. 只改工作包「独占写范围」内路径；共享文件（catalog、02、既有卡、taxonomy、atlas）只读。",
        "3. 判据逐条有实现位置与测试；测试按约定剥离环境变量、用独立临时目录；不虚构数据。",
        "4. 交付 report.md / evidence.json / DONE；不自行 git 提交（主控唯一提交）。",
        "5. 不占 P 编号、不越权改其它模块；被卡住写 BLOCKED.md；不代 owner 决策。",
    ])


def _rules_for(u: dict, d: dict) -> tuple:
    """返回 (规则文本, 是否自定义)。"""
    custom = (d.get("rules") or {}).get(u["id"])
    if isinstance(custom, str) and custom.strip():
        return custom.strip(), True
    return default_rules(u), False


def set_rules(unit_id: str, text: str, reset: bool = False) -> dict:
    """设置受管单元的能力规则（写进启动提示词）。reset=True 或空文本 = 恢复默认模板。"""
    u = find_unit(unit_id)
    d = _load()
    if not isinstance(d.get("rules"), dict):
        d["rules"] = {}
    t = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if reset or not t:
        d["rules"].pop(u["id"], None)
        note = "能力规则已恢复默认"
    else:
        d["rules"][u["id"]] = t[:4000]
        note = "能力规则已保存（%d 字）" % len(t[:4000])
    _record(d, u["id"], "set_rules", True, note)
    _save(d)
    rules, custom = _rules_for(u, d)
    return {"ok": True, "unit": u["id"], "rules": rules, "custom": custom, "note": note}


def _prompt_for(u: dict, rules: str) -> str:
    """拼启动提示词：管理路径 →（路径下面）智能体名称、能力规则 → 工作包 / 交付路径。"""
    targets = _unit_targets(u)
    mgmt = _unit_mgmt_dir(u)
    drive_note = ("  （本机 L: 盘在移动云电脑上是 Z: 盘，同一份共享盘；以下路径均为云电脑上的 Z: 盘）"
                  if u["host"] in HOST_DRIVE_MAP else "")
    lines = ["【启动提示词 · %s（%s）】" % (u["name"], u["id"]),
             "管理路径：%s" % mgmt]
    if drive_note:
        lines.append(drive_note)
    lines += ["  ├─ 智能体名称：%s（%s）" % (u["name"], " / ".join(targets)),
              "  └─ 能力规则："]
    for r in rules.split("\n"):
        if r.strip():
            lines.append("       " + r.strip())
    if u["kind"] == "api":
        lines.append("通道：api-chat → deepseek-chat；api-reasoner → deepseek-reasoner")
        lines.append("启动：管控页「启动」或 python -m agentdesk --start deepseek-api；停止后 api_chat 会被拒绝。")
    elif u["host"] == "tccloud":
        lines.append("工作包：%s（由主控经 scp 投放；先看 inbox 里的工作包与材料）" % _winpath(TC_DIR + "/inbox/WB3.md"))
        lines.append("交付目录：%s\\outbox\\（主控拉回落 _runtime\\deliveries\\W3\\）" % _winpath(TC_DIR))
        lines.append("开工：先在 outbox 写 W3-READY.md，复核结论写 W3-accept-<批次>.md。")
    else:
        ch = registry.get_channel(targets[0])
        disp = ch.get("dir") or DISPATCH_FALLBACK
        pkg = u.get("package") or ""
        lines.append("工作包：%s" % _winpath("%s/%s.md" % (str(disp).rstrip("/"), pkg)))
        dv = u.get("delivery", u.get("batch") or "")
        if dv == "":
            lines.append("交付：产出直接落主干（主控唯一提交），无独立交付目录。")
        else:
            ddir = Path(str(disp)).parent / "deliveries" / dv
            lines.append("交付目录：%s\\" % _winpath(ddir))
        lines.append("开工：先读管理路径下 README.md 与本槽位工作包，再写交付目录的 STARTED；完成后写 report.md / evidence.json / DONE。")
    lines.append("说明：能力规则由 AgentDesk 管控页维护（http://192.168.1.2:8791/?tab=ops）；把本段完整发给对应聊天即可启动。")
    return _host_path_text(u.get("host", ""), "\n".join(lines))


def launch_prompt(unit_id: str) -> dict:
    """某受管单元的启动提示词（含管理路径、智能体名称、能力规则）。"""
    u = find_unit(unit_id)
    d = _load()
    rules, custom = _rules_for(u, d)
    return {"ok": True, "unit": u["id"], "name": u["name"], "rules": rules,
            "custom": custom, "prompt": _prompt_for(u, rules)}


# ── 投影 ──────────────────────────────────────────────────

def summary(probe: bool = True) -> dict:
    """给 state.py 用的只读投影：不写盘；probe=False 时不列进程（快照/离线）。"""
    agents = {a["id"]: a for a in registry.load_agents()}
    chans = registry.load_channels()["channels"]
    d = _load()
    vs = d.get("verify") or {}
    hs = host_status(probe=probe)
    units = []
    for u in UNITS:
        members = _unit_targets(u)
        statuses = [(agents.get(m) or {}).get("status", "missing") for m in members]
        if u["kind"] == "api":
            state = ("running" if all(s == "active" for s in statuses)
                     else ("stopped" if all(s in ("paused", "offline") for s in statuses)
                           else "mixed"))
        else:
            s = statuses[0]
            state = ("running" if s == "active" else
                     ("standby" if s == "standby" else
                      ("stopped" if s in ("paused", "offline") else "unknown")))
        ch = chans.get(members[0]) or {}
        v = vs.get(u["id"]) or {}
        rules, rules_custom = _rules_for(u, d)
        units.append({
            "id": u["id"], "name": u["name"], "kind": u["kind"], "vendor": u["vendor"],
            "host": u["host"], "host_name": HOSTS.get(u["host"], {}).get("name", u["host"]),
            "batch": u.get("batch", ""), "duty": u.get("duty", ""),
            "members": members, "agent_status": statuses if len(statuses) > 1 else statuses[0],
            "state": state,
            "channel": {"mode": ch.get("mode") or "", "chat_id": ch.get("chat_id") or "",
                        "dir": ch.get("dir") or ""},
            "verify": {"ok": v.get("ok"), "at": v.get("at", ""),
                       "summary": v.get("summary", ""), "checks": v.get("checks") or []},
            "rules": rules, "rules_custom": rules_custom,
            "prompt": _prompt_for(u, rules),
        })
    api = api_channel.status()
    api.pop("key_mask", None)
    api.pop("key_len", None)
    api["last_verify"] = vs.get("deepseek-api") or {}
    return {
        "units": units, "hosts": hs, "api": api,
        "events": (d.get("events") or [])[-20:],
        "counts": {"total": len(units),
                   "running": sum(1 for x in units if x["state"] == "running"),
                   "stopped": sum(1 for x in units if x["state"] == "stopped"),
                   "verified": sum(1 for x in units if (x["verify"] or {}).get("ok") is True)},
    }


def render_line(u: dict) -> str:
    """CLI 与日志用的一行摘要。"""
    v = u.get("verify") or {}
    vtxt = ("验证✓ " + v.get("at", "")) if v.get("ok") is True else (
        ("验证✗ " + v.get("at", "")) if v.get("ok") is False else "未验证")
    return "%-12s %-10s %-22s %-8s %s" % (
        u["id"], u["state"], u["host_name"], u.get("batch") or "—", vtxt)
