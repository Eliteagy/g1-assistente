"""
Remote door for the iPhone (Siri Shortcut) and other devices on the tailnet.

- Listens ONLY on this PC's Tailscale IP (100.x), never on 0.0.0.0 or the LAN.
- Every request needs the token in config/remote_token.txt
  (header "Authorization: Bearer <token>").
- POST /ask {"text": "..."} sends the text to G1 as if typed, waits for the
  spoken answer and returns {"reply": "..."}.
- GET / serves a small phone page (type, send, hear the answer).
- GET /screen?w=1200 returns a JPEG of the PC's main screen; POST /input
  {"t": "click|dbl|right|scroll|type|key", "x": 0..1, "y": 0..1, ...} drives the
  mouse and keyboard. Both need the token; G1 logs when a viewing session starts.
"""
from __future__ import annotations

import hmac
import json
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

G1_DIR = Path(__file__).resolve().parent.parent
TOKEN_FILE = G1_DIR / "config" / "remote_token.txt"
PAGE = Path(__file__).resolve().parent / "phone.html"
PORT = 47821
MAX_BODY = 8 * 1024
FIRST_WAIT = 45.0   # seconds to wait for the first words of the answer
QUIET = 3.0         # answer is done after this much silence


def load_token() -> str:
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    if TOKEN_FILE.exists():
        tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if len(tok) >= 24:
            return tok
    tok = secrets.token_urlsafe(24)
    TOKEN_FILE.write_text(tok, encoding="utf-8")
    return tok


def tailscale_ip() -> str | None:
    try:
        out = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True,
                             timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        ip = out.stdout.strip().splitlines()[0].strip() if out.stdout.strip() else ""
        return ip if ip.startswith("100.") else None
    except Exception:
        return None



def _grab_jpeg(width: int) -> bytes:
    import io as _io
    import mss
    from PIL import Image
    with mss.mss() as sct:
        mon = sct.monitors[1]
        shot = sct.grab(mon)
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    width = max(320, min(2560, int(width or 1200)))
    if img.width > width:
        img = img.resize((width, round(img.height * width / img.width)), Image.BILINEAR)
    buf = _io.BytesIO()
    img.save(buf, "JPEG", quality=62)
    return buf.getvalue()


def _stream(wfile, width: int, alive) -> None:
    """MJPEG: push a frame whenever the screen changes (~15 fps max)."""
    import hashlib
    import io as _io
    import mss
    from PIL import Image
    width = max(320, min(2560, int(width or 1280)))
    last = b""
    with mss.mss() as sct:
        mon = sct.monitors[1]
        while alive():
            t0 = time.monotonic()
            shot = sct.grab(mon)
            raw = shot.bgra
            h = hashlib.blake2b(raw[::997], digest_size=8).digest()  # cheap change check
            if h != last:
                last = h
                img = Image.frombytes("RGB", shot.size, raw, "raw", "BGRX")
                if img.width > width:
                    img = img.resize((width, round(img.height * width / img.width)), Image.BILINEAR)
                buf = _io.BytesIO()
                img.save(buf, "JPEG", quality=58)
                jpg = buf.getvalue()
                wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                            + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                wfile.flush()
            time.sleep(max(0.0, 1 / 15 - (time.monotonic() - t0)))


_KEYS = {"enter", "esc", "tab", "backspace", "delete", "up", "down", "left", "right",
         "home", "end", "pageup", "pagedown", "space", "win", "alt", "ctrl", "shift", "f5"}


def _do_input(ev: dict) -> str:
    import mss
    import pyautogui
    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0
    with mss.mss() as sct:
        mon = sct.monitors[1]
    def at():
        x = mon["left"] + max(0.0, min(1.0, float(ev.get("x", 0)))) * mon["width"]
        y = mon["top"] + max(0.0, min(1.0, float(ev.get("y", 0)))) * mon["height"]
        return int(x), int(y)
    t = str(ev.get("t", ""))
    if t in ("click", "dbl", "right", "move"):
        x, y = at()
        if t == "move":
            pyautogui.moveTo(x, y)
        else:
            pyautogui.click(x, y, clicks=2 if t == "dbl" else 1, button="right" if t == "right" else "left")
    elif t == "scroll":
        x, y = at()
        pyautogui.moveTo(x, y)
        pyautogui.scroll(int(max(-30, min(30, float(ev.get("dy", 0))))) * 120)
    elif t == "type":
        pyautogui.write(str(ev.get("text", ""))[:500], interval=0.01)
    elif t == "key":
        keys = [k for k in str(ev.get("key", "")).lower().split("+") if k in _KEYS or len(k) == 1]
        if keys:
            pyautogui.hotkey(*keys)
    else:
        return "unknown"
    return "ok"


class RemoteDoor:
    def __init__(self, ui):
        self.ui = ui
        self.token = load_token()
        self._busy = threading.Lock()
        self._lines: list[str] = []
        self._last = 0.0
        self._listening = False
        self._last_view = 0.0

    # called by WebUI.write_log for every log line
    def on_log(self, text: str):
        if not self._listening:
            return
        prefix = f"{self.ui.assistant_name}:"
        if text.startswith(prefix):
            self._lines.append(text[len(prefix):].strip())
            self._last = time.monotonic()

    def ask(self, text: str) -> str:
        cb = getattr(self.ui, "on_text_command", None)
        if not cb:
            return "O G1 ainda está a arrancar."
        with self._busy:
            self._lines, self._last, self._listening = [], 0.0, True
            try:
                cb(text)
                start = time.monotonic()
                while True:
                    time.sleep(0.2)
                    now = time.monotonic()
                    if not self._lines and now - start > FIRST_WAIT:
                        return "Não tive resposta a tempo."
                    if self._lines and now - self._last > QUIET:
                        return " ".join(self._lines)
            finally:
                self._listening = False

    def start(self):
        host = tailscale_ip()
        if not host:
            print("[Remote] Tailscale IP not found: iPhone door is off.")
            return
        door = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code, obj):
                self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

            def _authed(self) -> bool:
                h = self.headers.get("Authorization", "")
                tok = h[7:] if h.startswith("Bearer ") else ""
                return bool(tok) and hmac.compare_digest(tok, door.token)

            def do_GET(self):
                if self.path in ("/", "/index.html"):
                    self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                elif self.path.startswith("/stream"):
                    from urllib.parse import urlparse, parse_qs
                    q = parse_qs(urlparse(self.path).query)
                    k = (q.get("k") or [""])[0]   # <img> cannot send headers
                    if not (k and hmac.compare_digest(k, door.token)):
                        time.sleep(1.0)
                        return self._json(401, {"error": "token"})
                    door.ui.write_log("SYS: iPhone está a ver o ecrã do PC.")
                    self.send_response(200)
                    self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    try:
                        _stream(self.wfile, int((q.get("w") or ["1280"])[0]), lambda: True)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                        pass
                elif self.path.startswith("/screen"):
                    if not self._authed():
                        time.sleep(1.0)
                        return self._json(401, {"error": "token"})
                    from urllib.parse import urlparse, parse_qs
                    q = parse_qs(urlparse(self.path).query)
                    now = time.monotonic()
                    if now - door._last_view > 30:
                        door.ui.write_log("SYS: iPhone está a ver o ecrã do PC.")
                    door._last_view = now
                    try:
                        self._send(200, _grab_jpeg(int((q.get("w") or ["1200"])[0])), "image/jpeg")
                    except Exception as e:
                        self._json(500, {"error": str(e)})
                elif self.path == "/ping":
                    self._json(200 if self._authed() else 401, {"ok": self._authed()})
                else:
                    self._json(404, {"error": "not found"})

            def do_POST(self):
                if self.path == "/input":
                    if not self._authed():
                        time.sleep(1.0)
                        return self._json(401, {"error": "token"})
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0 or n > MAX_BODY:
                        return self._json(413, {"error": "size"})
                    try:
                        ev = json.loads(self.rfile.read(n).decode("utf-8", "replace"))
                        return self._json(200, {"r": _do_input(ev)})
                    except Exception as e:
                        return self._json(400, {"error": str(e)})
                if self.path != "/ask":
                    return self._json(404, {"error": "not found"})
                if not self._authed():
                    time.sleep(1.0)  # slow down guessing
                    return self._json(401, {"error": "token"})
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_BODY:
                    return self._json(413, {"error": "size"})
                raw = self.rfile.read(n).decode("utf-8", "replace")
                try:
                    text = str(json.loads(raw).get("text", "")).strip()
                except Exception:
                    text = raw.strip()  # Shortcuts may send plain text
                if not text:
                    return self._json(400, {"error": "empty"})
                self._json(200, {"reply": door.ask(text[:2000])})

        try:
            srv = ThreadingHTTPServer((host, PORT), H)
        except OSError as e:
            print(f"[Remote] could not open {host}:{PORT}: {e}")
            return
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        print(f"[Remote] iPhone door on http://{host}:{PORT}")
