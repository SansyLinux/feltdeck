"""Audio spectrum visualizer widget (cava-style) using parec + Goertzel bands."""

from __future__ import annotations

import logging
import math
import shutil
import struct
import subprocess
import threading
import time
from typing import Any

from .base import Widget

log = logging.getLogger(__name__)

_SAMPLE_RATE = 22050
_CHUNK_SAMPLES = 1024
_CHUNK_BYTES = _CHUNK_SAMPLES * 2
_BANDS = 64
_IDLE_TIMEOUT = 3.0

# 64 logarithmically spaced center frequencies from 50 Hz to 9500 Hz.
_FREQS = [
    50.0 * ((9500.0 / 50.0) ** (i / (_BANDS - 1)))
    for i in range(_BANDS)
]

_HANN = [
    0.5 * (1.0 - math.cos(2.0 * math.pi * n / (_CHUNK_SAMPLES - 1)))
    for n in range(_CHUNK_SAMPLES)
]

_COEFFS = [
    2.0 * math.cos(2.0 * math.pi * (freq * _CHUNK_SAMPLES / _SAMPLE_RATE) / _CHUNK_SAMPLES)
    for freq in _FREQS
]


def _default_monitor_device() -> str | None:
    if not shutil.which("pactl"):
        return None
    try:
        proc = subprocess.run(
            ["pactl", "get-default-sink"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except OSError:
        return None
    sink = proc.stdout.strip()
    if proc.returncode != 0 or not sink:
        return None
    return f"{sink}.monitor"


def _compute_bands(samples: tuple[int, ...], sens: float) -> tuple[list[float], float]:
    windowed = [samples[i] * _HANN[i] / 32768.0 for i in range(_CHUNK_SAMPLES)]
    raw: list[float] = []
    for idx, coeff in enumerate(_COEFFS):
        s_prev = 0.0
        s_prev2 = 0.0
        for x in windowed:
            s = x + coeff * s_prev - s_prev2
            s_prev2 = s_prev
            s_prev = s
        power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
        mag = math.sqrt(max(0.0, power)) / (_CHUNK_SAMPLES * 0.25)
        # Cava-like treble compensation + power curve for sharp peaks.
        boost = 1.0 + (idx / (_BANDS - 1)) * 2.2
        val = (mag * sens * boost) ** 0.72 * 100.0
        raw.append(val)

    peak = max(raw) if raw else 0.0
    if peak > 96.0:
        sens = max(0.5, sens * 0.90)
    elif 1.0 < peak < 68.0:
        sens = min(40.0, sens * 1.04)

    return [min(100.0, max(0.0, v)) for v in raw], sens


class CavaWidget(Widget):
    id = "cava"
    interval = 0.05

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bars: list[int] = [0] * _BANDS
        self._last_poll = 0.0
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen[bytes] | None = None

    def _ensure_reader(self) -> None:
        if not shutil.which("parec"):
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._reader_loop,
                name="feltdeck-cava",
                daemon=True,
            )
            self._thread.start()

    def _reader_loop(self) -> None:
        device = _default_monitor_device()
        cmd = [
            "parec",
            "--raw",
            "--format=s16le",
            f"--rate={_SAMPLE_RATE}",
            "--channels=1",
            "--latency-msec=40",
        ]
        if device:
            cmd.extend(["--device", device])

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            log.debug("parec unavailable: %s", exc)
            return

        with self._lock:
            self._proc = proc

        smoothed = [0.0] * _BANDS
        sens = 4.0
        try:
            stdout = proc.stdout
            if stdout is None:
                return
            while True:
                if time.monotonic() - self._last_poll > _IDLE_TIMEOUT:
                    break
                raw = stdout.read(_CHUNK_BYTES)
                if len(raw) < _CHUNK_BYTES:
                    break
                samples = struct.unpack(f"<{_CHUNK_SAMPLES}h", raw)
                bands, sens = _compute_bands(samples, sens)
                for i in range(_BANDS):
                    target = bands[i]
                    if target >= smoothed[i]:
                        smoothed[i] = smoothed[i] * 0.35 + target * 0.65
                    else:
                        smoothed[i] = max(target, smoothed[i] * 0.84 - 0.8)
                with self._lock:
                    self._bars = [max(0, min(100, round(v))) for v in smoothed]
        except Exception as exc:
            log.debug("cava reader stopped: %s", exc)
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                pass
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                self._bars = [0] * _BANDS

    def state(self) -> dict[str, Any]:
        self._last_poll = time.monotonic()
        self._ensure_reader()
        with self._lock:
            bars = list(self._bars)
        return {
            "view": "bars",
            "label": "Audio",
            "bars": bars,
        }
