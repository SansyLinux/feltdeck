"""Audio spectrum visualizer widget (cava-style) using parec + Goertzel bands."""

from __future__ import annotations

import logging
import math
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from typing import Any

from .base import Widget

log = logging.getLogger(__name__)

_SAMPLE_RATE = 22050
_CHUNK_SAMPLES = 1024
_CHUNK_BYTES = _CHUNK_SAMPLES * 2
DEFAULT_BARS = 64
MIN_BARS = 4
MAX_BARS = 128
_IDLE_TIMEOUT = 3.0

_HANN = [
    0.5 * (1.0 - math.cos(2.0 * math.pi * n / (_CHUNK_SAMPLES - 1)))
    for n in range(_CHUNK_SAMPLES)
]


def _band_coeffs(bands: int) -> list[float]:
    if bands <= 1:
        freqs = [200.0]
    else:
        freqs = [50.0 * ((9500.0 / 50.0) ** (i / (bands - 1))) for i in range(bands)]
    return [
        2.0 * math.cos(2.0 * math.pi * (freq * _CHUNK_SAMPLES / _SAMPLE_RATE) / _CHUNK_SAMPLES)
        for freq in freqs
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


def _compute_bands(
    samples: tuple[int, ...],
    coeffs: list[float],
    sens: float,
) -> tuple[list[float], float]:
    windowed = [samples[i] * _HANN[i] / 32768.0 for i in range(_CHUNK_SAMPLES)]
    bands = len(coeffs)
    denom = max(1, bands - 1)
    raw: list[float] = []
    for idx, coeff in enumerate(coeffs):
        s_prev = 0.0
        s_prev2 = 0.0
        for x in windowed:
            s = x + coeff * s_prev - s_prev2
            s_prev2 = s_prev
            s_prev = s
        power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
        mag = math.sqrt(max(0.0, power)) / (_CHUNK_SAMPLES * 0.25)
        # Cava-like treble compensation + power curve for sharp peaks.
        boost = 1.0 + (idx / denom) * 2.2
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
    interval = 0.035

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bars_count = DEFAULT_BARS
        self._bars: list[int] = [0] * DEFAULT_BARS
        self._last_poll = 0.0
        self._restart_requested = False
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen[Any] | None = None

    def handle_input(self, data: dict[str, Any]) -> None:
        if not isinstance(data, dict) or "bars" not in data:
            return
        try:
            count = max(MIN_BARS, min(MAX_BARS, round(float(data["bars"]))))
        except (TypeError, ValueError):
            log.debug("ignoring invalid cava bars input: %r", data.get("bars"))
            return
        proc: subprocess.Popen[Any] | None = None
        with self._lock:
            if count == self._bars_count:
                return
            self._bars_count = count
            self._bars = [0] * count
            self._restart_requested = True
            proc = self._proc
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass

    def _ensure_reader(self) -> None:
        has_cava = bool(shutil.which("cava"))
        has_parec = bool(shutil.which("parec"))
        if not has_cava and not has_parec:
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            target = self._cava_loop if has_cava else self._parec_loop
            self._thread = threading.Thread(
                target=target,
                name="feltdeck-cava",
                daemon=True,
            )
            self._thread.start()

    def _cava_loop(self) -> None:
        while True:
            with self._lock:
                bars_count = self._bars_count
                self._restart_requested = False

            cfg = (
                "[general]\n"
                f"bars = {bars_count}\n"
                "framerate = 30\n"
                "autosens = 1\n"
                "\n"
                "[output]\n"
                "method = raw\n"
                "raw_target = /dev/stdout\n"
                "data_format = ascii\n"
                "ascii_max_range = 100\n"
                "bar_delimiter = 59\n"
                "frame_delimiter = 10\n"
                "\n"
                "[smoothing]\n"
                "noise_reduction = 77\n"
            )
            cfg_path = ""
            proc: subprocess.Popen[str] | None = None
            restart = False
            try:
                with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False) as f:
                    f.write(cfg)
                    cfg_path = f.name
                proc = subprocess.Popen(
                    ["cava", "-p", cfg_path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                )
                with self._lock:
                    self._proc = proc
                stdout = proc.stdout
                if stdout is None:
                    return
                while True:
                    if time.monotonic() - self._last_poll > _IDLE_TIMEOUT:
                        break
                    line = stdout.readline()
                    if not line:
                        break
                    parts = line.strip().rstrip(";").split(";")
                    if len(parts) != bars_count:
                        continue
                    bars: list[int] = []
                    for part in parts:
                        try:
                            bars.append(max(0, min(100, int(part))))
                        except ValueError:
                            bars.append(0)
                    with self._lock:
                        if self._bars_count != bars_count:
                            break
                        self._bars = bars
            except Exception as exc:
                log.debug("cava reader stopped: %s", exc)
            finally:
                if proc is not None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
                if cfg_path:
                    try:
                        os.unlink(cfg_path)
                    except OSError:
                        pass
                with self._lock:
                    if self._proc is proc:
                        self._proc = None
                    restart = self._restart_requested
                    if not restart:
                        self._bars = [0] * self._bars_count
            if not restart or time.monotonic() - self._last_poll > _IDLE_TIMEOUT:
                break

    def _parec_loop(self) -> None:
        while True:
            with self._lock:
                bars_count = self._bars_count
                self._restart_requested = False

            coeffs = _band_coeffs(bars_count)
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

            smoothed = [0.0] * bars_count
            sens = 4.0
            restart = False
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
                    bands, sens = _compute_bands(samples, coeffs, sens)
                    for i in range(bars_count):
                        target = bands[i]
                        if target >= smoothed[i]:
                            smoothed[i] = smoothed[i] * 0.35 + target * 0.65
                        else:
                            smoothed[i] = max(target, smoothed[i] * 0.84 - 0.8)
                    with self._lock:
                        if self._bars_count != bars_count:
                            break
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
                    restart = self._restart_requested
                    if not restart:
                        self._bars = [0] * self._bars_count
            if not restart or time.monotonic() - self._last_poll > _IDLE_TIMEOUT:
                break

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
