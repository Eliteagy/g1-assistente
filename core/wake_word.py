"""
Local wake-word detection for G1 ("Ei G1").

How it works: a cheap energy gate in the mic thread cuts short bursts of speech
(0.3-3 s followed by a pause); each burst is transcribed locally with
faster-whisper "base" (int8, CPU, ~0.4 s), biased with the prompt "Ei G1.".
If the text starts with the wake phrase, on_detect() fires. Nothing leaves the PC.

The previous openWakeWord ("Hey Jarvis") version is kept in wake_word.openwakeword.bak.
"""
from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

G1_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = G1_DIR / "models" / "whisper"
MODEL_SIZE = "base"
SAMPLE_RATE = 16000
PROMPT = "Ei G1."
# "Ei G1", "Hey G1", "Ei gê um", "E G1"... at the start of the burst
_WAKE_RE = re.compile(r"^\W*(ei|hei|hey|e|é|ai|olá|ola)?\W*(g\s*-?\s*1|g[eê]\s*um|j[eê]\s*um|g\s*um|gi\s*um|g\s*one)\b", re.I)

_shared_model = None
_model_lock = threading.Lock()


def _model():
    global _shared_model
    with _model_lock:
        if _shared_model is None:
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
            from faster_whisper import WhisperModel
            # local_files_only once downloaded: no network check that can hang start-up
            _shared_model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8",
                                         download_root=str(MODEL_DIR), cpu_threads=2,
                                         local_files_only=is_ready())
        return _shared_model


def is_wake_text(text: str) -> bool:
    return bool(_WAKE_RE.search((text or "").strip()))


def is_installed() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def is_ready() -> bool:
    """Package importable and model files on disk. Never raises."""
    try:
        return is_installed() and any(MODEL_DIR.glob(f"models--Systran--faster-whisper-{MODEL_SIZE}/snapshots/*/model.bin"))
    except Exception:
        return False


def install_and_download(logger: Callable[[str], None] = print,
                         notify: Callable[[str], None] | None = None) -> tuple[bool, str]:
    _tell = notify or (lambda _msg: None)
    try:
        if not is_installed():
            logger("Wake word: installing faster-whisper (one-time)…")
            _tell("Wake word: installing faster-whisper (one-time)…")
            r = subprocess.run([sys.executable, "-m", "pip", "install", "faster-whisper"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
                return False, f"pip install failed: {tail[0][:160]}"
        logger("Wake word: downloading model…")
        _tell("Wake word: downloading model…")
        _model()
        return (True, "Wake word ready.") if is_ready() else (False, "model could not be loaded.")
    except Exception as e:
        return False, f"setup error: {e}"


class WakeWordDetector:
    """The mic thread calls feed() with int16 frames at 16 kHz; on_detect() is
    called from the detector thread when "Ei G1" is heard."""

    MIN_SPEECH = 0.25   # s
    MAX_SPEECH = 3.0    # s: longer bursts are sentences, not a wake call
    END_SILENCE = 0.35  # s of quiet that closes a burst

    def __init__(self, on_detect: Callable[[], None], threshold: float = 0.0,
                 logger: Callable[[str], None] = print,
                 notify: Callable[[str], None] | None = None):
        self._on_detect = on_detect
        self._logger = logger
        self._notify = notify or (lambda _msg: None)
        self._queue: queue.Queue = queue.Queue(maxsize=4)
        self._thread: threading.Thread | None = None
        self._running = False
        self._ready = False
        self._noise = 300.0     # adaptive noise floor (int16 RMS)
        self._buf: list = []
        self._speech = 0.0
        self._quiet = 0.0
        self._pre: list = []    # ~0.3 s kept before speech starts

    def start(self) -> bool:
        if self._running:
            return True
        # Load the model on the detector thread so the caller (the asyncio loop) never blocks.
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WakeWordThread")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._running = False
        self._ready = False
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass

    @property
    def ready(self) -> bool:
        return self._ready

    def feed(self, frame_int16) -> None:
        """Mic callback thread: energy gate only, never blocks."""
        if not self._running:
            return
        try:
            import numpy as np
            d = frame_int16[:, 0] if getattr(frame_int16, "ndim", 1) > 1 else frame_int16
            d = np.asarray(d, dtype=np.int16).copy()
            dur = len(d) / SAMPLE_RATE
            rms = float(np.sqrt(np.mean(d.astype(np.float32) ** 2))) if len(d) else 0.0
            loud = rms > max(500.0, self._noise * 3.0)
            if not loud and not self._buf:
                self._noise = self._noise * 0.98 + rms * 0.02
                self._pre.append(d)
                if len(self._pre) * dur > 0.3:
                    self._pre.pop(0)
                return
            if not self._buf:
                self._buf = list(self._pre)
                self._pre = []
                self._speech = self._quiet = 0.0
            self._buf.append(d)
            if loud:
                self._speech += dur
                self._quiet = 0.0
            else:
                self._quiet += dur
            total = self._speech + self._quiet
            if self._quiet >= self.END_SILENCE or total > self.MAX_SPEECH + 0.6:
                buf, speech = self._buf, self._speech
                self._buf = []
                if self.MIN_SPEECH <= speech <= self.MAX_SPEECH:
                    try:
                        self._queue.put_nowait(np.concatenate(buf))
                    except queue.Full:
                        pass
        except Exception:
            pass

    def _loop(self) -> None:
        import numpy as np
        try:
            m = _model()
        except Exception as e:
            self._running = False
            self._logger(f"Wake word: could not load model — {e}")
            self._notify("Wake word unavailable — use the WAKE NOW button.")
            return
        self._ready = True
        self._logger("Wake word: listening for 'Ei G1'.")
        while self._running:
            try:
                audio = self._queue.get()
                if audio is None or not self._running:
                    break
                a = audio.astype(np.float32) / 32768.0
                segs, _ = m.transcribe(a, language="pt", beam_size=1, initial_prompt=PROMPT,
                                       condition_on_previous_text=False, without_timestamps=True)
                text = "".join(s.text for s in segs).strip()
                if text and is_wake_text(text):
                    self._logger(f"Wake word: heard '{text}'.")
                    self._drain()
                    try:
                        self._on_detect()
                    except Exception as e:
                        self._logger(f"Wake word: on_detect error — {e}")
            except Exception as e:
                self._logger(f"Wake word: inference error — {e}")

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except Exception:
            pass
