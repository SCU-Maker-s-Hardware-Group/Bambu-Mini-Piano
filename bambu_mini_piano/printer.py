"""与 A1 mini 的连接：本项目自己的发声通道。

依赖关系（全部在本项目内部）
----------------------------
    settings.py  打印机 IP / 访问码（config.json）
    mqtt.py      拓竹局域网 MQTT 客户端（纯标准库）
    printer.py   ← 你在这里：把两者接起来，提供"发一段音"的能力

对外只暴露 ``PrinterLink`` 一个类：

    link = PrinterLink(PrinterConfig(host, code))
    link.connect()
    link.arm()                       # 开声音（一次就够，建议启动时做）
    link.send_now(["M1006 ..."])     # ★ 立即返回，不阻塞
    link.finish()                    # 收尾：M1006 W + M18
    link.close()

实时性：为什么按键线程一点都不能卡
----------------------------------
弹琴对手感的要求很朴素——**按下到出声之间不要有多余的等待**。
所以这条链路做了三件事：

1. **不等回执**：发声指令用 ``publish_gcode`` 直发（QoS0），发完就返回。
   等回执要多花 5~30ms，还会把后续按键一起堵住。
2. **不在按键线程里碰网络**：所有发送走一个后台线程 + 队列。
   按键回调只是 ``put_nowait``，耗时在微秒级；即使某一刻 socket 卡了，
   松手检测也不会被拖慢。
3. **连接时关掉 Nagle**（在 mqtt.py 里），避免小包被攒起来。

另外"开声音"（M17 / M400 S1 / M1006 S1）要提前用 ``arm()`` 做完，
否则**第一个音**会额外背上三个来回的延迟。
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from typing import Any, Dict, List, Optional

from .mqtt import SETUP_HINT, BambuError, BambuPrinter
from .settings import ConfigError, PrinterConfig

log = logging.getLogger(__name__)

# 兼容旧名字：对外统一用 PianoError
PianoError = BambuError


class PrinterLink:
    """一台打印机的声音通道。"""

    # 掉线后最多自动重连几次
    _MAX_RECONNECT = 3
    # 发送队列上限。弹得再快也远用不到这么多；真堆满了说明网络卡了，
    # 此时宁可丢音也不要让按键线程阻塞（阻塞的直接后果是"松手不响"）。
    _QUEUE_MAX = 512
    # 一次最多把多少条指令合并成一个 MQTT 消息发出去
    _BATCH_MAX = 16

    # ---- 重新开声音的策略 ----
    # 实测反馈：只在启动时发一次 M1006 S1，会出现"只响一声，后面全哑"。
    # 原因有两层：
    #   1. M1006 是靠**步进电机通电振动**发声的，电机被释放后指令仍然
    #      返回 success，但一个音都发不出来 —— 所以要 M17 通电；
    #   2. 固件在一次发声结束后会关掉声音通路，所以要重发 M1006 S1。
    #
    # 但每条都发全套代价很高（实测等回执 82ms，而只发 M1006 S1 只要 21ms）：
    # M400 S1 要等固件队列，是最贵的那条。所以默认改成"聪明地补"：
    #   "smart" 每条带 M1006 S1；**只在闲置超过 idle_s 秒后**才补 M17
    #          （电机长时间不发声会被释放，那时才需要重新通电）。默认。
    #   "full"  每条都带 M17 + M400 S1 + M1006 S1（最保险，也最慢）
    #   "sound" 每条只带 M1006 S1
    #   "never" 只在开始时开一次（会复现"只响一声"）
    REARM_SMART = "smart"
    REARM_SOUND = "sound"
    REARM_FULL = "full"
    REARM_NEVER = "never"

    # 闲置多久后认为电机可能已被释放（需要重新 M17）
    MOTOR_IDLE_S = 2.5
    # 看门狗多久检查一次连接
    _WATCHDOG_S = 4.0

    def __init__(self, cfg: PrinterConfig, *, rearm: str = REARM_SMART):
        cfg.validate()                 # 参数不全就早点报错，别等到连的时候
        self.cfg = cfg.normalized()
        self.rearm = (rearm or self.REARM_SMART).strip().lower()
        if self.rearm not in (self.REARM_SMART, self.REARM_SOUND,
                              self.REARM_FULL, self.REARM_NEVER):
            self.rearm = self.REARM_SMART
        self._client: Optional[BambuPrinter] = None
        # 串行化"发命令 + 等回执"，避免两个线程同时改回执字典
        self._send_lock = threading.RLock()
        self._armed = False            # 是否已发过 M17 / M1006 S1
        self._closed = False
        self.reconnect_count = 0

        # ---- 后台发送线程 ----
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue(
            maxsize=self._QUEUE_MAX)
        self._sender: Optional[threading.Thread] = None
        self._sender_error = ""
        self.dropped = 0               # 丢弃的音数（队列满时）
        self.last_send_ms = 0.0        # 最近一次实际发送耗时（毫秒）
        self.sent_batches = 0          # 实际发出去的 MQTT 消息数
        self._last_send_at = 0.0       # 上次实际发出的时刻（判断电机是否已释放）
        self._watchdog: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ 连接
    @property
    def connected(self) -> bool:
        return bool(self._client and self._client.connected)

    @property
    def client(self) -> Optional[BambuPrinter]:
        return self._client

    @property
    def serial(self) -> str:
        return getattr(self._client, "serial", "") or self.cfg.serial

    @property
    def status(self) -> Dict[str, Any]:
        return dict(self._client.status) if self._client else {}

    def connect(self) -> "PrinterLink":
        """建立连接并启动后台线程（已连则直接返回）。

        握手偶发失败（打印机同一时刻只收一个会话，或固件刚处理完上一条
        连接），所以这里自动重试两次再放弃——比让用户手动重跑友好得多。
        """
        if self._closed:
            raise BambuError("连接已关闭，不能再用")
        if self.connected:
            return self
        last: Optional[Exception] = None
        for attempt in range(1, 3):
            try:
                self._client = BambuPrinter(
                    self.cfg.host, self.cfg.access_code, self.cfg.serial,
                    port=self.cfg.port, timeout=self.cfg.timeout).connect()
                break
            except Exception as e:  # noqa: BLE001
                last = e
                if self._client is not None:
                    try:
                        self._client.close()
                    except Exception:  # noqa: BLE001
                        pass
                self._client = None
                if attempt < 2:
                    log.warning("连接失败，1 秒后重试：%s", e)
                    time.sleep(1.0)
        else:
            raise BambuError(str(last) if last else "连接失败")
        self._armed = False
        self._start_sender()
        return self

    def _start_sender(self) -> None:
        if self._sender is not None and self._sender.is_alive():
            return
        self._sender = threading.Thread(target=self._send_loop, daemon=True,
                                        name="bmp-sender")
        self._sender.start()
        self._start_watchdog()

    def _start_watchdog(self) -> None:
        """后台守着连接：掉线就提前接回来，别等用户按下第一个键才发现。

        为什么需要它：拓竹的 MQTT 会话闲置一段时间后可能被打印机断开。
        如果不管，用户按下第一个键时才触发重连——TLS 握手 + MQTT 登录
        要 1~3 秒，听感就是"第一个音敲了很久才响"。
        有了看门狗，重连发生在你没弹的时候，按键依旧是即时的。
        """
        if self._watchdog is not None and self._watchdog.is_alive():
            return
        self._watchdog = threading.Thread(target=self._watch_loop, daemon=True,
                                          name="bmp-watchdog")
        self._watchdog.start()

    def _watch_loop(self) -> None:
        while True:
            time.sleep(self._WATCHDOG_S)
            if self._closed:
                return
            if self.connected:
                continue
            try:
                log.info("检测到打印机连接已断开，后台重连…")
                self._ensure()
                log.info("后台重连完成（%s）", self.serial)
            except Exception as e:  # noqa: BLE001
                log.warning("后台重连失败：%s", e)

    def _send_loop(self) -> None:
        """后台线程：从队列取指令，**把同一瞬间的几条合并成一个消息**直发。

        为什么合并：连续快速按键时，如果一条一条发，几十毫秒内会打出
        十几个 MQTT 消息，打印机的命令处理跟不上就会丢——表现就是
        "按了没反应"。合并成一条（多行 param）后，固件按顺序逐条执行，
        和原厂 G-code 里一整段 M1006 的形态完全一致，最稳。

        单按一个键时批次只有一条，不会额外增加延迟。
        """
        while True:
            first = self._queue.get()
            if first is None:              # 退出信号
                self._queue.task_done()
                return

            batch = [first]
            stop_after = False
            while len(batch) < self._BATCH_MAX:
                try:
                    nxt = self._queue.get_nowait()
                except queue.Empty:
                    break
                self._queue.task_done()    # 立刻配平这一条
                if nxt is None:
                    stop_after = True      # 发完这批再退出
                    break
                batch.append(nxt)

            try:
                if not self.connected:
                    self._ensure()
                # ★ 整批只在**开头**开一次声音。
                # 同一条消息里的指令是连续执行的，中途再发 M1006 S1 会把
                # 前一个还没放完的音掐掉。原厂 G-code 也是一段声音只开一次。
                mode = self.REARM_NEVER
                for _lines, m in batch:
                    if m == self.REARM_FULL:
                        mode = self.REARM_FULL
                        break
                    if m == self.REARM_SOUND:
                        mode = self.REARM_SOUND
                payload_lines = self._rearm_lines(mode)
                for lines, _m in batch:
                    payload_lines.extend(lines)
                payload = "\n".join(payload_lines)
                t0 = time.time()
                self._client.publish_gcode(payload)
                self.last_send_ms = (time.time() - t0) * 1000.0
                self._last_send_at = time.time()
                self.sent_batches += 1
                self._sender_error = ""
            except Exception as e:  # noqa: BLE001
                self._sender_error = f"{type(e).__name__}: {e}"
                log.warning("发送失败：%s", self._sender_error)
            finally:
                self._queue.task_done()    # 对应 first
            if stop_after:
                return

    def _ensure(self) -> None:
        """保证在线；掉线时重连几次。"""
        if self.connected:
            return
        last: Optional[Exception] = None
        for attempt in range(1, self._MAX_RECONNECT + 1):
            try:
                log.warning("打印机连接断开，第 %d 次重连…", attempt)
                self._client = BambuPrinter(
                    self.cfg.host, self.cfg.access_code, self.cfg.serial,
                    port=self.cfg.port,
                    timeout=self.cfg.timeout).connect()
                self._armed = False
                self.reconnect_count += 1
                log.info("重连成功（%s）", self.serial)
                self.arm()                # 重连后声音要重新打开
                return
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(0.4 * attempt)
        raise BambuError(
            f"与打印机的连接已断开，重连失败：{last}\n{SETUP_HINT}")

    def disconnect(self) -> None:
        """主动断开（先停发送线程，再把队列里的音发完）。"""
        self._stop_sender(drain=True)
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass
        self._client = None
        self._armed = False

    def _stop_sender(self, drain: bool = True) -> None:
        t = self._sender
        if t is None:
            return
        self._sender = None
        try:
            if drain:
                self._queue.put(None, timeout=1.0)   # 排在已有指令后面
            else:
                try:
                    self._queue.put_nowait(None)
                except queue.Full:
                    pass
        except queue.Full:
            pass
        t.join(timeout=3.0)

    def close(self) -> None:
        self.disconnect()
        self._closed = True

    # ------------------------------------------------------------------ 状态
    def print_state(self) -> str:
        """打印机当前状态：IDLE / RUNNING / PAUSE / PREPARE / FINISH…"""
        return str(self.status.get("gcode_state", "") or "")

    def busy_reason(self) -> Optional[str]:
        """打印机正在工作时返回中文说明，空闲时返回 None。

        打印中弹琴会盖掉打印机的进度提示音，也可能和运动指令抢资源，
        所以这里给调用方一个提示（不强制阻断）。
        """
        st = self.print_state()
        zh = {"RUNNING": "正在打印", "PAUSE": "处于暂停",
              "PREPARE": "正在准备（预热 / 调平）"}
        if st in zh:
            return f"打印机{zh[st]}（{st}）"
        return None

    # ------------------------------------------------------------------ 发送
    def arm(self, *, wait: float = 2.0, force: bool = False) -> None:
        """打开声音系统（``M17`` + ``M400 S1`` + ``M1006 S1``）。

        建议在开始弹之前调用一次，这样第一个音不用等三个来回。
        ``force=True`` 时即使已经 armed 也再发一遍（固件在某些情况下
        会把声音通路关掉，重发是安全的）。
        """
        if not self.connected:
            return
        if self._armed and not force:
            return
        from .music import arm_lines
        with self._send_lock:
            if self._armed and not force:
                return
            for line in arm_lines():
                try:
                    self._client.gcode_line(line, wait=wait)
                except Exception as e:  # noqa: BLE001
                    log.warning("开声音失败（%s）：%s", line, e)
            self._armed = True
        log.info("已打开打印机声音系统")

    def _rearm_lines(self, mode: Optional[str] = None) -> List[str]:
        """按策略返回"开始发声前要补发的指令"。

        smart 模式只补 ``M1006 S1``，闲置久了才补 ``M17``：这样每条消息
        的固件开销从 ~82ms 降到 ~21ms，首音明显更快。
        """
        m = (mode or self.rearm or "").strip().lower()
        if m == self.REARM_FULL:
            from .music import arm_lines
            return arm_lines()
        if m == self.REARM_SMART:
            idle = time.time() - (self._last_send_at or 0.0)
            out = []
            if idle >= self.MOTOR_IDLE_S:
                out.append("M17")        # 闲置久了，电机可能已释放
            out.append("M1006 S1")
            return out
        if m in (self.REARM_SOUND, "", "auto", "always"):
            return ["M1006 S1"]
        return []

    def send_now(self, lines: List[str], *, wait: float = 0.0,
                 rearm: Optional[str] = None) -> float:
        """★ 立即返回：把指令丢进发送队列，由后台线程直发。

        返回入队耗时（毫秒），正常在 0.1ms 以内——这个函数**几乎不耗时**，
        所以可以放心在按键回调里调用。

        ``rearm`` 覆盖本实例的重开声音策略：
            ``"sound"`` 每次发声前补 ``M1006 S1``（默认）
            ``"full"``  补 ``M17`` + ``M400 S1`` + ``M1006 S1``
            ``"never"`` 只在开始时开一次
        """
        if self._closed:
            raise BambuError("连接已关闭")
        payload_lines = [ln for ln in lines if ln.strip()]
        if not payload_lines:
            return 0.0
        if not self.connected:
            self._ensure()

        # 还没开声音：阻塞补一次，否则第一个音没声
        if not self._armed:
            self.arm()

        mode = (rearm or self.rearm or "").strip().lower()
        if mode not in (self.REARM_FULL, self.REARM_SOUND, self.REARM_NEVER):
            mode = self.REARM_SOUND

        t0 = time.time()
        item = (payload_lines, mode)
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            # 队列满了 = 网络卡住了。丢音也比卡住按键线程好。
            self.dropped += 1
            try:
                # 给一次短暂的喘息机会，还满就真丢
                self._queue.put(item, timeout=0.05)
            except queue.Full:
                log.warning("发送队列已满，丢弃一条发声指令")
        return (time.time() - t0) * 1000.0

    def send_sync(self, lines: List[str], *, wait: float = 2.0) -> bool:
        """同步发送并等回执（收尾、连接测试这类"要确认"的动作才用它）。"""
        if not self.connected:
            raise BambuError("打印机未连接")
        with self._send_lock:
            rep = self._client.gcode_line("\n".join(lines), wait=wait)
        return bool(rep and rep.get("result") == "success")

    def flush(self, timeout: float = 3.0) -> bool:
        """等队列里的指令都发出去（退出前 / 换音域后想确认时用）。"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self._queue.empty() and self._queue.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return False

    def finish(self, *, release: bool = True, wait: float = 1.0) -> None:
        """收尾：先把队列发完，再发 ``M1006 W`` + ``M18``。

        项目结束时一定要调：M1006 之后电机一直带电流会持续发热，M18 让
        电机回到休息状态。断开连接前也会自动调用一次。
        """
        if not self.connected or not self._armed:
            return
        self.flush(timeout=2.0)
        from .music import SOUND_RELEASE, SOUND_TAIL
        lines = [SOUND_TAIL] + ([SOUND_RELEASE] if release else [])
        try:
            self.send_sync(lines, wait=wait)
        except Exception as e:  # noqa: BLE001
            log.warning("收尾指令发送失败：%s", e)
        self._armed = False

    # ------------------------------------------------------------------ 试听
    def play_sequence(self, lines: List[str], *, gap: float = 0.0) -> None:
        """逐条播放一段指令（自检 / 演示用），保证节拍正确。

        ``M1006 W`` 不会等声音放完，所以只能电脑端自己等。
        """
        from .music import SOUND_RELEASE, SOUND_TAIL

        self._ensure()
        self.arm()
        for ln in lines:
            if ln in (SOUND_TAIL, SOUND_RELEASE):
                continue
            self.send_now([ln])
            if ln.startswith("M1006 A0 B0"):
                try:
                    d = int(ln.split(" D")[1].split()[0])
                    time.sleep(d * 0.010 + gap)
                except (IndexError, ValueError):
                    time.sleep(gap)
        self.finish()


# ---------------------------------------------------------------------------
# 连接测试（--setup / --test 用）
# ---------------------------------------------------------------------------
def probe(cfg: PrinterConfig) -> tuple:
    """测试连接，返回 ``(ok, message)``。不保留连接，测完就关。"""
    try:
        cfg.validate()
    except ConfigError as e:
        return False, str(e)
    link = PrinterLink(cfg)
    try:
        link.connect()
        st = link.print_state() or "未知"
        fw = ""
        try:
            mods = link.client.info.get("module") or []
            for m in mods:
                if isinstance(m, dict) and m.get("name") == "ota":
                    fw = str(m.get("sw_ver", ""))
                    break
        except Exception:  # noqa: BLE001
            pass
        msg = f"连接成功：序列号 {link.serial}，状态 {st}"
        if fw:
            msg += f"，固件 {fw}"
        reason = link.busy_reason()
        if reason:
            msg += f"\n注意：{reason}，此时弹琴会盖掉打印进度提示音。"
        return True, msg
    except Exception as e:  # noqa: BLE001
        return False, str(e)
    finally:
        link.close()
