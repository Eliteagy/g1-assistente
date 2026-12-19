"""
actions/hand_control.py - control the PC mouse with your hand through the webcam.

"Ativa o modo câmara" turns it on, "desativa o modo câmara" turns it off.
MediaPipe HandLandmarker (local, models/hand_landmarker.task) tracks one hand:

  index finger tip      -> moves the cursor (smoothed, mapped from a central box)
  thumb + index pinch   -> left click; hold the pinch and move -> drag
  thumb + middle pinch  -> right click
  index + middle up     -> scroll (move the hand up/down)
  fist                  -> pause (cursor stays put)
  two hands, both pinched: spread/close -> zoom the page in/out (Ctrl+wheel),
                           move both together -> pan the page (wheel / shift-wheel)

Only works while G1 is transformed (full screen). With a dashboard or page panel
open, the grid maps to that panel only, so the hand never leaves it.

The G1 window shows the camera with the hand skeleton while the mode is on.
Nothing leaves the PC.
"""
from __future__ import annotations

import base64
import math
import platform
import threading
import time
from pathlib import Path

G1_DIR = Path(__file__).resolve().parent.parent
MODEL = G1_DIR / "models" / "hand_landmarker.task"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
             "hand_landmarker/float16/latest/hand_landmarker.task")
IS_WIN = platform.system() == "Windows"

# active box in the camera image (mirrored, 0..1) that maps to the whole screen
BOX = (0.18, 0.16, 0.82, 0.72)
PINCH_ON, PINCH_OFF = 0.28, 0.40      # thumb-index distance / hand size
DRAG_AFTER = 0.35                     # s of pinch before it becomes a drag

_state = {"thread": None, "on": False}
_CONN = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11),
         (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17)]


# ── mouse ────────────────────────────────────────────────────────────────────
class _Mouse:
    def __init__(self):
        if IS_WIN:
            import ctypes
            self.u = ctypes.windll.user32
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass
            self.W, self.H = self.u.GetSystemMetrics(0), self.u.GetSystemMetrics(1)
        else:
            import pyautogui
            pyautogui.FAILSAFE = False
            pyautogui.PAUSE = 0
            self.p = pyautogui
            self.W, self.H = pyautogui.size()

    def move(self, x, y):
        x, y = int(max(0, min(self.W - 1, x))), int(max(0, min(self.H - 1, y)))
        if IS_WIN:
            self.u.SetCursorPos(x, y)
        else:
            self.p.moveTo(x, y)

    def _ev(self, flag, data=0):
        self.u.mouse_event(flag, 0, 0, data, 0)

    def down(self):
        self._ev(0x0002) if IS_WIN else self.p.mouseDown()

    def up(self):
        self._ev(0x0004) if IS_WIN else self.p.mouseUp()

    def right(self):
        if IS_WIN:
            self._ev(0x0008); self._ev(0x0010)
        else:
            self.p.click(button="right")

    def scroll(self, clicks):
        if IS_WIN:
            self._ev(0x0800, int(clicks * 120) & 0xFFFFFFFF)
        else:
            self.p.scroll(int(clicks))

    def hscroll(self, clicks):
        if IS_WIN:
            self._ev(0x1000, int(clicks * 120) & 0xFFFFFFFF)
        else:
            self.p.hscroll(int(clicks))

    def zoom(self, steps):
        """Ctrl + wheel: zooms the page under the cursor in browsers and most apps."""
        if IS_WIN:
            self.u.keybd_event(0x11, 0, 0, 0)
            self._ev(0x0800, int(steps * 120) & 0xFFFFFFFF)
            self.u.keybd_event(0x11, 0, 2, 0)
        else:
            self.p.hotkey("command", "+" if steps > 0 else "-")


def _d(a, b):
    return math.hypot(a.x - b.x, a.y - b.y)


def _up(lm, tip, pip):
    return lm[tip].y < lm[pip].y - 0.02


# ── engine ───────────────────────────────────────────────────────────────────
def _run(ui):
    import cv2
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision

    try:
        from webui import bridge as _br
    except Exception:
        _br = None

    say = (lambda m: ui.write_log(m)) if ui else print
    emit = getattr(ui, "_emit", None)

    if not MODEL.exists():
        import urllib.request
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(MODEL_URL, MODEL)

    lmk = vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(MODEL)),
        running_mode=vision.RunningMode.VIDEO, num_hands=2,
        min_hand_detection_confidence=0.6, min_hand_presence_confidence=0.5, min_tracking_confidence=0.5))

    # the plain camera preview holds the device: release it first
    if ui and hasattr(ui, "stop_camera_stream"):
        ui.stop_camera_stream()
        time.sleep(0.4)
    try:
        from actions.screen_processor import _get_camera_index, _cv2_backend
        cap = cv2.VideoCapture(_get_camera_index(), _cv2_backend())
    except Exception:
        cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        say("SYS: modo câmara: a câmara não abriu.")
        _state["on"] = False
        return
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 960)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 540)

    mouse = _Mouse()

    def area():
        """Screen rect the grid drives: the open panel in transform mode, else the screen."""
        try:
            from webui import panel as _panel
            r = _panel.current_rect()
            if r:
                return r
        except Exception:
            pass
        return (0, 0, mouse.W, mouse.H)

    two = None            # two-hand gesture state: {"d": distance, "c": (x, y)}
    sx = sy = None
    pinching = dragging = False
    pinch_t = 0.0
    rpinch = False
    scroll_y = None
    t0 = time.monotonic()
    last_emit = 0.0
    if emit:
        emit("cam", on=True)
    say("SYS: modo câmara ativo — mexe no PC com a mão.")

    try:
        while _state["on"]:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.02)
                continue
            frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            ts = int((time.monotonic() - t0) * 1000)
            res = lmk.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts)
            label = "sem mão"
            if ui is not None and getattr(ui, "view", "transform") != "transform":
                _state["on"] = False          # left the expanded mode: hands off
                break

            hands = res.hand_landmarks or []
            both = len(hands) == 2 and all(_d(h_[4], h_[8]) / (_d(h_[0], h_[9]) or 1e-3) < PINCH_OFF for h_ in hands)
            if both:
                # two pinches: distance between them = zoom, their midpoint = pan
                if pinching or dragging:
                    mouse.up(); pinching = dragging = False
                a_, b_ = hands[0], hands[1]
                pa = ((a_[4].x + a_[8].x) / 2, (a_[4].y + a_[8].y) / 2)
                pb = ((b_[4].x + b_[8].x) / 2, (b_[4].y + b_[8].y) / 2)
                d = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
                c = ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2)
                label = "zoom / mover"
                if two is None:
                    two = {"d": d, "c": c, "t": 0.0}
                else:
                    now_ = time.monotonic()
                    dd = d - two["d"]
                    if abs(dd) > 0.08 and now_ - two["t"] > 0.25:
                        mouse.zoom(1 if dd > 0 else -1)
                        label = "zoom +" if dd > 0 else "zoom -"
                        two["d"], two["t"] = d, now_
                        two["c"] = c
                    else:
                        dx, dy = (c[0] - two["c"][0]) * 30, (c[1] - two["c"][1]) * 30
                        if abs(dy) >= 1:      # hands up -> content up (scroll down)
                            mouse.scroll(round(dy))
                            two["c"] = (two["c"][0], c[1])
                        if abs(dx) >= 1:
                            mouse.hscroll(round(-dx))
                            two["c"] = (c[0], two["c"][1])
                for h_ in hands:
                    for i_ in (4, 8):
                        cv2.circle(frame, (int(h_[i_].x * w), int(h_[i_].y * h)), 8, (60, 170, 255), -1, cv2.LINE_AA)
                cv2.line(frame, (int(pa[0] * w), int(pa[1] * h)), (int(pb[0] * w), int(pb[1] * h)),
                         (60, 200, 255), 2, cv2.LINE_AA)
                hands = []            # skip the one-hand logic this frame
            else:
                two = None

            if hands:
                lm = hands[0]
                size = _d(lm[0], lm[9]) or 1e-3
                idx_up, mid_up = _up(lm, 8, 6), _up(lm, 12, 10)
                ring_up, pinky_up = _up(lm, 16, 14), _up(lm, 20, 18)
                pinch = _d(lm[4], lm[8]) / size
                mpinch = _d(lm[4], lm[12]) / size
                fist = not (idx_up or mid_up or ring_up or pinky_up) and pinch > 0.5

                if fist:
                    label = "pausa"
                    if dragging:
                        mouse.up(); dragging = False
                    pinching = False
                    sx = None
                elif idx_up and mid_up and not ring_up and not pinky_up and pinch > PINCH_OFF:
                    # scroll: two fingers up, hand moves up/down
                    label = "scroll"
                    y = (lm[8].y + lm[12].y) / 2
                    if scroll_y is not None:
                        dy = (scroll_y - y) * 40
                        if abs(dy) >= 1:
                            mouse.scroll(round(dy))
                            scroll_y = y
                    else:
                        scroll_y = y
                else:
                    scroll_y = None
                    # cursor follows the index tip inside BOX
                    bx = (lm[8].x - BOX[0]) / (BOX[2] - BOX[0])
                    by = (lm[8].y - BOX[1]) / (BOX[3] - BOX[1])
                    ax, ay, aw, ah = area()
                    bx, by = max(0.0, min(1.0, bx)), max(0.0, min(1.0, by))
                    tx, ty = ax + bx * aw, ay + by * ah
                    if sx is None:
                        sx, sy = tx, ty
                    # adaptive smoothing: slow moves are steady, fast moves follow
                    sp = math.hypot(tx - sx, ty - sy)
                    a = max(0.18, min(0.75, sp / 260))
                    if pinching:
                        a *= 0.5          # steadier while clicking
                    sx += (tx - sx) * a
                    sy += (ty - sy) * a
                    mouse.move(sx, sy)
                    label = "cursor"

                    now = time.monotonic()
                    if not pinching and pinch < PINCH_ON:
                        pinching, pinch_t = True, now
                        mouse.down()
                        label = "clique"
                    elif pinching and pinch > PINCH_OFF:
                        pinching = False
                        mouse.up()
                        dragging = False
                    elif pinching:
                        if now - pinch_t > DRAG_AFTER:
                            dragging = True
                        label = "arrastar" if dragging else "clique"

                    if not rpinch and mpinch < PINCH_ON and pinch > PINCH_OFF:
                        rpinch = True
                        mouse.right()
                        label = "clique direito"
                    elif rpinch and mpinch > PINCH_OFF:
                        rpinch = False

                # skeleton for the preview
                pts = [(int(p.x * w), int(p.y * h)) for p in lm]
                for a_, b_ in _CONN:
                    cv2.line(frame, pts[a_], pts[b_], (255, 190, 60), 2, cv2.LINE_AA)
                for i, p in enumerate(pts):
                    cv2.circle(frame, p, 6 if i in (4, 8, 12) else 3,
                               (60, 170, 255) if i in (4, 8, 12) else (255, 230, 180), -1, cv2.LINE_AA)
            elif not both:
                if dragging or pinching:
                    mouse.up()
                dragging = pinching = rpinch = False
                sx = None
                scroll_y = None

            # grid + active box (the "grelha")
            x0, y0, x1, y1 = int(BOX[0] * w), int(BOX[1] * h), int(BOX[2] * w), int(BOX[3] * h)
            for i in range(1, 4):
                gx = x0 + (x1 - x0) * i // 4
                gy = y0 + (y1 - y0) * i // 4
                cv2.line(frame, (gx, y0), (gx, y1), (255, 160, 40), 1, cv2.LINE_AA)
                cv2.line(frame, (x0, gy), (x1, gy), (255, 160, 40), 1, cv2.LINE_AA)
            cv2.rectangle(frame, (x0, y0), (x1, y1), (255, 180, 60), 2, cv2.LINE_AA)
            cv2.putText(frame, "MODO CAMARA: " + label.upper(), (16, 34), cv2.FONT_HERSHEY_SIMPLEX,
                        0.8, (255, 200, 90), 2, cv2.LINE_AA)

            now = time.monotonic()
            if _br is not None:
                ok2, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                if ok2:
                    _br.LATEST_CAM = (now, jpg.tobytes())
            if emit and now - last_emit > 1 / 12:
                last_emit = now
                small = cv2.resize(frame, (480, 270))
                ok3, sj = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok3:
                    emit("cam", src="data:image/jpeg;base64," + base64.b64encode(sj.tobytes()).decode())
    except Exception as e:
        say(f"SYS: modo câmara: erro — {e}")
    finally:
        if dragging or pinching:
            try:
                mouse.up()
            except Exception:
                pass
        cap.release()
        lmk.close()
        if _br is not None:
            _br.LATEST_CAM = None
        if emit:
            emit("cam", on=False)
        _state["on"] = False
        say("SYS: modo câmara desligado.")


def hand_mode(parameters: dict | None = None, player=None) -> str:
    p = parameters or {}
    on = p.get("on", True)
    if isinstance(on, str):
        on = on.strip().lower() not in ("false", "0", "off", "desliga", "desativa", "no")
    if on:
        if player is not None and getattr(player, "view", "transform") != "transform":
            return ("O modo câmara só funciona com a G1 transformada. Diz 'G1, transforma' primeiro "
                    "(não ativei nada).")
        if _state["on"]:
            return "O modo câmara já está ativo."
        _state["on"] = True
        t = threading.Thread(target=_run, args=(player,), daemon=True, name="G1HandControl")
        _state["thread"] = t
        t.start()
        return ("Modo câmara ativo. Dedo indicador mexe o rato, pinça polegar+indicador clica "
                "(segura para arrastar), polegar+médio é clique direito, dois dedos levantados fazem scroll, "
                "punho fechado pausa. Duas mãos em pinça: afastar faz zoom, aproximar tira zoom, mexer as duas move a página.")
    if not _state["on"]:
        return "O modo câmara já estava desligado."
    _state["on"] = False
    return "Modo câmara desligado."


TOOL = {
    "name": "hand_mode",
    "description": (
        "Turns hand control of the PC on or off: the webcam tracks the user's hand and it moves the mouse, "
        "clicks (pinch), drags, right-clicks and scrolls. Use on=true when the user says 'ativa o modo câmara', "
        "'modo mãos', 'quero mexer com as mãos'; on=false for 'desativa o modo câmara', 'desliga o modo mãos'. "
        "Call it once per request."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {"on": {"type": "BOOLEAN", "description": "true to turn on, false to turn off"}},
        "required": ["on"],
    },
    "handler": hand_mode,
}
