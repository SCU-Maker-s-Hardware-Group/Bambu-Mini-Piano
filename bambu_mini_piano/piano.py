"""钢琴主程序：把键盘、打印机、试听接起来。

职责分工（每一块都能单独换掉）
------------------------------
    music.py     音高怎么算、G 代码怎么写   —— 纯逻辑
    printer.py   怎么跟 A1 mini 说话        —— 网络
    preview.py   电脑上怎么试听             —— 声音
    piano.py     主循环、交互、录制回放     —— 就是你正在看的这层

这是"一个电子琴"该有的样子：按一下发一个音，按住不放持续发声，
松手停止；顺手把弹过的音录下来，按 r 就能重放一遍给打印机听。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import music
from .keys import (KEY_ORDER, Console, KeyInput, LineInput, UiState,
                   WindowsAsyncInput, make_input, render_hud)
from .preview import NullPlayer, Player, make_player
from .printer import PianoError, PrinterLink
from .settings import PrinterConfig

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 一个音
# ---------------------------------------------------------------------------
@dataclass
class NoteEvent:
    """一次"按下琴键"。

    ``duration_ms`` 为 None 表示"还没松手"（长音），录制回放时再补上。
    """

    key: str
    pitch: int
    at: float                       # 相对录音开始的时间（秒）
    duration_ms: Optional[float] = None


# ---------------------------------------------------------------------------
# 选项
# ---------------------------------------------------------------------------
@dataclass
class PianoOptions:
    scale: str = music.DEFAULT_SCALE
    duration_ms: float = 120          # 点一下的时长（毫秒）
    volume: int = 50                  # 音量 0~100（默认调小，原厂提示音是 100）
    hold: bool = True                 # 按住 = 长音
    max_hold_ms: float = 4000         # 长音上限（防止一直响）
    preview: str = "auto"             # 电脑端试听方式
    input_backend: str = "auto"
    play_preview: bool = True         # 弹奏时同步在电脑上试听
    hud: bool = True                  # 控制台原地刷新琴键条
    cycle_len: int = 1                # 每个音重复几次（1 = 正常弹一遍）
    modifier_octave: bool = True      # 按住空格 + 数字 = 低八度
    octave: int = 0                   # 起始八度（命令行 --octave）
    # ---- 持续发声（按住不放时）----
    # "auto"      轻点 = 一个短音（tap_ms），按住不放时才逐次加长
    #             （tap → 2× → 4× … 直到 gate_ms）。轻点不会拖长，
    #             长按又不用密集重发。**默认**
    # "gate"      固定发 gate_ms 的长音，松手用静音掐断（轻点也会响很久）
    # "retrigger" 每隔 sustain_ms 补发一条固定长度
    # "off"       只发一次
    sustain: str = "auto"
    sustain_ms: float = 100.0         # retrigger 的补发间隔
    gate_ms: float = 800.0            # 单条音的上限（auto 加长天花板 / gate 固定长度）
    tap_ms: float = 120.0             # 轻点时的音长（auto 的起点）
    # 全部松开时要不要补一条静音把余音掐掉。
    #   False（默认）：不掐。音本来就很短（tap_ms），余音自然收尾，
    #                  下一个音直接接上，连奏更顺——不会听起来一顿一顿。
    #   True：立刻掐断。声音更干净、更像断奏（staccato），适合有节奏的曲子。
    cut_silence: bool = False


@dataclass
class _Held:
    """一个正在被按住的音（持续发声用）。"""

    event: NoteEvent
    t0: float                 # 按下的时刻（monotonic）
    pitch: int
    last_sent: float          # 上一次发出去的时刻
    sent_ms: float = 0.0      # 已经持续发声的毫秒数
    next_ms: float = 0.0      # auto 模式：下一条要发多长


# ---------------------------------------------------------------------------
# 录音
# ---------------------------------------------------------------------------
class Recorder:
    """记录弹过的一整段，并用它生成可回放的旋律。"""

    def __init__(self) -> None:
        self.events: List[NoteEvent] = []
        self.started_at: Optional[float] = None

    def _now(self) -> float:
        if self.started_at is None:
            self.started_at = time.monotonic()
        return time.monotonic() - self.started_at

    def record(self, key: str, pitch: int) -> NoteEvent:
        ev = NoteEvent(key=key, pitch=pitch, at=self._now())
        self.events.append(ev)
        return ev

    def close(self, ev: Optional[NoteEvent], duration_ms: float) -> None:
        if ev is not None and ev.duration_ms is None:
            ev.duration_ms = duration_ms

    def clear(self) -> None:
        self.events.clear()
        self.started_at = None

    @property
    def count(self) -> int:
        return len(self.events)

    def to_melody(self, default_ms: float = 120
                  ) -> List[Tuple[int, float, float]]:
        """转成 ``[(音高, 时长ms, 休止ms), ...]``。

        为了让回放**保持原来的节奏**，每个音后面按它与下一个音的时间差
        补上休止；没松手的音按 ``default_ms`` 算。
        """
        out: List[Tuple[int, float, float]] = []
        evs = self.events
        for i, ev in enumerate(evs):
            dur = ev.duration_ms if ev.duration_ms else default_ms
            dur = max(30.0, float(dur))
            if i + 1 < len(evs):
                gap = (evs[i + 1].at - ev.at) * 1000.0 - dur
            else:
                gap = 80.0
            out.append((ev.pitch, dur, max(0.0, gap)))
        return out


# ---------------------------------------------------------------------------
# 主程序
# ---------------------------------------------------------------------------
class BambuPiano:
    """电子琴的主循环。可以编程使用，也可以由 CLI 启动。"""

    _EXTRA_CHARS = {"8": "oct_up", "9": "oct_down", "-": "oct_down",
                    "=": "oct_up", "+": "oct_up", "0": "cycle_scale",
                    "r": "replay", "h": "help", "?": "help",
                    "q": "quit", "esc": "quit"}

    def __init__(self, options: PianoOptions,
                 link: Optional[PrinterLink] = None,
                 console: Optional[Console] = None,
                 player: Optional[Player] = None):
        self.opt = options
        self.link = link
        self.console = console or Console()
        self._player: Optional[Player] = player
        self._player_ready = player is not None

        self.scale_keys = list(music.SCALES)
        self.scale = music.get_scale(options.scale)
        self.octave = max(-3, min(3, int(getattr(options, "octave", 0) or 0)))

        self.keyboard: Optional[KeyInput] = None
        self.recorder = Recorder()
        self.ui = UiState()
        self.sent = 0
        self.errors = 0
        self._held: Dict[str, _Held] = {}      # 键 -> 按住中的音
        self._active_key: Optional[str] = None  # 当前发声的键（单音）
        self._quit = False
        # 试听线程：不让 BeepPlayer 的阻塞拖慢录音和发送节奏
        self._preview_lock = threading.Lock()

    # ------------------------------------------------------------------ 音
    @property
    def base_pitch(self) -> int:
        return music.clamp_pitch(self.scale.base + 12 * self.octave)

    def modifier_offset(self) -> int:
        """读修饰键，返回临时八度偏移。

        按住 **空格** + 数字 = 低一个八度（-12 个半音）。
        只有能感知"按住/松开"的输入后端（Windows 的 Win32 轮询）才支持；
        其它后端拿不到按住状态，就返回 0，退回用 9 / - 切换八度。
        """
        if not self.opt.modifier_octave:
            return 0
        kb = self.keyboard
        held_fn = getattr(kb, "held", None)
        if held_fn is None:
            return 0
        try:
            held = held_fn()
        except Exception:  # noqa: BLE001
            return 0
        return -1 if "space" in held else 0

    def pitch_for(self, key: str, offset: int = 0) -> int:
        """数字键 -> 当前（含八度偏移）的音高。"""
        return music.clamp_pitch(
            self.scale.pitch_of(key) + 12 * (self.octave + offset))

    def note_line(self, key: str, duration_ms: Optional[float] = None,
                  offset: int = 0) -> str:
        return music.note_line(
            self.pitch_for(key, offset),
            self.opt.duration_ms if duration_ms is None else duration_ms,
            self.opt.volume)

    # ------------------------------------------------------------------ 发声
    def _preview_async(self, pitch: int, duration_ms: float) -> None:
        if not self._player_ready:
            self._player = make_player(self.opt.preview)
            self._player_ready = True
        player = self._player
        if player is None or isinstance(player, NullPlayer):
            return

        def run():
            with self._preview_lock:
                try:
                    player.play(pitch, duration_ms, self.opt.volume)
                except Exception as e:  # noqa: BLE001
                    log.debug("试听失败：%s", e)

        threading.Thread(target=run, daemon=True).start()

    def _send(self, lines: List[str], rearm: Optional[str] = None) -> float:
        """把指令交给打印机（入队即返回）；失败只计数并提示，不打断弹奏。

        ``rearm`` 传 "never" 时不重复发开机指令——持续发声的补发要这样做，
        否则每条都带 ``M17``/``M400 S1``/``M1006 S1``，等于每 100ms 把声音
        重新"起"一次，听起来就是哒哒哒的断续声。

        返回**入队耗时**（毫秒）。真正发到打印机的时间由后台线程决定，
        通常 1~5ms；HUD 上显示的是两者之和，方便判断手感。
        """
        if self.link is None:
            return 0.0
        try:
            dt = self.link.send_now(lines, rearm=rearm)
            self.sent += len([x for x in lines if x.startswith("M1006")])
            return dt + getattr(self.link, "last_send_ms", 0.0)
        except PianoError as e:
            self.errors += 1
            self._flash_status(f"发送失败：{e}")
            return 0.0
        except Exception as e:  # noqa: BLE001
            self.errors += 1
            self._flash_status(f"发送异常：{e}")
            return 0.0

    def key_down(self, key: str, offset: Optional[int] = None) -> None:
        """按下一个琴键。**必须尽快返回**，否则手感会发木。

        ``offset`` 为八度偏移（-1 = 低八度）；不给就现读修饰键
        （按住空格 = 低八度）。
        """
        if key not in KEY_ORDER:
            return
        if offset is None:
            offset = self.modifier_offset()
        pitch = self.pitch_for(key, offset)

        mode = self._sustain_mode()
        if mode == "gate":
            # 固定长音（轻点也会响满 gate_ms，除非松手时掐断成功）
            ms = max(float(self.opt.duration_ms), float(self.opt.gate_ms))
        elif mode == "auto":
            # ★ 轻点只响一个短音：这就是"按一下就松开"的正常手感
            ms = min(float(self.opt.tap_ms), float(self.opt.gate_ms))
        else:
            ms = float(self.opt.duration_ms)
        lines = [music.note_line(pitch, ms, self.opt.volume)
                 for _ in range(max(1, self.opt.cycle_len))]
        latency = self._send(lines)

        ev = self.recorder.record(key, pitch)
        now = time.monotonic()
        if self.opt.hold:
            # 记下这次按住，交给 tick() 按需加长（auto）或补发
            self._held[key] = _Held(
                event=ev, t0=now, pitch=pitch, last_sent=now,
                next_ms=min(ms * 2.0, float(self.opt.gate_ms)))
            self._active_key = key        # 单音：最后按下的说了算
        else:
            self.recorder.close(ev, self.opt.duration_ms)
        if self.opt.play_preview:
            self._preview_async(pitch, ms if self.opt.hold
                                else self.opt.duration_ms)
        self.ui.update(active_key=key, last_pitch=pitch,
                       last_name=music.pitch_name(pitch),
                       last_hz=music.pitch_to_hz(pitch),
                       latency_ms=latency, note_count=self.recorder.count,
                       modifier=offset)
        self._draw()

    def key_up(self, key: str) -> None:
        """松开琴键。

        ⚠️ 这里有个容易写错的细节：**只有所有键都松开时才发静音**。
        连弹时人的动作往往是"先按下新键，再松开旧键"（手指要有个交接
        过程），如果松开旧键就无脑发一条静音，会把**刚开始响的新音**
        掐掉——听起来就是"切不过去"。所以：
          * 松开的如果是当前发声键、且还有别的键按着 → 立刻把那个音接上；
          * 全部松开 → 才发静音收尾。
        """
        info = self._held.pop(key, None)
        now = time.monotonic()
        if info is not None:
            self.recorder.close(
                info.event,
                min((now - info.t0) * 1000.0, self.opt.max_hold_ms))

        if self._active_key == key:
            # 交接给还按着的键（后按下的优先）
            nxt = next(reversed(self._held), None) if self._held else None
            self._active_key = nxt
            if nxt is not None:
                hold = self._held[nxt]
                span = max(float(hold.next_ms), float(self.opt.tap_ms))
                self._send([music.note_line(hold.pitch, span,
                                            self.opt.volume)], rearm="never")
                hold.last_sent = now
            elif self.opt.cut_silence or self._sustain_mode() == "gate":
                # 什么时候发静音掐断：
                #   * gate 模式：它本身就是"一条长音 + 松手停"，必须掐；
                #   * 或者用户显式开了 --cut（想要干净的断奏）。
                # 默认（auto + 没开 cut）**不发**：音本来就短，
                # 让它自然收尾，下一个音直接接上——连奏时不会有停顿感。
                self._send([music.silence_line()])
        # 松开的不是当前发声键：别的音还在响，绝不能发静音

        if self.ui.active_key == key:
            self.ui.update(active_key=self._active_key or "")
        self._draw()

    def _sustain_mode(self) -> str:
        m = (self.opt.sustain or "").strip().lower()
        return m if m in ("auto", "retrigger", "gate", "off") else "auto"

    def tick(self) -> None:
        """主循环每转一圈调用一次：让按住的音**持续响下去**。

        ``M1006`` 是一次性的"响一声"指令，没有"持续发声"状态，所以只能靠
        不停地发。策略：

        * **auto（默认）**：按下先发一个短音（``tap_ms``，轻点就是这一声），
          如果还按着，就在它快放完时续一条更长的（2 倍、4 倍…直到
          ``gate_ms``）。这样**轻点不会拖尾**，长按又只需要很少几次补发。
        * **gate**：一上来就发 ``gate_ms`` 的长音，松手用静音掐断。
        * **retrigger**：固定间隔补发。

        ⚠️ 补发**不带**开机指令（rearm=never）。如果每条都带
        ``M17``/``M400 S1``/``M1006 S1``，等于每次都把声音重新"起"一次，
        听起来就是哒哒哒的断续声。
        """
        if not self._held:
            return
        mode = self._sustain_mode()
        if mode == "off":
            return
        if self._active_key is None or self._active_key not in self._held:
            return
        info = self._held[self._active_key]
        now = time.monotonic()
        if info.sent_ms >= self.opt.max_hold_ms:
            return                       # 到上限就停，别让电机一直通电

        if mode == "auto":
            # 当前这条快放完时再续（0.75 处接上，避免出现静音缝）
            spent_ms = (now - info.last_sent) * 1000.0
            span = max(float(info.next_ms), float(self.opt.tap_ms))
            if spent_ms < span * 0.75:
                return
            self._send([music.note_line(info.pitch, span, self.opt.volume)],
                       rearm="never")
            info.last_sent = now
            info.sent_ms += spent_ms
            # 下一次更长：2 倍、4 倍…封顶 gate_ms（补发越来越少）
            info.next_ms = min(span * 2.0, float(self.opt.gate_ms))
            return

        if mode == "gate":
            # 长音快放完时续一条（0.75 处接上）
            spent_ms = (now - info.last_sent) * 1000.0
            if spent_ms < self.opt.gate_ms * 0.75:
                return
            self._send([music.note_line(info.pitch, self.opt.gate_ms,
                                        self.opt.volume)], rearm="never")
            info.last_sent = now
            info.sent_ms += spent_ms
            return

        # retrigger
        interval = max(40.0, float(self.opt.sustain_ms)) / 1000.0
        if now - info.last_sent < interval:
            return
        # 音长 = 间隔的 2 倍：新的在旧的播完之前就接上，听不出断点
        span_ms = max(80.0, float(self.opt.sustain_ms) * 2.0)
        self._send([music.note_line(info.pitch, span_ms, self.opt.volume)],
                   rearm="never")
        info.last_sent = now
        info.sent_ms += interval * 1000.0

    def press(self, key: str) -> None:
        """不区分按下/松开的输入后端用这个（按一下 = 一个音）。"""
        self.key_down(key)
        if key in self._held:
            self.key_up(key)

    # ------------------------------------------------------------------ 录制
    def replay(self) -> None:
        """把刚弹过的这一段重放给打印机。"""
        melody = self.recorder.to_melody(self.opt.duration_ms)
        if not melody:
            self._flash_status("还没有弹过，先按 1~7 弹几个音再按 r")
            return
        lines = music.melody_lines(melody, volume=self.opt.volume)
        n = len(melody)
        self._flash_status(f"重放 {n} 个音…")
        # 一次发整段：节奏由固件按 M1006 的时长执行，不会受网络抖动影响
        self._send(lines)
        self.sent += sum(1 for x in lines if x.startswith("M1006 A0 B0"))

    # ------------------------------------------------------------------ 音域
    def shift_octave(self, delta: int) -> None:
        new_oct = max(-3, min(3, self.octave + delta))
        if new_oct == self.octave:
            self._flash_status("已经到八度上限 / 下限了")
            return
        self.octave = new_oct
        self.ui.update(octave_shift=delta)
        self._draw()

    def cycle_scale(self) -> None:
        i = self.scale_keys.index(self.scale.key)
        self.scale = music.SCALES[self.scale_keys[(i + 1) % len(self.scale_keys)]]
        self.octave = 0
        self.ui.update(scale_name=self.scale.name,
                       scale_base=music.pitch_name(self.scale.base),
                       octave_shift=0)
        self._flash_status(f"音域：{self.scale.name}（1 = {self.scale.base}）")
        self._draw()

    # ------------------------------------------------------------------ 显示
    def _flash_status(self, msg: str) -> None:
        """在琴键条上方打印一行临时状态。"""
        self.console.line("  · " + msg)

    def _draw(self) -> None:
        if not self.opt.hud:
            return
        self.ui.update(scale_name=self.scale.name,
                       scale_base=music.pitch_name(self.scale.base),
                       note_count=self.recorder.count,
                       sent_lines=self.sent)
        line = render_hud(self.ui)
        if self.console.supports_ansi and getattr(self, "_hud_drawn", False):
            self.console.cursor_up(1)
            self.console.write(line + "\n")
        else:
            self.console.line(line)
            self._hud_drawn = True

    def banner(self) -> None:
        c = self.console
        c.line("=" * 64)
        c.line("  Bambu Mini Piano —— 用拓竹 A1 mini 弹钢琴")
        c.line("=" * 64)
        link = "已连接" if (self.link and self.link.connected) else "未连接（仅电脑试听）"
        c.line(f"  打印机：{link}")
        if self.link and self.link.connected:
            c.line(f"  序列号：{self.link.serial}")
        c.line(f"  音域  ：{self.scale.name}   1 = "
               f"{music.pitch_name(self.scale.base)}"
               f"（{self.scale.base}）")
        c.line(f"  音量  ：{self.opt.volume}/100   点音时长："
               f"{self.opt.duration_ms:.0f}ms   长音："
               f"{'开' if self.opt.hold else '关'}")
        sus = {"auto": f"轻点 {self.opt.tap_ms:.0f}ms，按住逐步加长"
                       f"（上限 {self.opt.gate_ms:.0f}ms）",
               "retrigger": f"每 {self.opt.sustain_ms:.0f}ms 补发一条",
               "gate": f"单条 {self.opt.gate_ms:.0f}ms 长音，快完时续发",
               "off": "只发一次"}.get(self._sustain_mode(), "?")
        c.line(f"  按住不放：{sus}")
        c.line(f"  试听  ：{self.opt.preview}   输入："
               f"{getattr(self.keyboard, 'name', '?')}")
        c.line("-" * 64)
        self.print_help()

    def print_help(self) -> None:
        c = self.console
        c.line("  1 2 3 4 5 6 7   do re mi fa sol la si")
        c.line("  空格 + 数字     低八度（按住空格再按数字）")
        c.line("  按住不放        持续发声；换键立刻切换，松手即停")
        c.line("  8 / =  升八度     9 / -  降八度     0  切换音域")
        c.line("  r  重放刚才弹的一段             h  帮助     esc/q  退出")
        c.line("-" * 64)

    # ------------------------------------------------------------------ 主循环
    def prepare(self) -> None:
        """开始弹之前的准备工作：开声音、清发送队列。

        为什么不放在第一个按键里做：``M17`` / ``M400 S1`` / ``M1006 S1``
        是三条要等回执的指令，塞进第一个音会让它额外慢几百毫秒，
        听起来就是"第一下不响"。提前做好，第一个键就是零等待。
        """
        if self.link is None or not self.link.connected:
            return
        t0 = time.monotonic()
        try:
            self.link.arm()
            ms = (time.monotonic() - t0) * 1000.0
            self.console.line(f"  声音已就绪（{ms:.0f}ms），可以开始弹了")
        except Exception as e:  # noqa: BLE001
            self.console.line(f"  开声音失败：{e}（弹的时候会再试一次）")

    def run(self) -> int:
        """阻塞运行，直到用户按下 esc / q。返回进程退出码。"""
        self.keyboard = make_input(self.opt.input_backend)
        self.banner()
        can_hold = getattr(self.keyboard, "supports_press_release", False)
        if self.opt.hold and not can_hold:
            self.console.line("  提示：当前输入后端不支持长音，按一下 = 一个音")
        if isinstance(self.keyboard, LineInput):
            self.console.line("  提示：按回车提交。建议 `pip install readchar` "
                              "获得即时响应")
        self.prepare()
        self._draw()

        held_keys: set = set()
        try:
            while not self._quit:
                # 5ms 轮询：这是输入延迟的唯一来源，越小越跟手
                keys = self.keyboard.poll(0.005)
                for k in keys:
                    action = self._EXTRA_CHARS.get(k)
                    if action == "quit":
                        self._quit = True
                    elif action == "oct_up":
                        self.shift_octave(1)
                    elif action == "oct_down":
                        self.shift_octave(-1)
                    elif action == "cycle_scale":
                        self.cycle_scale()
                    elif action == "replay":
                        self.replay()
                    elif action == "help":
                        self.print_help()
                    elif k in KEY_ORDER:
                        if can_hold and self.opt.hold:
                            if k not in held_keys:
                                held_keys.add(k)
                                self.key_down(k)
                        else:
                            self.press(k)
                    # 空格是修饰键（按住 = 低八度），按下本身不发声
                # 松开检测（只有 Win32 后端支持）
                if can_hold and self.opt.hold:
                    for k in list(held_keys):
                        if k not in getattr(self.keyboard, "held", lambda: set())():
                            held_keys.discard(k)
                            self.key_up(k)
                # 空格按下/松开时，把"低八度"状态显示出来
                if self.opt.hud and self.opt.modifier_octave:
                    mod = self.modifier_offset()
                    if mod != self.ui.modifier:
                        self.ui.update(modifier=mod)
                        self._draw()
                # ★ 让按住的音不停往外发（实时弹的核心）
                self.tick()
        except KeyboardInterrupt:
            self.console.line("")
        finally:
            self.shutdown()
        return 0 if self.errors == 0 else 2

    def shutdown(self) -> None:
        """收尾：结束所有长音、让电机断电、关掉播放器。"""
        for k in list(self._held):
            self.key_up(k)
        if self.link is not None and self.link.connected:
            try:
                self.link.finish()
            except Exception as e:  # noqa: BLE001
                log.warning("收尾失败：%s", e)
        if self._player is not None:
            try:
                self._player.close()
            except Exception:  # noqa: BLE001
                pass
        if self.keyboard is not None:
            self.keyboard.close()
        c = self.console
        c.line("-" * 64)
        c.line(f"  共发送 {self.sent} 条发声指令，"
               f"{'失败 ' + str(self.errors) + ' 次' if self.errors else '全部成功'}")
        if self.link:
            dropped = getattr(self.link, "dropped", 0)
            if dropped:
                c.line(f"  因网络拥塞丢弃 {dropped} 条（不影响继续弹）")
            c.line(f"  打印机：{self.link.cfg.host}"
                   f"（重连 {self.link.reconnect_count} 次）")
        c.line("  已退出，电机已断电（M18）。再见！")
