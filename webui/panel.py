"""
G1 side panels for the transform mode.

A panel is a real window that G1 places over its own full-screen HUD and frames
in blue:
  - "page": Brave in --app mode (own profile, CDP on 127.0.0.1:9334), on the
    left or right half of the screen.
  - "dashboard": the Elite Ecosystem Electron app (CDP on 127.0.0.1:9333),
    filling the screen except a strip where the hologram stays visible.

G1 drives the page through Playwright connect_over_cdp. Playwright's sync API
must stay on one thread, so every browser call runs on a single worker thread.
Debug ports listen on loopback only.
"""
from __future__ import annotations

import ctypes
import os
import queue
import socket
import subprocess
import threading
import time
from ctypes import wintypes as wt
from pathlib import Path

G1_DIR = Path(__file__).resolve().parent.parent
BRAVE = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
ECO_DIR = Path(os.environ.get("G1_DASHBOARD_DIR") or (Path(os.path.expanduser("~")) / "Documents" / "apps e wb sites ai" / "adscaleai" / "app"))
ECO_EXE = ECO_DIR / "node_modules" / "electron" / "dist" / "electron.exe"
PAGE_PORT, ECO_PORT = 9334, 9333

u32 = ctypes.windll.user32
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_SHOWWINDOW = 0x0040


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _screen() -> tuple[int, int]:
    return u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)


def _windows_of(pids: set[int], title_part: str = "") -> list[int]:
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        if not u32.IsWindowVisible(h):
            return True
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        n = u32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(h, buf, n + 1)
        if (not pids or pid.value in pids) and n and (not title_part or title_part.lower() in buf.value.lower()):
            found.append(h)
        return True

    u32.EnumWindows(cb, 0)
    return found


def _child_pids(root: int) -> set[int]:
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"Get-CimInstance Win32_Process | ? {{$_.ParentProcessId -eq {root} -or $_.ProcessId -eq {root}}} | % ProcessId"],
            capture_output=True, text=True, timeout=10, creationflags=0x08000000).stdout
        return {int(x) for x in out.split() if x.isdigit()}
    except Exception:
        return {root}


def _place(hwnd: int, rect: tuple[int, int, int, int], top: bool = True):
    x, y, w, h = rect
    if hwnd in _saved_styles and _g1_hwnd():
        top = False           # owned by G1: stays above it without covering other apps
    u32.ShowWindow(hwnd, 9)  # SW_RESTORE
    u32.SetWindowPos(hwnd, HWND_TOPMOST if top else HWND_NOTOPMOST, x, y, w, h, SWP_SHOWWINDOW)
    u32.SetForegroundWindow(hwnd)


# ── "inside G1": borderless, no taskbar button, owned by the G1 window ─────────
GWL_STYLE, GWL_EXSTYLE, GWL_HWNDPARENT = -16, -20, -8
WS_CAPTION, WS_THICKFRAME = 0x00C00000, 0x00040000
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x00000080, 0x00040000
_saved_styles: dict[int, tuple[int, int]] = {}


def _g1_hwnd() -> int:
    hs = _windows_of({os.getpid()}, "G1")
    return hs[0] if hs else 0


def _embed(hwnd: int) -> None:
    """Make an outside window look like part of G1: strip its frame, drop it
    from the taskbar and let the G1 window own it (it stays just above G1)."""
    try:
        u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
        st, ex = u32.GetWindowLongPtrW(hwnd, GWL_STYLE), u32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        _saved_styles.setdefault(hwnd, (st, ex))
        u32.ShowWindow(hwnd, 0)   # the taskbar only notices EX-style changes on a hidden window
        u32.SetWindowLongPtrW(hwnd, GWL_STYLE, st & ~(WS_CAPTION | WS_THICKFRAME))
        u32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        owner = _g1_hwnd()
        if owner:
            u32.SetWindowLongPtrW(hwnd, GWL_HWNDPARENT, owner)
        u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)  # FRAMECHANGED
    except Exception as e:
        print(f"[Panel] embed failed: {e}")


def _unembed(hwnd: int) -> None:
    saved = _saved_styles.pop(hwnd, None)
    if not saved:
        return
    try:
        u32.ShowWindow(hwnd, 0)
        u32.SetWindowLongPtrW(hwnd, GWL_HWNDPARENT, 0)
        u32.SetWindowLongPtrW(hwnd, GWL_STYLE, saved[0])
        u32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, saved[1])
        u32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0020 | 0x0040)
    except Exception as e:
        print(f"[Panel] unembed failed: {e}")


def current_rect():
    """Screen rect of the panel the hands should drive: dashboard first, else page."""
    for k in ("dashboard", "page"):
        st = _state.get(k)
        if st and st.get("rect"):
            return st["rect"]
    return None


class _Worker:
    """One thread that owns Playwright and the CDP connections."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.pw = None
        self.browsers: dict[int, object] = {}
        threading.Thread(target=self._loop, daemon=True, name="g1-panel").start()

    def _loop(self):
        while True:
            fn, box, ev = self.q.get()
            try:
                box["r"] = fn()
            except Exception as e:  # report, never crash the worker
                box["e"] = e
            ev.set()

    def run(self, fn, timeout: float = 45):
        box, ev = {}, threading.Event()
        self.q.put((fn, box, ev))
        if not ev.wait(timeout):
            raise TimeoutError("o painel demorou demasiado")
        if "e" in box:
            raise box["e"]
        return box.get("r")

    def page(self, port: int):
        """Return the active page of the browser on this debug port (worker thread only)."""
        if self.pw is None:
            from playwright.sync_api import sync_playwright
            self.pw = sync_playwright().start()
        b = self.browsers.get(port)
        if b is None or not b.is_connected():
            b = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            self.browsers[port] = b
        pages = [p for c in b.contexts for p in c.pages if not p.url.startswith("devtools://")]
        if not pages:
            pages = [b.contexts[0].new_page()]
        return pages[-1]


_worker = _Worker()
_state = {"page": None, "dashboard": None}  # {"proc", "hwnd", "rect", "side"}
_ui = None


def bind_ui(ui):
    global _ui
    _ui = ui


def _frame(rect, label, full=False):
    if _ui is not None and hasattr(_ui, "show_panel"):
        _ui.show_panel(rect, label, full)


def _norm_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return "https://www.google.com"
    if " " in url or "." not in url:
        from urllib.parse import quote_plus
        return "https://www.google.com/search?q=" + quote_plus(url)
    return url if url.startswith(("http://", "https://")) else "https://" + url


def open_page(url: str, side: str = "right") -> str:
    side = "left" if str(side).lower().startswith(("l", "esq")) else "right"
    url = _norm_url(url)
    sw, sh = _screen()
    m = 28
    w = int(sw * 0.5) - m * 2
    rect = (m if side == "left" else sw - w - m, 84, w, sh - 84 - 120)
    st = _state["page"]
    if st and _port_open(PAGE_PORT):
        _worker.run(lambda: _worker.page(PAGE_PORT).goto(url, wait_until="domcontentloaded"))
        st["rect"], st["side"] = rect, side
        _place(st["hwnd"], rect)
    else:
        if not Path(BRAVE).exists():
            return "Não encontrei o Brave."
        prof = G1_DIR / ".panel_profile"
        prof.mkdir(exist_ok=True)
        proc = subprocess.Popen([
            BRAVE, f"--app={url}", f"--user-data-dir={prof}",
            f"--remote-debugging-port={PAGE_PORT}", "--remote-debugging-address=127.0.0.1",
            "--no-first-run", "--no-default-browser-check",
            f"--window-position={rect[0]},{rect[1]}", f"--window-size={rect[2]},{rect[3]}"])
        hwnd = 0
        for _ in range(60):
            time.sleep(0.25)
            hs = _windows_of(_child_pids(proc.pid))
            if hs:
                hwnd = hs[0]
                break
        if not hwnd:
            return "O Brave abriu, mas não encontrei a janela."
        _state["page"] = {"proc": proc, "hwnd": hwnd, "rect": rect, "side": side}
        _embed(hwnd)
        _place(hwnd, rect)
    _frame(rect, _label(url))
    return f"Abri {_label(url)} à {'esquerda' if side == 'left' else 'direita'}."


def _label(url: str) -> str:
    from urllib.parse import urlparse
    host = urlparse(url).netloc.replace("www.", "")
    return host or url[:30]


def open_dashboard(screen: str = "") -> str:
    """Bring the Elite Ecosystem in, framed; screen='crm' goes straight to the CRM."""
    sw, sh = _screen()
    rect = (28, 84, int(sw * 0.78) - 28, sh - 84 - 120)
    hs = _windows_of(set(), "Elite Ecosystem")
    note = ""
    if not hs:
        if not ECO_EXE.exists():
            return "Não encontrei a Elite Ecosystem."
        subprocess.Popen([str(ECO_EXE), str(ECO_DIR), f"--remote-debugging-port={ECO_PORT}",
                          "--remote-debugging-address=127.0.0.1"], cwd=str(ECO_DIR))
        for _ in range(120):
            time.sleep(0.5)
            hs = _windows_of(set(), "Elite Ecosystem")
            if hs:
                break
        if not hs:
            return "A Ecosystem está a arrancar. Pede outra vez daqui a pouco."
        time.sleep(1.5)
    elif not _port_open(ECO_PORT):
        note = " Está aberta sem controlo: fecha-a e diz outra vez 'abre a dashboard' para eu a poder comandar."
    hwnd = hs[0]
    _state["dashboard"] = {"hwnd": hwnd, "rect": rect}
    _embed(hwnd)
    _place(hwnd, rect)
    if screen and _port_open(ECO_PORT):
        try:
            go_screen(screen)
        except Exception as e:
            note += f" (não consegui ir a {screen}: {e})"
    label = "Elite CRM" if screen == "crm" else "Elite Ecosystem"
    _frame(rect, label, full=True)
    return f"{label} aberta.{note}"


# Sidebar labels in the Ecosystem (pt-PT UI) for the screens G1 knows.
_SCREENS = {
    "crm": ["Agência", "CRM"], "agencia": ["Agência"], "chamadas": ["Agência", "Chamadas"],
    "reunioes": ["Agência", "Reuniões"], "inbox": ["Agência", "Inbox"], "semana": ["Agência", "Semana"],
    "ias": ["IAs"], "anuncios": ["Anúncios"], "conteudo": ["Conteúdo"], "automacoes": ["Automações"],
}


def go_screen(name: str) -> str:
    path = _SCREENS.get(name.lower().strip())
    if not path:
        return f"Não conheço o ecrã '{name}'."

    def _go():
        p = _worker.page(ECO_PORT)
        for label in path:
            p.get_by_text(label, exact=True).first.click(timeout=5000)
            p.wait_for_timeout(350)
        return True

    _worker.run(_go)
    return f"Fui a {' → '.join(path)}."


def _active_port() -> int:
    if _state["page"] and _port_open(PAGE_PORT):
        return PAGE_PORT
    if _state["dashboard"] and _port_open(ECO_PORT):
        return ECO_PORT
    raise RuntimeError("Não há nenhum painel aberto que eu consiga controlar.")


def act(op: str, target: str = "", text: str = "", target_panel: str = "") -> str:
    """Do something inside the open panel: click, type, press, scroll, read, back."""
    port = {"page": PAGE_PORT, "dashboard": ECO_PORT}.get(target_panel) or _active_port()
    op = op.lower()

    def _do():
        p = _worker.page(port)
        if op == "click":
            loc = p.get_by_role("button", name=target).or_(p.get_by_role("link", name=target)).or_(p.get_by_text(target))
            loc.first.click(timeout=6000)
            return f"Cliquei em '{target}'."
        if op == "type":
            if target:
                box = p.get_by_placeholder(target).or_(p.get_by_label(target)).or_(p.get_by_role("searchbox")).or_(p.get_by_role("textbox"))
                box.first.fill(text, timeout=6000)
            else:
                p.keyboard.type(text, delay=15)
            return "Escrevi."
        if op == "press":
            p.keyboard.press(text or target or "Enter")
            return f"Carreguei em {text or target or 'Enter'}."
        if op == "scroll":
            p.mouse.wheel(0, -700 if target.lower().startswith(("up", "cima")) else 700)
            return "Fiz scroll."
        if op == "back":
            p.go_back()
            return "Voltei atrás."
        if op == "read":
            t = p.inner_text("body", timeout=6000)
            return " ".join(t.split())[:3000]
        if op == "goto":
            p.goto(_norm_url(target or text), wait_until="domcontentloaded")
            return "Abri."
        return f"Não sei fazer '{op}'."

    return _worker.run(_do)


def close(which: str = "page") -> str:
    st = _state.get(which)
    if not st:
        return "Não há painel aberto."
    if which == "page":
        try:
            st["proc"].terminate()
        except Exception:
            pass
    else:
        _unembed(st["hwnd"])
        try:
            u32.SetWindowPos(st["hwnd"], HWND_NOTOPMOST, 0, 0, 0, 0, 0x0001 | 0x0002)
        except Exception:
            pass
    _state[which] = None
    other = _state["dashboard"] if which == "page" else _state["page"]
    if other:
        _frame(other["rect"], "", full=which == "page")
    else:
        _frame(None, "")
    return "Painel fechado."


def close_all():
    for k in ("page", "dashboard"):
        if _state.get(k):
            close(k)
