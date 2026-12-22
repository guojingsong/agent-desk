#!/usr/bin/env bash
# AgentDesk MCP stdio 启动器（Git Bash）
#
# 用法：
#   bash agentdesk-mcp.sh            启动 MCP stdio 服务（供马维斯等 MCP 客户端调用；会阻塞等 stdin）
#   bash agentdesk-mcp.sh config     打印马维斯「自定义配置 MCP」要粘贴的 JSON（command=Git Bash，args=本脚本）
#   bash agentdesk-mcp.sh test       自测：initialize -> tools/list -> lifecycle_list
#   bash agentdesk-mcp.sh list       打印 10 个受管单元当前状态
#   bash agentdesk-mcp.sh help       显示用法
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SELF="${ROOT}/$(basename "${BASH_SOURCE[0]}")"

# Windows 风格路径（给 Windows 版 python.exe 用）
if command -v cygpath >/dev/null 2>&1; then
  ROOT_W="$(cygpath -w "$ROOT")"
  SELF_W="$(cygpath -w "$SELF")"
else
  ROOT_W='L:\githubworkspace\rhgc-projects\agent-desk'
  SELF_W="${ROOT_W}\\agentdesk-mcp.sh"
fi

PY="${AGENTDESK_PYTHON:-/c/Users/guo/AppData/Local/Programs/Python/Python312/python.exe}"
if [ ! -x "$PY" ]; then
  PY="$(command -v python.exe 2>/dev/null || command -v python || true)"
fi
if [ -z "$PY" ] || [ ! -x "$PY" ]; then
  echo "找不到 Python，请设置 AGENTDESK_PYTHON 指向 Python 3.12 可执行文件" >&2
  exit 127
fi
PY_W="$(cygpath -w "$PY" 2>/dev/null || echo "$PY")"

export PYTHONPATH="${ROOT_W}\\src"
export AGENTDESK_ROOT="${ROOT_W}"
export PYTHONIOENCODING=utf-8

cmd="${1:-serve}"
case "$cmd" in
  serve)
    exec "$PY" -m agentdesk --mcp
    ;;
  config)
    BASH_EXE="/c/Program Files/Git/bin/bash.exe"
    [ -x "$BASH_EXE" ] || BASH_EXE="$(command -v bash)"
    BASH_W="$(cygpath -w "$BASH_EXE")"
    "$PY" - "$BASH_W" "$SELF_W" "$ROOT_W" <<'PY'
import json, sys
bash_w, self_w, root_w = sys.argv[1:4]
cfg = {
    "mcpServers": {
        "agentdesk": {
            "command": bash_w,
            "args": [self_w],
            "env": {"AGENTDESK_ROOT": root_w, "PYTHONIOENCODING": "utf-8"},
        }
    }
}
print(json.dumps(cfg, ensure_ascii=False, indent=2))
PY
    ;;
  test)
    "$PY" - "$SELF_W" <<'PY'
import json, subprocess, sys
self_w = sys.argv[1]
msgs = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2024-11-05", "capabilities": {},
        "clientInfo": {"name": "agentdesk-mcp-sh-selftest", "version": "1"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
     "params": {"name": "lifecycle_list", "arguments": {"probe": False}}},
]
inp = "\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n"
r = subprocess.run(["bash", self_w], input=inp, capture_output=True, text=True,
                   encoding="utf-8", errors="replace", timeout=90)
if r.returncode != 0:
    print("失败 rc=%s stderr=%s" % (r.returncode, r.stderr.strip()[:400]))
    sys.exit(1)
out = {}
for line in r.stdout.splitlines():
    if line.strip().startswith("{"):
        d = json.loads(line)
        if d.get("id") is not None:
            out[d["id"]] = d
ok = True
if 1 in out and out[1].get("result", {}).get("serverInfo"):
    print("[OK] initialize:", out[1]["result"]["serverInfo"])
else:
    ok = False; print("[FAIL] initialize")
tools = out.get(2, {}).get("result", {}).get("tools", [])
if len(tools) == 8:
    print("[OK] tools/list: 8 个 ->", ", ".join(t["name"] for t in tools))
else:
    ok = False; print("[FAIL] tools/list:", len(tools))
if 3 in out:
    j = json.loads(out[3]["result"]["content"][0]["text"])
    print("[OK] lifecycle_list:", j["counts"], "units=%d" % len(j["units"]))
else:
    ok = False; print("[FAIL] lifecycle_list")
sys.exit(0 if ok else 1)
PY
    ;;
  list)
    "$PY" -m agentdesk --lifecycle
    ;;
  help|-h|--help)
    sed -n '2,10p' "$SELF"
    ;;
  *)
    echo "未知子命令: $cmd（可用：serve / config / test / list / help）" >&2
    exit 2
    ;;
esac
