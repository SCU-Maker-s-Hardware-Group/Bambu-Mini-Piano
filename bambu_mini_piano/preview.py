"""PC 端试听：把同一组音高在电脑上"先弹一遍"。

为什么需要它
------------
打印机的"发音"是四个步进电机在振动，音色很窄、只有一个声部，
而且必须连上打印机才能听。写代码时反反复复连机器试音很浪费时间，
所以这里做了一条**本地预览**通道：同一份音高、同样单音，用正弦波在
电脑上合成，启动快、离线可用。

它不是"效果图"：音高和节奏跟真正发给打印机的完全一致（都由 music.py
生成），只是音色从"电机嗡鸣"换成"电子琴"。**预览好听 ≠ 机器好听**，
最终以打印机的实际发声为准。

实现
----
* **优先 Windows 自带 API**：``winsound.Beep`` 同步阻塞、零依赖、延迟低，
  而且它发出的就是方波提示音，和打印机的音色反而挺接近；
* 没有 winsound（macOS / Linux / 被禁用）时退回到 numpy 合成 + 默认播放器；
* **完全没声音设备**（例如服务器）时用 ``NullPlayer``，只按节拍延时，
  demo / 自测照样能跑完整流程。
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Optional

from .music import pitch_to_hz

log = logging.getLogger(__name__)


class Player:
    """播放器接口：只要求"能发一个音"这一个能力。"""

    name = "player"

    def play(self, pitch: int, duration_ms: float,
             volume: int = 100) -> None:
        """播放一个音并阻塞到播完。pitch 是 MIDI 音符号。"""
        raise NotImplementedError

    def stop(self) -> None:
        """打断当前正在播的音（用户按 ESC / 关窗口时）。"""
        return None

    def close(self) -> None:
        return None


class BeepPlayer(Player):
    """Windows 内置 ``winsound.Beep``：零依赖、延迟最低。

    ``winsound.Beep`` 只接受 37~32767Hz 的频率和**整数毫秒**，所以这里
    把时长取整；音高本身就是离散的，不影响听感。
    """

    name = "winsound"

    def __init__(self) -> None:
        import winsound
        self._winsound = winsound
        self._stop = threading.Event()

    def play(self, pitch: int, duration_ms: float, volume: int = 100) -> None:
        if self._stop.is_set():
            return
        hz = int(round(pitch_to_hz(pitch)))
        hz = max(37, min(32767, hz))
        ms = max(10, int(round(duration_ms)))
        try:
            self._winsound.Beep(hz, ms)
        except RuntimeError as e:
            # 没有声音设备 / 被占用：静默降级，不影响弹奏节奏
            log.debug("winsound 播放失败：%s", e)
            time.sleep(ms / 1000.0)

    def stop(self) -> None:
        self._stop.set()

    def close(self) -> None:
        self._stop.set()


class _SinePlayer(Player):
    """numpy 合成正弦波 -> 写临时 wav -> 交给系统播放器。

    只在没有 winsound 的平台用。每次播放都要落盘 + 起进程，所以延迟
    （约 80~200ms）比 winsound 大，但胜在跨平台。
    """

    name = "sine-wav"

    _SAMPLE_RATE = 22050

    def __init__(self) -> None:
        import numpy  # noqa: F401  提前验证可用性
        self._numpy = numpy
        self._stop = threading.Event()
        self._tmpdir = Path(tempfile.mkdtemp(prefix="bmpiano_"))
        self._cmd = self._find_player()

    @staticmethod
    def _find_player() -> Optional[list]:
        if platform.system() == "Darwin" and shutil.which("afplay"):
            return ["afplay"]
        for cand in ("aplay", "paplay", "ffplay"):
            exe = shutil.which(cand)
            if exe:
                if cand == "ffplay":
                    return [exe, "-nodisp", "-autoexit", "-loglevel", "quiet"]
                return [exe, "-q"] if cand == "aplay" else [exe]
        return None

    def _render(self, pitch: int, duration_ms: float) -> Path:
        np = self._numpy
        n = max(1, int(self._SAMPLE_RATE * duration_ms / 1000.0))
        t = np.arange(n) / self._SAMPLE_RATE
        wave_data = np.sin(2 * np.pi * pitch_to_hz(pitch) * t)
        # 首尾 5ms 淡入淡出，避免爆音（"咔"声）
        fade = max(1, int(self._SAMPLE_RATE * 0.005))
        if n > 2 * fade:
            wave_data[:fade] *= np.linspace(0, 1, fade)
            wave_data[-fade:] *= np.linspace(1, 0, fade)
        pcm = (wave_data * 0.35 * 32767).astype(np.int16)
        path = self._tmpdir / f"n{int(pitch)}_{int(duration_ms)}.wav"
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self._SAMPLE_RATE)
            wf.writeframes(pcm.tobytes())
        return path

    def play(self, pitch: int, duration_ms: float, volume: int = 100) -> None:
        if self._stop.is_set():
            return
        if self._cmd is None:
            time.sleep(duration_ms / 1000.0)
            return
        try:
            wav = self._render(pitch, duration_ms)
            subprocess.run(self._cmd + [str(wav)], check=False,
                           stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        except Exception as e:  # noqa: BLE001
            log.debug("sine 播放失败：%s", e)
            time.sleep(duration_ms / 1000.0)

    def stop(self) -> None:
        self._stop.set()

    def close(self) -> None:
        self._stop.set()
        shutil.rmtree(self._tmpdir, ignore_errors=True)


class NullPlayer(Player):
    """没有可用音频设备时的兜底：只按节拍等待，不出声。"""

    name = "null"

    def __init__(self) -> None:
        self._stop = threading.Event()

    def play(self, pitch: int, duration_ms: float, volume: int = 100) -> None:
        if not self._stop.is_set():
            time.sleep(duration_ms / 1000.0)

    def stop(self) -> None:
        self._stop.set()


def make_player(prefer: str = "auto") -> Player:
    """挑一个能用的播放器。

    ``prefer`` 可以是 ``auto`` / ``winsound`` / ``sine`` / ``none``。
    任何一环失败都往下退，最终保证返回一个能用的对象。
    """
    mode = (prefer or "auto").strip().lower()
    if mode in ("none", "null"):
        return NullPlayer()
    if mode in ("winsound", "beep"):
        try:
            return BeepPlayer()
        except Exception as e:  # noqa: BLE001
            log.warning("winsound 不可用（%s），退回静音", e)
            return NullPlayer()
    if mode in ("sine", "numpy"):
        try:
            return _SinePlayer()
        except Exception as e:  # noqa: BLE001
            log.warning("sine 播放器不可用（%s），退回静音", e)
            return NullPlayer()

    # auto
    if os.name == "nt":
        try:
            return BeepPlayer()
        except Exception:  # noqa: BLE001
            pass
    try:
        return _SinePlayer()
    except Exception:  # noqa: BLE001
        return NullPlayer()
