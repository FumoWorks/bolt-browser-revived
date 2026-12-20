#!/usr/bin/env python3
"""
Persistent Interactive Headless Edge Controller (Chrome DevTools Protocol)
for Bolt Browser 2.52 Desktop PC Mode.
Uses pure Python stdlib (minimal RFC 6455 WebSocket client) — zero pip deps!
"""
import base64
import hashlib
import io
import json
import os
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from PIL import Image

EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/snap/bin/chromium",
]

CDP_PORT = 9225


def find_browser() -> str | None:
    for p in EDGE_PATHS:
        if os.path.isfile(p):
            return p
    return None


class MiniWS:
    """Minimal synchronous RFC 6455 client for local Chrome DevTools Protocol."""

    def __init__(self, ws_url: str):
        # ws://127.0.0.1:9223/devtools/page/...
        rest = ws_url.split("ws://", 1)[1]
        host_port, path = rest.split("/", 1)
        path = "/" + path
        host, port_s = host_port.split(":")
        self.sock = socket.create_connection((host, int(port_s)), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        self._id = 0

    def _recv_exact(self, n: int) -> bytes:
        out = bytearray()
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise EOFError("WS closed")
            out.extend(chunk)
        return bytes(out)

    def send_text(self, text: str):
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        hdr = bytearray([0x81])
        n = len(payload)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr.extend(struct.pack(">H", n))
        else:
            hdr.append(0x80 | 127)
            hdr.extend(struct.pack(">Q", n))
        hdr.extend(mask)
        masked = bytes(payload[i] ^ mask[i & 3] for i in range(n))
        self.sock.sendall(bytes(hdr) + masked)

    def recv_text(self) -> str:
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                (length,) = struct.unpack(">H", self._recv_exact(2))
            elif length == 127:
                (length,) = struct.unpack(">Q", self._recv_exact(8))
            data = self._recv_exact(length)
            if opcode == 1:  # text
                return data.decode("utf-8", errors="replace")
            elif opcode == 8:  # close
                raise EOFError("WS closed by peer")
            elif opcode == 9:  # ping -> pong
                self.sock.sendall(bytes([0x8A, 0x80, 0, 0, 0, 0]))

    def cdp(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        cid = self._id
        msg = {"id": cid, "method": method}
        if params:
            msg["params"] = params
        self.send_text(json.dumps(msg))
        while True:
            raw = self.recv_text()
            obj = json.loads(raw)
            if obj.get("id") == cid:
                return obj.get("result", {})

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


class DesktopBrowser:
    """Manages one persistent headless Edge instance with interactive CDP control."""

    def __init__(self, width: int = 800, height: int = 1200):
        self.width = width
        self.height = height
        self.proc: subprocess.Popen | None = None
        self.ws: MiniWS | None = None
        self.lock = threading.Lock()
        self.user_data_dir = os.path.join(tempfile.gettempdir(), "bolt_edge_profile")

    def _ensure_started(self):
        if self.ws is not None:
            try:
                self.ws.cdp("Runtime.evaluate", {"expression": "1+1"})
                return
            except Exception:
                self.ws.close()
                self.ws = None

        browser = find_browser()
        if not browser:
            raise RuntimeError("No Edge/Chrome browser installed")

        # Check if CDP port already alive
        ws_url = self._get_page_ws_url()
        if not ws_url:
            os.makedirs(self.user_data_dir, exist_ok=True)
            cmd = [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--mute-audio",
                "--no-first-run",
                "--no-default-browser-check",
                "--hide-scrollbars",
                f"--remote-debugging-port={CDP_PORT}",
                f"--user-data-dir={self.user_data_dir}",
                f"--window-size={self.width},{self.height}",
            ]
            if os.name != "nt":
                cmd.extend(["--no-sandbox", "--disable-dev-shm-usage"])
            cmd.append("about:blank")
            self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(30):
                time.sleep(0.25)
                ws_url = self._get_page_ws_url()
                if ws_url:
                    break
        if not ws_url:
            raise RuntimeError("Could not connect to Edge CDP")

        self.ws = MiniWS(ws_url)
        self.ws.cdp("Page.enable")
        self.ws.cdp("Emulation.setDeviceMetricsOverride", {
            "width": self.width,
            "height": self.height,
            "deviceScaleFactor": 1,
            "mobile": False,
        })

    def _get_page_ws_url(self) -> str | None:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/list", timeout=1) as r:
                tabs = json.loads(r.read().decode("utf-8"))
            for t in tabs:
                if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                    return t["webSocketDebuggerUrl"]
        except Exception:
            return None
        return None

    def _capture_state(self) -> tuple[str, str, Image.Image, list[dict], list[dict]]:
        """Return (current_url, title, PIL Image, inputs_list, videos_list)."""
        meta_js = """(() => {
            const inputs = [];
            document.querySelectorAll('input, textarea').forEach((el, i) => {
                const t = (el.type || 'text').toLowerCase();
                if (['hidden','submit','button','checkbox','radio','file','image'].includes(t)) return;
                const r = el.getBoundingClientRect();
                if (r.width < 12 || r.height < 10 || r.bottom < 0 || r.top > 1200) return;
                inputs.push({x: r.left, y: r.top, w: r.width, h: r.height, val: el.value || '', type: t});
            });
            const videos = [];
            document.querySelectorAll('video').forEach((v) => {
                try { v.muted = true; v.pause(); } catch(e) {}
                const r = v.getBoundingClientRect();
                let src = v.currentSrc || v.src || (v.querySelector('source') ? v.querySelector('source').src : '');
                if (!src || src.startsWith('blob:')) {
                    src = location.href;
                }
                if (src && r.width >= 30 && r.height >= 30 && r.top < 1200) {
                    videos.push({x: r.left, y: r.top, w: r.width, h: r.height, src: src});
                }
            });
            return JSON.stringify({url: location.href, title: document.title || location.href, inputs, videos});
        })()"""
        ev = self.ws.cdp("Runtime.evaluate", {"expression": meta_js, "returnByValue": True})
        raw_meta = ev.get("result", {}).get("value", "{}")
        meta = json.loads(raw_meta) if isinstance(raw_meta, str) else {}

        shot = self.ws.cdp("Page.captureScreenshot", {"format": "jpeg", "quality": 78})
        img_bytes = base64.b64decode(shot["data"])
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        return (
            meta.get("url", ""),
            meta.get("title", ""),
            im,
            meta.get("inputs", []),
            meta.get("videos", []),
        )

    def navigate(self, url: str) -> tuple[str, str, Image.Image, list[dict], list[dict]]:
        with self.lock:
            self._ensure_started()
            self.ws.cdp("Page.navigate", {"url": url})
            time.sleep(2.0)
            return self._capture_state()

    def click(self, x: float, y: float) -> tuple[str, str, Image.Image, list[dict], list[dict]]:
        with self.lock:
            self._ensure_started()
            self.ws.cdp("Input.dispatchMouseEvent", {
                "type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1
            })
            self.ws.cdp("Input.dispatchMouseEvent", {
                "type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1
            })
            time.sleep(1.5)
            return self._capture_state()

    def fill_input(self, x: float, y: float, text: str) -> tuple[str, str, Image.Image, list[dict], list[dict]]:
        with self.lock:
            self._ensure_started()
            # Focus element at (x, y) and set its value cleanly
            js = f"""(() => {{
                const el = document.elementFromPoint({x}, {y});
                if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA')) {{
                    el.focus();
                    el.value = {json.dumps(text)};
                    el.dispatchEvent(new Event('input', {{bubbles: true}}));
                    el.dispatchEvent(new Event('change', {{bubbles: true}}));
                    return true;
                }}
                return false;
            }})()"""
            self.ws.cdp("Runtime.evaluate", {"expression": js})
            time.sleep(0.4)
            return self._capture_state()


DESKTOP_BROWSER = DesktopBrowser(width=800, height=1200)

if __name__ == "__main__":
    u, t, im, ins, vids = DESKTOP_BROWSER.navigate("http://example.com")
    print(f"CDP OK! url={u} title={t!r} size={im.size} inputs={len(ins)} videos={len(vids)}")
