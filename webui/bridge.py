"""
G1 web interface: a drop-in replacement for the PyQt JarvisUI.

main.py talks to the UI through ~35 methods and callback attributes. This class
keeps exactly that surface, renders the window with pywebview (WebView2 on
Windows, WebKit on macOS) and pushes events to the page in small batches.
Everything the old HUD did that has no place in the new design (camera,
visemes, quiz, plugin panel, phone pairing) is accepted and ignored.
"""
from __future__ import annotations

import json
import re
import threading
import time
import webbrowser
from pathlib import Path

import webview

import platform as _plat

IS_WIN = _plat.system() == "Windows"
LATEST_CAM = None   # (monotonic time, jpeg bytes) while the camera preview is on
if IS_WIN:
    from webui.bubble import Bubble
else:
    class Bubble:  # the floating orb is Win32-only for now; on macOS minimise instead
        visible = False
        def show(self): pass
        def hide(self): pass
        def push(self, _batch): pass
from webui.remote import RemoteDoor

WEB_DIR = Path(__file__).resolve().parent
_KEY_RE = re.compile(r"^[A-Za-z0-9_\-]{20,80}$")


class _RootShim:
    """main.py calls ui.root.mainloop(); pywebview must own the main thread."""

    def __init__(self, ui: "WebUI"):
        self._ui = ui

    def mainloop(self):
        self._ui._run()


class _Api:
    """Methods callable from JavaScript (window.pywebview.api.*)."""

    def __init__(self, ui: "WebUI"):
        self._ui = ui

    def ready(self):
        self._ui._page_ready()
        return True

    def cursor(self):
        """Mouse position in the main window's client area, in device pixels.

        Returns [x, y, client_width] so the page can scale to CSS pixels,
        or None when the window handle is not known yet. The cursor may be
        anywhere on the screen, so x and y can be negative or past the edge.
        """
        if not IS_WIN:
            return None
        import ctypes
        from ctypes import wintypes as wt
        u32 = ctypes.windll.user32
        hwnd = 0
        try:
            hwnd = int(self._ui.window.native.Handle.ToInt64())
        except Exception:
            hwnd = u32.FindWindowW(None, "G1") or 0
        if not hwnd:
            return None
        pt = wt.POINT()
        if not u32.GetCursorPos(ctypes.byref(pt)):
            return None
        u32.ScreenToClient(wt.HWND(hwnd), ctypes.byref(pt))
        rc = wt.RECT()
        u32.GetClientRect(wt.HWND(hwnd), ctypes.byref(rc))
        return [pt.x, pt.y, rc.right - rc.left]

    def send_text(self, text):
        text = str(text or "").strip()[:4000]
        cb = self._ui.on_text_command
        if text and cb:
            threading.Thread(target=cb, args=(text,), daemon=True).start()
        return True

    def toggle_mute(self):
        self._ui.muted = not self._ui.muted
        return self._ui.muted

    def confirm(self, accepted):
        try:
            from core.confirm import resolve
            resolve(bool(accepted))
        except Exception as e:
            print(f"[WebUI] confirm error: {e}")
        return True

    def set_view(self, mode):
        threading.Thread(target=self._ui.set_view, args=(str(mode),), daemon=True).start()
        return True

    def stop_camera(self):
        self._ui.stop_camera_stream()
        return True

    def open_url(self, url):
        if str(url).startswith("https://aistudio.google.com/"):
            webbrowser.open(url)
        return True

    def save_key(self, key):
        key = str(key or "").strip()
        if not _KEY_RE.match(key):
            return "Essa chave não parece válida. Copia-a outra vez do AI Studio."
        try:
            from memory.config_manager import save_ai_provider, _patch_config
            save_ai_provider("gemini", "models/gemini-4-live", api_key=key)
            import platform
            _patch_config(os_system={"Windows": "windows", "Darwin": "mac"}.get(platform.system(), "linux"))
        except Exception as e:
            return f"Não consegui guardar: {e}"
        self._ui._ready = True
        self._ui._emit("setup", v=False)
        return "ok"

    def get_settings(self):
        from memory import config_manager as cm
        voices = [{"id": k, "label": v.get("label", k)} for k, v in cm.VOICE_OPTIONS.items()]
        try:
            from core import audio_devices
            mics = [{"id": "", "label": "Predefinido do sistema"}] + [
                {"id": n, "label": n} for n in audio_devices.list_devices("input")]
        except Exception:
            mics = [{"id": "", "label": "Predefinido do sistema"}]
        wake = False
        note = ""
        try:
            st = self._ui.wake_get_state() if self._ui.wake_get_state else {}
            wake = bool(st.get("enabled"))
            if not st.get("ready", True):
                note = "Ativar a palavra de ativação descarrega o modelo (~5 MB)."
        except Exception:
            pass
        return {"user_name": cm.get_user_name(), "voices": voices, "voice": cm.get_voice(),
                "mics": mics, "mic": cm.get_input_device(), "wake": wake, "note": note}

    def set_setting(self, key, value):
        from memory import config_manager as cm
        try:
            if key == "user_name":
                cm.save_assistant_config(cm.get_assistant_name(), str(value)[:40])
            elif key == "voice" and value in cm.VOICE_OPTIONS:
                cm.save_voice(value)
                if self._ui.on_voice_change:
                    self._ui.on_voice_change()
            elif key == "mic":
                cm.save_input_device(str(value))
                if self._ui.on_audio_device_change:
                    self._ui.on_audio_device_change()
            elif key == "wake":
                if self._ui.on_wake_toggle:
                    r = self._ui.on_wake_toggle(bool(value))
                    return {"enabled": "Ativado. Diz \"Ei G1\".", "disabled": "Desativado.",
                            "need_download": "Falta descarregar o modelo de ativação."}.get(r, str(r))
        except Exception as e:
            return f"Erro: {e}"
        return ""


class WebUI:
    def __init__(self, face_path: str = "", size=None):
        from memory.config_manager import is_configured, get_assistant_name
        self._ready = is_configured()
        self._assistant_name = get_assistant_name() or "G1"
        self._muted = False
        self._queue: list[dict] = []
        self._lock = threading.Lock()
        self._level = None
        self._loaded = threading.Event()
        self._api = _Api(self)
        self.root = _RootShim(self)
        self._win = self  # some callers poke ui._win; keep it harmless
        # callbacks wired by main.py
        for name in ("on_text_command", "on_remote_clicked", "on_telegram_update", "on_interrupt",
                     "on_voice_change", "on_audio_device_change", "on_ai_provider_change",
                     "get_plugins", "get_plugin_settings", "on_wake_toggle", "on_wake_manual",
                     "wake_get_state", "ptt_hold", "on_push_to_talk", "on_wake_install",
                     "wake_is_ready", "request_say", "prompt_reconfig_cb"):
            setattr(self, name, None)
        # Old app.js/app.css in the WebView2 cache made the window show the
        # previous look (the orb) after an update: drop the cache on start.
        import shutil
        for _d in ("Cache", "Code Cache", "GPUCache"):
            shutil.rmtree(WEB_DIR.parent / ".webview_data" / "EBWebView" / "Default" / _d, ignore_errors=True)
        self.window = webview.create_window(
            "G1", url=str(WEB_DIR / "index.html"), js_api=self._api,
            width=1100, height=760, min_size=(720, 560), background_color="#000000",
            text_select=False)
        self.window.events.shown += self._bring_front
        self.window.events.minimized += self._on_minimized
        self.bubble = Bubble()
        self.remote = RemoteDoor(self)
        try:
            from webui import panel as _panel
            _panel.bind_ui(self)
        except Exception as e:
            print(f"[WebUI] panel unavailable: {e}")
        threading.Thread(target=self.remote.start, daemon=True).start()
        self._view = "full"
        self._started = time.monotonic()

    # ── view: full window <-> floating bubble ────────────────────────────
    def _on_minimized(self):
        # Windows sometimes starts a pythonw window minimised (the -32000 bug),
        # which fires this event without the user asking. Only switch to the
        # bubble when the user minimises after start-up; otherwise restore.
        if time.monotonic() - self._started < 10:
            self._bring_front()
            return
        if self._view == "full":
            threading.Thread(target=self.set_view, args=("bubble",), daemon=True).start()

    def _fullscreen(self, on: bool):
        """Borderless full screen on the window's monitor (not exclusive, Esc-safe)."""
        # Done with plain Win32 calls: pywebview's toggle_fullscreen crashed the
        # process (no traceback) when called from a worker thread.
        if bool(getattr(self, "_fs", False)) == on:
            return
        if not IS_WIN:
            try:
                self.window.toggle_fullscreen()
                self._fs = on
            except Exception as e:
                print(f"[WebUI] fullscreen error: {e}")
            return
        import ctypes
        from ctypes import wintypes as wt
        u32 = ctypes.windll.user32
        u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
        try:
            hwnd = int(self.window.native.Handle.ToInt64())
        except Exception:
            hwnd = u32.FindWindowW(None, "G1") or 0
        if not hwnd:
            return
        GWL_STYLE, WS_CAPTION, WS_THICKFRAME = -16, 0x00C00000, 0x00040000
        SWP_FRAMECHANGED, SWP_SHOWWINDOW = 0x0020, 0x0040
        try:
            if on:
                rc = wt.RECT()
                u32.GetWindowRect(hwnd, ctypes.byref(rc))
                self._saved = (u32.GetWindowLongPtrW(hwnd, GWL_STYLE), rc.left, rc.top,
                               rc.right - rc.left, rc.bottom - rc.top)
                class MI(ctypes.Structure):
                    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
                mi = MI(); mi.cbSize = ctypes.sizeof(MI)
                mon = u32.MonitorFromWindow(hwnd, 2)
                u32.GetMonitorInfoW(mon, ctypes.byref(mi))
                m = mi.rcMonitor
                u32.ShowWindow(hwnd, 9)
                u32.SetWindowLongPtrW(hwnd, GWL_STYLE, self._saved[0] & ~(WS_CAPTION | WS_THICKFRAME))
                u32.SetWindowPos(hwnd, 0, m.left, m.top, m.right - m.left, m.bottom - m.top,
                                 SWP_FRAMECHANGED | SWP_SHOWWINDOW)
            else:
                st, x, y, w, h = getattr(self, "_saved", (None, 120, 90, 1100, 760))
                if st is not None:
                    u32.SetWindowLongPtrW(hwnd, GWL_STYLE, st)
                u32.SetWindowPos(hwnd, 0, x, y, w, h, SWP_FRAMECHANGED | SWP_SHOWWINDOW)
            self._fs = on
        except Exception as e:
            print(f"[WebUI] fullscreen error: {e}")

    def set_view(self, mode: str) -> str:
        m = str(mode).lower()
        if m.startswith(("trans", "hud", "jarvis")):
            mode = "transform"
        elif m.startswith(("b", "bol", "flut", "min")):
            mode = "bubble"
        else:
            mode = "full"
        if mode == self._view:
            return {"bubble": "Já estou em modo bola.", "transform": "Feito: o modo Jarvis já estava ativo. Não faças mais nada.",
                    "full": "A janela já está aberta."}[mode]
        prev, self._view = self._view, mode
        if mode == "transform":
            self.bubble.hide()
            try:
                self.window.show()
                self.window.restore()
            except Exception:
                pass
            self._fullscreen(True)
            self._emit("view", v="transform")
            self._bring_front()
            return "Feito: modo Jarvis ativo. Não chames g1_transform de novo até o Gui pedir outra coisa."
        if prev == "transform":
            try:
                from webui import panel as _panel
                _panel.close_all()
            except Exception:
                pass
            self._emit("view", v="full")
            self._fullscreen(False)
            if mode == "full":
                self._bring_front()
                return "Feito: janela normal."
        if mode == "bubble":
            try:
                self.window.hide()
            except Exception:
                pass
            self.bubble.show()
            self._emit("view", v="bubble")
            self._emit("muted", v=self._muted)
            return "Modo bola ativo."
        self.bubble.hide()
        self._emit("view", v="full")
        try:
            self.window.show()
            self.window.restore()
        except Exception:
            pass
        self._bring_front()
        return "Janela aberta."

    def _bring_front(self):
        """Windows sometimes opens a pythonw window minimised or behind others."""
        def _go():
            time.sleep(0.4)
            try:
                self.window.restore()
                self.window.on_top = True
                time.sleep(0.6)
                self.window.on_top = False
            except Exception:
                pass
        threading.Thread(target=_go, daemon=True).start()

    # ── pywebview lifecycle ──────────────────────────────────────────────
    def _run(self):
        threading.Thread(target=self._pump, daemon=True).start()
        webview.start(debug=False, private_mode=False,
                      storage_path=str(WEB_DIR.parent / ".webview_data"))

    def _page_ready(self):
        self._emit("name", v=self._assistant_name)
        self._emit("muted", v=self._muted)
        if not self._ready:
            self._emit("setup", v=True)
        self._loaded.set()

    def _emit(self, t: str, **kw):
        kw["t"] = t
        with self._lock:
            self._queue.append(kw)

    def _pump(self):
        """Flush queued events to the page ~30 times a second."""
        while True:
            time.sleep(1 / 30)
            if not self._loaded.is_set():
                continue
            with self._lock:
                batch, self._queue = self._queue, []
                lvl, self._level = self._level, None
            if lvl is not None:
                batch.append({"t": "level", "v": round(lvl, 3)})
            if not batch:
                continue
            try:
                self.window.evaluate_js(f"window.G1 && G1.dispatch({json.dumps(batch, ensure_ascii=False)})")
            except Exception:
                pass
            if self.bubble.visible:
                small = [e for e in batch if e.get("t") in ("state", "level", "muted", "glance")]
                if small:
                    self.bubble.push(small)

    # ── surface used by main.py ──────────────────────────────────────────
    @property
    def muted(self) -> bool:
        return self._muted

    @muted.setter
    def muted(self, v: bool):
        self._muted = bool(v)
        self._emit("muted", v=self._muted)

    @property
    def current_file(self):
        return None

    @property
    def assistant_name(self) -> str:
        return self._assistant_name

    def wait_for_api_key(self):
        while not self._ready:
            time.sleep(0.1)

    def set_state(self, state: str):
        self._emit("state", v=str(state))

    def start_speaking(self):
        self.set_state("SPEAKING")

    def stop_speaking(self):
        if not self._muted:
            self.set_state("LISTENING")

    def set_audio_level(self, level: float) -> None:
        try:
            self._level = max(0.0, min(1.0, float(level)))
        except Exception:
            pass

    def write_log(self, text: str):
        self._emit("log", v=str(text)[:2000])
        try:
            self.remote.on_log(str(text))
        except Exception:
            pass

    def show_content(self, title: str, text: str):
        self._emit("content", title=str(title)[:48], text=str(text)[:4000])

    def show_confirm(self, title: str, detail: str) -> None:
        self._emit("confirm", title=str(title)[:120], detail=str(detail)[:300])

    def hide_confirm(self) -> None:
        self._emit("confirm_hide")

    def set_active_task(self, task_name: str, label: str = "", details: str = "") -> None:
        self._emit("task", label=str(label or task_name)[:80])

    def clear_active_task(self, success: bool = True) -> None:
        self._emit("task_clear")

    @property
    def view(self) -> str:
        return self._view

    def show_panel(self, rect, label: str = "", full: bool = False) -> None:
        """Draw the blue frame around a window placed at rect (screen px)."""
        self._emit("panel", rect=list(rect) if rect else None, label=str(label)[:40], full=bool(full))

    def glance(self, dx: float, dy: float, hold: float = 1.1) -> None:
        self._emit("glance", dx=float(dx), dy=float(dy), hold=float(hold))

    def prompt_reconfig(self):
        self._ready = False
        self._emit("setup", v=True)

    # Accepted and ignored: features of the old HUD with no place in this design.
    def push_visemes(self, *a, **k): pass
    def notify_phone_connected(self): pass
    def show_camera_frame(self, *a, **k): pass

    def start_camera_stream(self):
        """Live webcam preview in the G1 window (~8 fps). Only on request;
        stop_camera_stream() releases the camera."""
        if getattr(self, "_cam_on", False):
            return
        self._cam_on = True
        threading.Thread(target=self._cam_loop, daemon=True, name="G1Camera").start()

    def stop_camera_stream(self):
        self._cam_on = False

    def _cam_loop(self):
        import base64
        global LATEST_CAM
        try:
            import cv2
            from actions.screen_processor import _get_camera_index, _cv2_backend
            cap = cv2.VideoCapture(_get_camera_index(), _cv2_backend())
            if not cap.isOpened():
                self.write_log("SYS: câmara não abriu.")
                self._cam_on = False
                return
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
            self._emit("cam", on=True)
            while self._cam_on:
                ok, frame = cap.read()
                if not ok:
                    time.sleep(0.05)
                    continue
                ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                if ok:
                    LATEST_CAM = (time.monotonic(), jpg.tobytes())
                small = cv2.resize(frame, (480, round(frame.shape[0] * 480 / frame.shape[1])))
                ok, sj = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    self._emit("cam", src="data:image/jpeg;base64," + base64.b64encode(sj.tobytes()).decode())
                time.sleep(1 / 8)
            cap.release()
        except Exception as e:
            self.write_log(f"SYS: erro na câmara: {e}")
        finally:
            self._cam_on = False
            LATEST_CAM = None
            self._emit("cam", on=False)

    def show_quiz(self, *a, **k): self.write_log("SYS: (quiz não disponível na nova interface)")
    def hide_quiz(self): pass
    def show_review(self, title, summary, *a, **k): self.show_content(title, summary)
    def show_video(self, *a, **k): pass
    def stop_video(self): pass
    def set_video_muted(self, *a): pass
    def video_is_playing(self) -> bool: return False
