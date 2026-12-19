"""
Floating "bubble" mode: a small round orb that trails the mouse cursor.

Native Win32 layered window with per-pixel alpha (UpdateLayeredWindow), drawn
with numpy. No WebView here: WebView2 cannot be truly transparent or clipped
to a circle, so it always showed a square. The window is click-through, never
takes focus and stays on top of everything.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import sys
import threading
import time

import numpy as np

OFFSET = (34, 38)   # orb centre sits below-right of the arrow tip (logical px)
EASE = 0.16         # per frame at 60 Hz: lower = more lag
BOX = 104           # window size in logical px (room for the glow)
RADIUS = 30         # sphere radius in logical px

# Per-state look, blended smoothly (same states as the big orb).
_P = {
    "SLEEPING":  dict(bright=.45, speed=.45, eye=.10, glow=.20, hue=0),
    "LISTENING": dict(bright=1.0, speed=1.0, eye=1.0, glow=.50, hue=0),
    "THINKING":  dict(bright=1.0, speed=2.4, eye=.80, glow=.55, hue=1),
    "SPEAKING":  dict(bright=1.0, speed=1.4, eye=1.0, glow=.60, hue=0),
    "ERROR":     dict(bright=.75, speed=.60, eye=.70, glow=.35, hue=2),
    "MUTED":     dict(bright=.55, speed=.55, eye=.55, glow=.22, hue=0),
}
_PAL = [  # blob colours per hue (blue, violet, amber), 0..1 RGB
    [(.16, .35, 1.0), (.67, .27, 1.0), (.16, .86, 1.0), (.47, .70, 1.0)],
    [(.47, .24, 1.0), (.86, .31, 1.0), (.24, .55, 1.0), (.78, .59, 1.0)],
    [(1.0, .59, .16), (1.0, .35, .24), (1.0, .78, .35), (1.0, .70, .35)],
]
_GLOW = [(.24, .47, 1.0), (.59, .35, 1.0), (1.0, .63, .24)]


class _Orb:
    """Draws one premultiplied BGRA frame of the orb."""

    def __init__(self, box: int, radius: int):
        self.box, self.r = box, float(radius)
        c = (box - 1) / 2.0
        ys, xs = np.mgrid[0:box, 0:box].astype(np.float32)
        self.dx, self.dy = xs - c, ys - c
        self.cur = dict(_P["LISTENING"])
        self.state, self.target, self.level = "LISTENING", 0.0, 0.0
        self.ft, self.t0 = 0.0, time.monotonic()
        self.look = [0.0, 0.0]   # target eye offset, -1..1 (towards the mouse)
        self.eye = [0.0, 0.0]    # smoothed eye offset

    def frame(self, dt: float) -> np.ndarray:
        p = _P.get(self.state, _P["LISTENING"])
        k = min(1.0, dt * 4)
        for key in self.cur:
            self.cur[key] += (p[key] - self.cur[key]) * k
        cur = self.cur
        t = time.monotonic() - self.t0
        idle = (.12 + .06 * math.sin(t * 5)) if self.state == "THINKING" else (.04 + .03 * math.sin(t * 1.3))
        tgt = max(idle, self.target) if self.state in ("SPEAKING", "LISTENING") else idle
        self.level += (tgt - self.level) * min(1.0, dt * 12)
        a = self.level
        self.ft += dt * cur["speed"] * (1 + a * 1.5)
        ft = self.ft

        breathe = .03 * math.sin(t * 1.1) if self.state == "SLEEPING" else .015 * math.sin(t * 2)
        R = self.r * (1 + a * .07 + breathe)
        bounce = (math.sin(t * 9) * a * .05 * R) if self.state == "SPEAKING" else 0.0
        dx, dy = self.dx, self.dy - bounce
        d = np.sqrt(dx * dx + dy * dy)
        hue = min(2, max(0, int(round(cur["hue"]))))
        br = cur["bright"]

        # sphere body: dark glass + moving colour blobs
        rgb = np.empty((self.box, self.box, 3), np.float32)
        rgb[...] = (.03, .04, .10)
        for i, col in enumerate(_PAL[hue]):
            ang = ft * (.6 + .17 * i) + i * 1.7
            bx = math.cos(ang) * R * .42
            by = math.sin(ang * 1.3) * R * .38
            g = np.exp(-(((dx - bx) ** 2 + (dy - by) ** 2) / (2 * (R * .34) ** 2)))
            rgb += g[..., None] * np.array(col, np.float32) * .48
        rgb *= br
        nd = np.clip(d / R, 0, 1)
        rgb += (nd ** 6)[..., None] * np.array((.55, .68, 1.0), np.float32) * .45 * br
        spec = np.exp(-(((dx + R * .38) ** 2 + (dy + R * .45) ** 2) / (2 * (R * .22) ** 2)))
        rgb += spec[..., None] * .22
        body = np.clip(R - d + .5, 0, 1)

        # eyes: two rounded pills (signed distance to a capsule)
        ew = R * .13
        eh = max(ew * .35, R * .30 * cur["eye"])
        half = max(0.0, eh / 2 - ew / 2)
        eyes = np.zeros_like(d)
        ek = min(1.0, dt * 10)
        self.eye[0] += (self.look[0] - self.eye[0]) * ek
        self.eye[1] += (self.look[1] - self.eye[1]) * ek
        sides = (1,) if self.state == "ERROR" else (-1, 1)
        for s in sides:
            ex, ey = s * R * .24 + self.eye[0] * R * .14, -R * .05 + self.eye[1] * R * .10
            qy = np.maximum(np.abs(dy - ey) - half, 0)
            sd = np.sqrt((dx - ex) ** 2 + qy ** 2) - ew / 2
            eyes = np.maximum(eyes, np.clip(.5 - sd, 0, 1))
        eye_col = np.array((1.0, .75, .43) if hue == 2 else (1.0, 1.0, 1.0), np.float32) * (.55 + .45 * br)
        rgb = rgb * (1 - eyes[..., None]) + eye_col * eyes[..., None]
        rgb = np.clip(rgb, 0, 1)

        # outer glow (only outside the sphere)
        glow_a = np.exp(-(((d - R) / (R * .32)) ** 2)) * min(1.0, (cur["glow"] + a * .3) * br)
        glow_a = np.where(d > R, glow_a, 0).astype(np.float32)
        glow_rgb = np.array(_GLOW[hue], np.float32)

        alpha = np.clip(body + glow_a * (1 - body), 0, 1)
        premul = rgb * body[..., None] + glow_rgb * (glow_a * (1 - body))[..., None]
        out = np.empty((self.box, self.box, 4), np.uint8)
        out[..., 0] = (premul[..., 2] * 255).astype(np.uint8)  # B
        out[..., 1] = (premul[..., 1] * 255).astype(np.uint8)  # G
        out[..., 2] = (premul[..., 0] * 255).astype(np.uint8)  # R
        out[..., 3] = (alpha * 255).astype(np.uint8)
        return out


# ── Win32 plumbing ───────────────────────────────────────────────────────
if sys.platform == "win32":
    u32, g32, k32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u32.DefWindowProcW.restype = ctypes.c_ssize_t
    u32.CreateWindowExW.restype = wt.HWND
    u32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    u32.GetDC.restype = wt.HDC
    u32.GetDC.argtypes = [wt.HWND]
    g32.CreateCompatibleDC.restype = wt.HDC
    g32.CreateCompatibleDC.argtypes = [wt.HDC]
    g32.CreateDIBSection.restype = wt.HBITMAP
    g32.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p),
                                     wt.HANDLE, wt.DWORD]
    g32.SelectObject.restype = wt.HGDIOBJ
    g32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    u32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE),
                                        wt.HDC, ctypes.POINTER(wt.POINT), wt.DWORD, ctypes.c_void_p, wt.DWORD]
    u32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    u32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
    k32.GetModuleHandleW.restype = wt.HMODULE

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE),
                    ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                    ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                    ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                    ("biClrImportant", wt.DWORD)]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                    ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class Bubble:
    def __init__(self):
        self._visible = False
        self._hwnd = None
        self._thread = None
        self._ready = threading.Event()
        self._orb = None
        self._pending: list[dict] = []
        self._lock = threading.Lock()

    @property
    def visible(self) -> bool:
        return self._visible

    def show(self):
        if sys.platform != "win32":
            return
        self._visible = True
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="g1-bubble")
            self._thread.start()
            self._ready.wait(3)
        elif self._hwnd:
            u32.ShowWindow(self._hwnd, 4)  # SW_SHOWNOACTIVATE

    def hide(self):
        self._visible = False
        if self._hwnd:
            u32.ShowWindow(self._hwnd, 0)  # SW_HIDE

    def push(self, batch: list[dict]):
        """Events from the bridge: state, level, muted."""
        with self._lock:
            self._pending.extend(batch)

    # ── window thread ────────────────────────────────────────────────────
    def _run(self):
        scale = 1.0
        try:
            scale = max(1.0, u32.GetDpiForSystem() / 96.0)
        except Exception:
            pass
        box, rad = int(BOX * scale), int(RADIUS * scale)
        off = (int(OFFSET[0] * scale), int(OFFSET[1] * scale))
        self._orb = _Orb(box, rad)

        hinst = k32.GetModuleHandleW(None)
        self._wndproc = WNDPROC(lambda h, m, w, l: u32.DefWindowProcW(h, m, w, l))
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = "G1BubbleWindow"
        u32.RegisterClassExW(ctypes.byref(wc))
        WS_EX = 0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000  # LAYERED|TRANSPARENT|TOPMOST|TOOLWINDOW|NOACTIVATE
        hwnd = u32.CreateWindowExW(WS_EX, "G1BubbleWindow", "G1 bola", 0x80000000,  # WS_POPUP
                                   0, 0, box, box, None, None, hinst, None)
        self._hwnd = hwnd

        screen = u32.GetDC(None)
        mem = g32.CreateCompatibleDC(screen)
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), box, -box, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        dib = g32.CreateDIBSection(screen, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        g32.SelectObject(mem, dib)
        blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
        size, src = wt.SIZE(box, box), wt.POINT(0, 0)
        cursor, msg = wt.POINT(), wt.MSG()
        vx, vy = u32.GetSystemMetrics(76), u32.GetSystemMetrics(77)
        vw, vh = u32.GetSystemMetrics(78), u32.GetSystemMetrics(79)
        pos = None
        shown = False
        self._ready.set()

        last = time.monotonic()
        frame_n = 0
        while True:
            while u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                u32.TranslateMessage(ctypes.byref(msg))
                u32.DispatchMessageW(ctypes.byref(msg))
            time.sleep(1 / 60)
            if not self._visible:
                pos, shown = None, False
                continue
            now = time.monotonic()
            dt, last = min(.05, now - last), now
            with self._lock:
                batch, self._pending = self._pending, []
            for e in batch:
                t = e.get("t")
                if t == "state":
                    s = str(e.get("v", "")).upper()
                    s = {"ONLINE": "LISTENING", "PROCESSING": "THINKING"}.get(s, s)
                    self._orb.state = s if s in _P else "LISTENING"
                elif t == "level":
                    self._orb.target = max(0.0, min(1.0, float(e.get("v") or 0)))
                elif t == "muted" and e.get("v") and self._orb.state not in ("SPEAKING", "THINKING"):
                    self._orb.state = "MUTED"
            if u32.GetCursorPos(ctypes.byref(cursor)):
                tx, ty = cursor.x + off[0] - box / 2, cursor.y + off[1] - box / 2
                if pos is None:
                    pos = [float(tx), float(ty)]
                pos[0] += (tx - pos[0]) * EASE
                pos[1] += (ty - pos[1]) * EASE
            if pos is None:
                continue
            x = int(min(max(pos[0], vx), vx + vw - box))
            y = int(min(max(pos[1], vy), vy + vh - box))
            # eyes look at the mouse (it sits just off the bubble while it trails)
            ddx, ddy = cursor.x - (x + box / 2), cursor.y - (y + box / 2)
            dist = math.hypot(ddx, ddy) or 1.0
            m = min(1.0, dist / box)
            self._orb.look = [ddx / dist * m, ddy / dist * m]
            frame_n += 1
            if frame_n % 2 == 0 or not shown:  # draw at ~30 fps, move at 60
                img = self._orb.frame(dt * 2)
                ctypes.memmove(bits, img.ctypes.data, img.nbytes)
            dst = wt.POINT(x, y)
            u32.UpdateLayeredWindow(hwnd, screen, ctypes.byref(dst), ctypes.byref(size), mem,
                                    ctypes.byref(src), 0, ctypes.byref(blend), 2)  # ULW_ALPHA
            if not shown:
                u32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE, after the first real frame
                shown = True
