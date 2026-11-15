"""最小 Chrome DevTools Protocol 客户端（纯标准库）。

血缘（代码私有化，非运行时依赖）
--------------------------------
本文件复制自云匠矩阵 V1.0 的 `协同开发-CD/products/pro5-agent/pro5_agent/cdp.py`，
2026-11-15 随「元工具-AgentDesk」产品提取一并私有化。原文件保留了 2026-11-04、
2026-11-09 两次实战排障结论（代理绕行、发送按钮三套兜底），这两处**不要简化**：
它们是踩过的坑，不是可选优化。本工程不 import V1.0 任何模块，故整份复制而非引用。

为什么自己写：
    旧实现 `workbench/services/cdp_fetcher.py` 同时依赖 **PyQt5**（QThread）与
    **websocket-client**，两者在服务器端都不可用。套件要求「无头、零第三方依赖」，
    所以这里用标准库实现 WebSocket 握手 + 帧编解码 + CDP 会话。

能力边界：
    · 只做「文本帧」与 ping/pong，不支持分片压缩（CDP 默认不压缩）。
    · 单线程阻塞调用，够 execute/evaluate 这种一问一答用。

用法：
    s = Session(9222)
    s.eval("document.title")
    s.call("Page.navigate", {"url": "https://chat.deepseek.com"})
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time
import urllib.request


class CDPError(RuntimeError):
    pass


# ── HTTP 发现 ─────────────────────────────────────────────
#: 本机 CDP 请求必须**绕过系统代理**。
#: 2026-11-04 重启电脑后出现：环境里 HTTP_PROXY=http://127.0.0.1:51464 且 NO_PROXY 为空，
#: 于是访问 127.0.0.1:9222 的请求被送进代理，返回 502 Bad Gateway——
#: 表现为"端口开着、页面列不出来"，很容易误判成浏览器没起来。
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_json(port: int, path: str = "/json/version", timeout: float = 3.0) -> dict:
    url = "http://127.0.0.1:%d%s" % (port, path)
    with _LOCAL_OPENER.open(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def list_targets(port: int, timeout: float = 3.0) -> list:
    return http_json(port, "/json/list", timeout)


def port_open(port: int, timeout: float = 0.8) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex(("127.0.0.1", port)) == 0


def new_tab(port: int, url: str, timeout: float = 5.0) -> dict:
    """新开标签页。新版 Chrome 要求 PUT。"""
    target = "http://127.0.0.1:%d/json/new?%s" % (port, urllib.request.quote(url, safe=""))
    req = urllib.request.Request(target, method="PUT")
    with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ── WebSocket 帧 ──────────────────────────────────────────
def encode_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """客户端帧：FIN=1，必须掩码。"""
    n = len(payload)
    head = bytearray([0x80 | opcode])
    if n < 126:
        head.append(0x80 | n)
    elif n < 65536:
        head.append(0x80 | 126)
        head += struct.pack("!H", n)
    else:
        head.append(0x80 | 127)
        head += struct.pack("!Q", n)
    key = os.urandom(4)
    head += key
    masked = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return bytes(head) + masked


def decode_frame(data: bytes) -> tuple:
    """解一帧（服务端帧通常不掩码）。返回 (fin, opcode, payload, consumed)。"""
    if len(data) < 2:
        raise CDPError("帧不完整")
    b1, b2 = data[0], data[1]
    fin = bool(b1 & 0x80)
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    n = b2 & 0x7F
    idx = 2
    if n == 126:
        n = struct.unpack("!H", data[idx:idx + 2])[0]
        idx += 2
    elif n == 127:
        n = struct.unpack("!Q", data[idx:idx + 8])[0]
        idx += 8
    key = b""
    if masked:
        key = data[idx:idx + 4]
        idx += 4
    payload = data[idx:idx + n]
    if masked:
        payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return fin, opcode, payload, idx + n


class WSClient:
    """极简 WebSocket 客户端（文本帧）。"""

    def __init__(self, url: str, timeout: float = 8.0) -> None:
        if not url.startswith("ws://"):
            raise CDPError("只支持 ws://，收到 %s" % url)
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.host = host
        self.port = int(port or 80)
        self.path = "/" + path
        self.timeout = timeout
        self.sock = None
        self._pending = b""

    def connect(self) -> "WSClient":
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n"
               % (self.path, self.host, self.port, key))
        sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise CDPError("握手失败：连接被关闭")
            buf += chunk
            if len(buf) > 65536:
                raise CDPError("握手失败：响应头过大")
        head, _, rest = buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n")[0].decode("latin-1")
        if "101" not in status:
            raise CDPError("握手失败：%s" % status)
        self.sock = sock
        self._pending = rest
        return self

    def _read_exact(self, n: int) -> bytes:
        out = self._pending
        while len(out) < n:
            chunk = self.sock.recv(max(4096, n - len(out)))
            if not chunk:
                raise CDPError("连接已关闭")
            out += chunk
        self._pending = out[n:]
        return out[:n]

    def send_text(self, text: str) -> None:
        self.sock.sendall(encode_frame(text.encode("utf-8"), 0x1))

    def recv_text(self, timeout: float = 8.0) -> str:
        self.sock.settimeout(timeout)
        while True:
            head = self._read_exact(2)
            b1, b2 = head[0], head[1]
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read_exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read_exact(8))[0]
            key = self._read_exact(4) if masked else b""
            data = self._read_exact(n)
            if masked:
                data = bytes(b ^ key[i % 4] for i, b in enumerate(data))

            if opcode == 0x9:                      # ping → pong
                self.sock.sendall(encode_frame(data, 0xA))
                continue
            if opcode == 0xA:                      # pong
                continue
            if opcode == 0x8:                      # close
                raise CDPError("服务端关闭连接")
            if opcode in (0x1, 0x2):
                msg = data
                while not fin:                     # 续帧
                    head = self._read_exact(2)
                    f2, op2 = bool(head[0] & 0x80), head[0] & 0x0F
                    m2 = bool(head[1] & 0x80)
                    n2 = head[1] & 0x7F
                    if n2 == 126:
                        n2 = struct.unpack("!H", self._read_exact(2))[0]
                    elif n2 == 127:
                        n2 = struct.unpack("!Q", self._read_exact(8))[0]
                    k2 = self._read_exact(4) if m2 else b""
                    d2 = self._read_exact(n2)
                    if m2:
                        d2 = bytes(b ^ k2[i % 4] for i, b in enumerate(d2))
                    msg += d2
                    fin = f2
                return msg.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            if self.sock:
                self.sock.sendall(encode_frame(b"", 0x8))
                self.sock.close()
        except OSError:
            pass
        finally:
            self.sock = None


class Session:
    """一个页面的 CDP 会话（一问一答）。"""

    def __init__(self, port: int = 9222, ws_url: str = "", timeout: float = 8.0,
                 match: str = "") -> None:
        self.port = port
        self.timeout = timeout
        self._id = 0
        self.ws = None
        if not ws_url:
            ws_url = self._pick_ws_url(match)
        if not ws_url:
            raise CDPError("没有可用的页面 WebSocket（端口 %d%s）"
                           % (port, "，匹配 %r" % match if match else ""))
        self.ws = WSClient(ws_url, timeout).connect()

    def _pick_ws_url(self, match: str = "") -> str:
        """按 URL 匹配页面。

        为什么必须匹配：一个调试端口上常同时开着多个页面（看板、文档、DeepSeek）。
        只取第一个 page 会连错——实测就发生过：连到了 8772 看板页，
        于是「找不到输入框」。
        """
        try:
            targets = list_targets(self.port, self.timeout)
        except Exception:  # noqa: BLE001 - Chrome 未开时不要抛 URLError
            return ""
        pages = [t for t in targets
                 if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
        if match:
            for t in pages:
                if match in (t.get("url") or ""):
                    return t["webSocketDebuggerUrl"]
            return ""            # 指定了目标却找不到 → 明确失败，不连错页面
        return pages[0]["webSocketDebuggerUrl"] if pages else ""

    def call(self, method: str, params: dict | None = None, timeout: float = 0) -> dict:
        timeout = timeout or self.timeout
        self._id += 1
        mid = self._id
        self.ws.send_text(json.dumps({"id": mid, "method": method,
                                      "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self.ws.recv_text(timeout=max(0.1, deadline - time.time()))
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == mid:
                if "error" in msg:
                    raise CDPError(str(msg["error"]))
                return msg
        raise CDPError("CDP 调用超时：%s" % method)

    def _input_value(self) -> str:
        """当前输入框里还留着什么（用来判断「到底发出去没有」）。"""
        try:
            return str(self.eval(
                "(()=>{const a=document.querySelector('textarea');"
                "if(a)return String(a.value||'');"
                "const c=document.querySelector('[contenteditable=\"true\"]');"
                "return c?String(c.innerText||''):''})()") or "")
        except CDPError:
            return ""

    def _send_button_pos(self):
        """找输入框附近的「发送」按钮中心坐标。

        2026-11-09 实测：DeepSeek 把发送按钮换成了
        `div.ds-button--primary.ds-button--circle`（整页 0 个 <button>），
        键盘监听同时失效。此时只有真实鼠标点击能发消息。
        """
        js = r"""(()=>{
          const ta=document.querySelector('textarea') ||
                   document.querySelector('[contenteditable="true"]');
          if(!ta) return null;
          let p=ta.parentElement, best=null;
          for(let i=0;i<7&&p;i++,p=p.parentElement){
            const bs=p.querySelectorAll('div[class*="ds-button--primary"],'+
              'div[class*="ds-button--filled"],button[type=submit],[role=button]');
            for(const b of bs){
              const r=b.getBoundingClientRect();
              if(r.width<20||r.height<20) continue;
              const c=String(b.className||'');
              const score=(c.includes('circle')?2:0)+(c.includes('primary')?1:0)+
                          (b.getAttribute('type')==='submit'?2:0);
              if(!best||score>best.score)
                best={x:r.x+r.width/2,y:r.y+r.height/2,score:score,cls:c.slice(0,70)};
            }
            if(best) break;
          }
          return best;
        })()"""
        try:
            return self.eval(js)
        except CDPError:
            return None

    def press_enter(self, selector: str = "", expect: str = "") -> str:
        """发送消息（三种姿势依次兜底，以「输入框是否清空」为唯一事实判据）。

        为什么要三套（2026-11-09 补第三套，别删）：
          · `Input.dispatchKeyEvent` 在 DeepSeek 上**完全无效**——
            textarea 收到后既不清空也不发送，长 prompt 会原地躺着。
          · 页面内合成的 `KeyboardEvent('keydown')` 曾能触发 onKeyDown，
            但站点把发送改成 div.ds-button 后，键盘监听也失效了：
            **消息留在输入框、页面没有新消息、上层白等 150 秒**。
          · 所以键盘之后检查输入框；仍留着原文就真实点击发送按钮。

        expect 传入本次要发的原文：只有输入框里还是这段话时才补点，
        避免键盘其实已发出、但站点不清空输入框的场景下重复发送。
        返回 'ok' / 'clicked'（靠点击发出）/ 'stuck'（仍没发出）/ 'no-el'。
        """
        js = """(() => {
  const el = %s || document.activeElement;
  if (!el || !el.dispatchEvent) return 'no-el';
  const mk = (type) => new KeyboardEvent(type, {key: 'Enter', code: 'Enter',
    keyCode: 13, which: 13, bubbles: true, cancelable: true});
  el.dispatchEvent(mk('keydown'));
  el.dispatchEvent(mk('keypress'));
  el.dispatchEvent(mk('keyup'));
  return 'ok';
})()""" % (selector or "null")
        try:
            got = self.eval(js)
        except CDPError:
            got = "no-el"
        # 兜底：真实按键。已经发出去的站点此时输入框为空，空 Enter 不会重复发送。
        down = {"type": "keyDown", "key": "Enter", "code": "Enter",
                "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                "text": "\r", "unmodifiedText": "\r"}
        up = {"type": "keyUp", "key": "Enter", "code": "Enter",
              "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13}
        self.call("Input.dispatchKeyEvent", down)
        self.call("Input.dispatchKeyEvent", up)
        if got == "no-el":
            return "no-el"

        still = self._input_value().strip()
        # 已经清空 = 真发出去了；没清空且不是本次原文 = 别乱点（可能是用户手打的字）
        if not still:
            return "ok"
        # 没给 expect 的旧调用方保持原行为（只试键盘、不擅自点按钮）：
        # 有些站点发完不清空输入框，贸然补点会造成重复发送。
        if not expect or expect.strip() not in still:
            return "ok"
        pos = self._send_button_pos()
        if not pos:
            return "stuck"
        self.click_at(pos["x"], pos["y"])
        time.sleep(0.5)
        if not self._input_value().strip():
            return "clicked"
        return "stuck"

    def eval(self, expression: str, timeout: float = 0):
        msg = self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        }, timeout)
        return msg.get("result", {}).get("result", {}).get("value")

    # ── 会话级动作（新建/打开会话、点按钮都要用）────────────────

    def navigate(self, url: str, wait_text: str = "", timeout: float = 20.0) -> bool:
        """导航到 URL 并等页面就绪。

        为什么不能只用 Page.navigate 的返回：它返回时页面通常还在加载，
        立刻 eval 会拿到旧 DOM 甚至报「执行上下文不存在」。
        这里轮询 readyState（可选再等某个文本出现），导航期间上下文短暂消失要容忍。
        """
        self.call("Page.navigate", {"url": url})
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.eval("document.readyState") != "complete":
                    time.sleep(0.3)
                    continue
                if wait_text:
                    got = self.eval("(document.body && document.body.innerText || '')"
                                    ".includes(%s)" % json.dumps(wait_text))
                    if not got:
                        time.sleep(0.4)
                        continue
                return True
            except CDPError:
                time.sleep(0.3)      # 导航中执行上下文会被销毁，属正常
        return False

    def click_at(self, x: float, y: float) -> None:
        """在视口坐标做一次真实点击。

        为什么不用 element.click()：真实站点里大量交互挂在
        mouseover/mousedown 上（菜单展开、hover 才显示的按钮）。
        JS 的 click() 会跳过这些，导致"点了但没反应"。
        """
        base = {"x": int(x), "y": int(y), "button": "left", "clickCount": 1}
        self.call("Input.dispatchMouseEvent", dict(base, type="mouseMoved"))
        time.sleep(0.12)
        self.call("Input.dispatchMouseEvent", dict(base, type="mousePressed"))
        self.call("Input.dispatchMouseEvent", dict(base, type="mouseReleased"))

    def wait_js(self, expression: str, timeout: float = 10.0,
                interval: float = 0.3) -> bool:
        """轮询 JS 条件直到为真（用于等异步渲染）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.eval(expression):
                    return True
            except CDPError:
                pass
            time.sleep(interval)
        return False

    def close(self) -> None:
        if self.ws:
            self.ws.close()
            self.ws = None


def selfcheck() -> int:
    print("=" * 72)
    print("CDP 自检：帧编解码 + 无 Chrome 时优雅失败")
    print("=" * 72)
    results = []

    def check(ok, name, detail=""):
        results.append(ok)
        print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                               ("  — " + detail) if detail else ""))

    # 帧编解码往返
    payload = "你好 CDP".encode("utf-8")
    frame = encode_frame(payload, 0x1)
    fin, op, data, used = decode_frame(frame)
    check(fin and op == 0x1 and data == payload and used == len(frame),
          "文本帧编码/解码往返一致")

    # 大帧（>125 字节）走 16 位长度
    big = ("x" * 500).encode("utf-8")
    fin2, op2, data2, used2 = decode_frame(encode_frame(big))
    check(fin2 and op2 == 0x1 and data2 == big and used2 == len(encode_frame(big)),
          "大帧（>125 字节）长度字段正确")

    # 端口探测必须可调用且返回布尔（不依赖本机是否真开了 Chrome）
    probe = port_open(9222, timeout=0.3)
    check(isinstance(probe, bool), "端口探测可调用（不崩溃）", "open=%s" % probe)

    # 用必然关闭的端口 9 验证「连不上时明确报错」
    try:
        Session(9, timeout=0.5)
        check(False, "连不上时构造 Session 应抛 CDPError")
    except CDPError:
        check(True, "连不上时构造 Session 明确报错（不静默）")

    bad = results.count(False)
    print("\n通过 %d 项，失败 %d 项" % (len(results) - bad, bad))
    return 0 if bad == 0 else 1
