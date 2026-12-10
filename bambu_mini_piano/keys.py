"""键盘输入、按键状态跟踪与控制台绘制。

三种输入后端
------------
1. ``readchar``  跨平台单字符读取（pip 装 ``readchar`` 时用它）；
2. ``msvcrt``    Windows 自带，不用装任何东西；
3. ``windows``   直接调 Win32 ``GetAsyncKeyState``，**能真正区分按下/松开**，
                 所以支持"按住琴键 = 长音"。

为什么多写一个 Win32 后端
-------------------------
``input()`` / ``readchar`` 都是"按一下回车才算一次输入"或者"读到字符就
阻塞"，做不出电子琴那种"按住不放就一直响、松手才停"的手感。
Win32 那个后端直接轮询全局按键状态，按下和松开都能在 5ms 内感知，
不占键盘焦点（后台也能弹）。它只在 Windows 上可用。

按键约定
--------
    1 2 3 4 5 6 7   弹对应的音（键盘主区的 1~7）
    8 / 9 / - / =   升高 / 降低一个八度（不占用 1 和 0）
    0               切换音域（stock -> mid -> high 循环）
    r               从头重放刚才录下的一段
    h               帮助
    esc / q         退出

数字键盘也可以用：小键盘的 1~7 与主区 1~7 等价（两者一起监听）。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Set

# ---------------------------------------------------------------------------
# 控制台
# ---------------------------------------------------------------------------
class Console:
    """跨平台的控制台绘制小工具。

    Windows 上开启 ANSI 转义（VT）支持，就能"原地重绘"电平指示条和
    录制状态，而不是每弹一个音就滚一屏。重定向到文件时自动退回纯文本。
    """

    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.tty = False
        self._ansi = False
        self._setup()

    def _setup(self) -> None:
        try:
            self.tty = bool(getattr(self.stream, "isatty", lambda: False)())
        except Exception:  # noqa: BLE001
            self.tty = False
        if not self.tty:
            return
        if sys.platform == "win32":
            try:
                import ctypes
                kernel32 = ctypes.windll.kernel32
                handle = kernel32.GetStdHandle(-11)          # STD_OUTPUT_HANDLE
                mode = ctypes.c_uint32()
                if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                    # 0x0004 = ENABLE_VIRTUAL_TERMINAL_PROCESSING
                    kernel32.SetConsoleMode(handle, mode.value | 0x0004)
                    self._ansi = True
            except Exception:  # noqa: BLE001
                self._ansi = False
        else:
            self._ansi = True

    def write(self, text: str) -> None:
        self.stream.write(text)
        self.stream.flush()

    def line(self, text: str = "") -> None:
        self.write(text + "\n")

    def clear(self) -> None:
        if self._ansi:
            self.write("\x1b[2J\x1b[H")

    def cursor_up(self, n: int = 1) -> None:
        if self._ansi and n > 0:
            self.write(f"\x1b[{n}A")

    def erase_line(self) -> None:
        if self._ansi:
            self.write("\x1b[2K\r")

    @property
    def supports_ansi(self) -> bool:
        return self._ansi


# ---------------------------------------------------------------------------
# 输入后端
# ---------------------------------------------------------------------------
class KeyInput:
    """单字符输入接口。``poll()`` 返回所有此刻可读的按键字符。"""

    name = "none"
    supports_press_release = False

    def poll(self, timeout: float = 0.02) -> List[str]:
        return []

    def close(self) -> None:
        return None


class WindowsAsyncInput(KeyInput):
    """Win32 ``GetAsyncKeyState``：能感知按下/松开，延迟最低。

    只在 Windows 上使用。它监听的是**物理按键状态**而不是字符流，
    所以：
        * 按住不放会一直是"按下"，松手立刻变"松开" → 支持长音；
        * 不需要按回车；
        * 窗口在后台也能收到（弹琴时可以把程序放一边）。
    """

    name = "win32"
    supports_press_release = True

    # 关心的键 -> 字符
    # 注意 VK_SPACE 一定要放进来：它不是琴键，而是**组合键的修饰键**
    # （按住空格 + 数字 = 低八度），靠 held() 是否能看见它来决定。
    _VK_DIGITS = {0x31 + i: str(i + 1) for i in range(9)}      # 1..9 主区
    _VK_NUMPAD = {0x61 + i: str(i + 1) for i in range(9)}      # 小键盘 1..9
    _VK_NAMED = {
        0x20: "space",  # VK_SPACE  —— 低八度修饰键
        0xBD: "-",      # VK_OEM_MINUS
        0xBB: "=",      # VK_OEM_PLUS
        0x30: "0",      # 主区 0
        0x60: "0",      # 小键盘 0
        0x52: "r",      # R
        0x48: "h",      # H
        0x51: "q",      # Q
        0x1B: "esc",    # ESC
    }

    # 只当修饰键用、本身不该触发弹奏的键
    MODIFIERS = frozenset({"space"})

    def __init__(self) -> None:
        import ctypes
        self._user32 = ctypes.windll.user32
        self._down: Set[int] = set()
        self._held: Set[str] = set()

    def _keys(self) -> Dict[int, str]:
        return {**self._VK_DIGITS, **self._VK_NUMPAD, **self._VK_NAMED}

    def poll(self, timeout: float = 0.005) -> List[str]:
        """返回本周期新按下的键（边沿触发，不重复返回）。

        默认只等 5ms：这个后端是"轮询物理按键状态"，间隔就是输入延迟。
        20ms 已经能感觉到发顿，5ms 基本无感（一轮 40 次系统调用，
        开销可以忽略）。
        """
        out: List[str] = []
        for vk, ch in self._keys().items():
            # 0x8000 = 当前按下；取低位的"上次查询后按下过"判断边沿
            state = self._user32.GetAsyncKeyState(vk)
            is_down = bool(state & 0x8000)
            if is_down and vk not in self._down:
                self._down.add(vk)
                out.append(ch)
        # 清理已经松开的键
        for vk in list(self._down):
            if not (self._user32.GetAsyncKeyState(vk) & 0x8000):
                self._down.discard(vk)
        return out

    def held(self) -> Set[str]:
        """当前所有按住不放的键（长音用）。

        注意：这里必须**实时查询物理状态**，而不是看 ``self._down``。
        ``_down`` 只用来做"边沿检测"（判断这一帧是不是新按下）——
        它在 ``poll()`` 里每帧都会把已松开的键删掉，但一个键即使一直
        按着，下一帧也不会再被重新加进去。所以如果照抄 ``_down``，
        长音永远收不到"松开"事件。直接问系统才准。
        """
        out: Set[str] = set()
        for vk, ch in self._keys().items():
            if self._user32.GetAsyncKeyState(vk) & 0x8000:
                out.add(ch)
        return out


class MsvcrtInput(KeyInput):
    """Windows 自带的 ``msvcrt.kbhit()`` + ``getwch()``：无需安装。"""

    name = "msvcrt"

    def __init__(self) -> None:
        import msvcrt
        self._msvcrt = msvcrt

    def poll(self, timeout: float = 0.02) -> List[str]:
        import time
        out: List[str] = []
        deadline = time.time() + max(0.0, timeout)
        while True:
            got = False
            while self._msvcrt.kbhit():
                ch = self._msvcrt.getwch()
                got = True
                if ch in ("\x00", "\xe0"):
                    # 方向键 / 功能键会先来一个前缀，吃掉第二个字节
                    if self._msvcrt.kbhit():
                        self._msvcrt.getwch()
                    continue
                out.append(_normalize_key(ch))
            if got or time.time() >= deadline:
                return out
            time.sleep(0.005)


class ReadcharInput(KeyInput):
    """``readchar`` 包（Mac / Linux 常用）。"""

    name = "readchar"

    def __init__(self) -> None:
        import readchar
        self._readchar = readchar

    def poll(self, timeout: float = 0.02) -> List[str]:
        import select
        import sys as _sys
        out: List[str] = []
        fd = _sys.stdin.fileno()
        deadline_hit = False
        while not deadline_hit:
            try:
                r, _, _ = select.select([_sys.stdin], [], [], timeout)
            except (OSError, ValueError):
                return out
            if not r:
                break
            try:
                ch = self._readchar.readkey()
            except Exception:  # noqa: BLE001
                break
            out.append(_normalize_key(ch))
            timeout = 0.0
            deadline_hit = True
        return out


class LineInput(KeyInput):
    """兜底：一行一行读（按回车提交）。不支持长音，只保证程序能跑。"""

    name = "input()"

    def poll(self, timeout: float = 0.02) -> List[str]:
        import time
        import threading
        box: List[str] = []

        def reader():
            try:
                box.append(input())
            except EOFError:
                box.append("q")

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        t.join(timeout)
        if not box:
            return []
        return [_normalize_key(c) for c in box[0] if c.strip()]


def _normalize_key(ch: str) -> str:
    """把后端读到的原始按键归一化成约定的语义串。"""
    if ch in ("\x1b",):
        return "esc"
    if ch in ("\x03",):          # Ctrl+C 也当退出
        return "esc"
    if ch in ("\r", "\n"):
        return "enter"
    return ch.lower()


def make_input(prefer: str = "auto") -> KeyInput:
    """挑一个可用的输入后端。``prefer`` 可选 auto/win32/msvcrt/readchar/stdin。"""
    mode = (prefer or "auto").strip().lower()
    order: List[str]
    if mode == "auto":
        order = ["win32", "readchar", "msvcrt", "stdin"]
        if sys.platform != "win32":
            order = ["readchar", "stdin"]
    else:
        order = [mode]

    for name in order:
        try:
            if name == "win32" and sys.platform == "win32":
                return WindowsAsyncInput()
            if name == "msvcrt" and sys.platform == "win32":
                return MsvcrtInput()
            if name == "readchar":
                return ReadcharInput()
            if name == "stdin":
                return LineInput()
        except Exception:  # noqa: BLE001
            continue
    return LineInput()


# ---------------------------------------------------------------------------
# 界面绘制
# ---------------------------------------------------------------------------
KEY_ORDER = "1234567"
_KEY_ROW_NUMPAD = "① ② ③ ④ ⑤ ⑥ ⑦"


def key_marks(active: str = "", scale_marks: int = 0) -> str:
    """把 1~7 画成一行，正在响的键用 [] 包起来。"""
    parts = []
    for k in KEY_ORDER:
        parts.append(f"[{k}]" if k == active else f" {k} ")
    return " ".join(parts)


class UiState:
    """界面要显示的全部状态（用 ``update(**kw)`` 批量改）。"""

    __slots__ = ("scale_name", "scale_base", "octave_shift", "active_key",
                 "recording", "note_count", "sent_lines", "latency_ms",
                 "last_pitch", "last_name", "last_hz", "modifier")

    def __init__(self) -> None:
        self.scale_name = ""
        self.scale_base = ""
        self.octave_shift = 0
        self.active_key = ""
        self.recording = False
        self.note_count = 0
        self.sent_lines = 0
        self.latency_ms = 0.0
        self.last_pitch = 0
        self.last_name = ""
        self.last_hz = 0.0
        self.modifier = 0          # -1 = 正在按住空格（低八度）

    def update(self, **kw) -> None:
        for k, v in kw.items():
            if k in self.__slots__:
                setattr(self, k, v)


def render_hud(ui: UiState) -> str:
    """渲染琴键条（一行，配合 cursor_up 原地刷新）。"""
    bar = " ".join(f"[{k}]" if k == ui.active_key else f" {k} "
                   for k in KEY_ORDER)
    oct_s = f"{ui.octave_shift:+d}" if ui.octave_shift else " 0"
    mod = "低八度" if ui.modifier < 0 else "      "
    return (f" {bar}  {mod} 八度{oct_s}  {ui.note_count:>3}音 "
            f"{ui.latency_ms:4.0f}ms")
