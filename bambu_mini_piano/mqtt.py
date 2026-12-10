"""拓竹（Bambu Lab）局域网 MQTT 客户端 —— 纯标准库，自包含。

这个文件是**本项目唯一的网络层**，不 import 任何第三方包，也不依赖
仓库里的其它项目。整个工程只靠 Python 标准库（socket / ssl / struct /
json / threading）就能跑。

为什么手写 MQTT 而不是用 paho-mqtt
-----------------------------------
只用到 CONNECT / SUBSCRIBE / PUBLISH(QoS0) / PINGREQ 四种报文，加起来不到
一百行；而 paho 是个额外依赖，装不上的时候（比如公司电脑、离线环境）
会很麻烦。乐器这种东西，越少依赖越省事。

连接条件（缺一不可）
--------------------
打印机屏幕 → 设置 → 网络：
  1. **局域网模式（LAN Only）**：必须开启，否则 8883 端口不监听；
  2. **开发者模式（Developer Mode）**：必须开启。

  实测：开发者模式关闭时 ``gcode_line`` 会返回 ``{"err_code": 84033543}``，
  连 ``M400`` 这种空操作都被拒绝；开启后同样的报文立刻变成
  ``{"result": "success", "reason": "success"}``。
  所以"能不能发 G 代码"完全取决于这一个开关。

协议要点
--------
    端口   8883（MQTT over TLS，自签证书，需跳过校验）
    用户名 bblp
    密码   打印机访问码（8 位数字，「网络」页显示）
    请求   device/<序列号>/request
    状态   device/<序列号>/report

用法::

    p = BambuPrinter("192.168.1.50", "12345678")
    p.connect()                       # 自动从证书里取序列号
    p.gcode_line("M1006 S1")          # 下发 G 代码
    p.close()

关于 ``result: success``：它只代表命令**已入队**，不代表动作做完。
要等运动真正完成得再发一条 ``M400``。声音是另一回事——见 play_tune()。

---------------------------------------------------------------------------
署名：MQTT 报文封装、证书取序列号、提示音的重发策略，移植自同一作者
（SCU Maker Org）的 BambuPatch 项目 ``bambupatch/hardware/bambu_mqtt.py``
（MIT License）。这里是**拷贝**而不是 import，本项目因此不依赖它。
---------------------------------------------------------------------------
"""

from __future__ import annotations

import json
import logging
import re
import socket
import ssl
import struct
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

log = logging.getLogger(__name__)

DEFAULT_PORT = 8883
MQTT_USERNAME = "bblp"

# 连接失败时给出的排查清单（CLI 会原样显示给用户）
SETUP_HINT = (
    "请在打印机的触摸屏上检查以下设置：\n"
    "\n"
    "  1. 设置 → 网络 → 局域网模式（LAN Only Mode）\n"
    "     —— 必须开启，否则打印机根本不会开放 8883 端口。\n"
    "\n"
    "  2. 设置 → 网络 → 开发者模式（Developer Mode）\n"
    "     —— 必须开启，否则打印机拒绝执行 G 代码\n"
    "        （会返回 err_code 84033543）。\n"
    "\n"
    "  3. 电脑和打印机必须连在同一个局域网\n"
    "     —— 同一台路由器 / 同一个手机热点下。\n"
    "\n"
    "  4. 访问码就是打印机「网络」页显示的 8 位数字，\n"
    "     请逐位核对。"
)

# ---------------------------------------------------------------------------
# 提示音相关常量
# ---------------------------------------------------------------------------
# 格式抄自拓竹原厂机器生成的 G-code（A1 mini 固件结尾的
# "printer finish sound"）：
#
#     M17                        ; 使能电机
#     M400 S1                    ; 等运动队列清空
#     M1006 S1                   ; ★ 打开声音系统，不发这句就没有任何声音
#     M1006 A0 B0 L100 C37 D10 M100 E37 F10 N100
#     ...
#     M1006 W                    ; 等播放完毕（实测不等）
#
# M1006 的参数：
#     C / E   音高 —— 就是 MIDI 音符号（A1 mini 原厂开机音用 37~49）
#     D / F   时长，单位 10ms
#     L / M / N  音量
#     A / B   第 1 个音位（TTS 会占用，音乐不要碰）
SOUND_HINT = "M1006 S1"
SOUND_TAIL = "M1006 W"
SOUND_ARM = ("M17", "M400 S1", SOUND_HINT)


class BambuError(Exception):
    """连接或通讯失败。"""


# ---------------------------------------------------------------------------
# MQTT 3.1.1 最小报文封装
# ---------------------------------------------------------------------------
def _enc_remaining_length(n: int) -> bytes:
    """MQTT 的变长「剩余长度」编码（每字节 7 位，最高位为续位）。"""
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _enc_str(s: str) -> bytes:
    """2 字节长度前缀 + UTF-8 内容。"""
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def _packet_connect(client_id: str, username: str, password: str,
                    keepalive: int = 60) -> bytes:
    flags = 0x02                      # clean session
    if username:
        flags |= 0x80                 # username flag
    if password:
        flags |= 0x40                 # password flag
    vh = _enc_str("MQTT") + bytes([4]) + bytes([flags]) \
        + struct.pack("!H", keepalive)
    payload = _enc_str(client_id)
    if username:
        payload += _enc_str(username)
    if password:
        payload += _enc_str(password)
    body = vh + payload
    return bytes([0x10]) + _enc_remaining_length(len(body)) + body


def _packet_subscribe(topic: str, packet_id: int, qos: int = 0) -> bytes:
    body = struct.pack("!H", packet_id) + _enc_str(topic) + bytes([qos])
    return bytes([0x82]) + _enc_remaining_length(len(body)) + body


def _packet_publish(topic: str, payload: bytes, qos: int = 0) -> bytes:
    body = _enc_str(topic) + payload
    # QoS0 的 PUBLISH 固定头 = 0x30
    return bytes([0x30]) + _enc_remaining_length(len(body)) + body


PINGREQ = b"\xc0\x00"


def _recv_exact(sock: ssl.SSLSocket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise BambuError("连接被打印机断开")
        buf += chunk
    return buf


def _recv_packet(sock: ssl.SSLSocket):
    """读一个完整的 MQTT 报文，返回 (首字节, 剩余数据)。"""
    first = _recv_exact(sock, 1)[0]
    mult, length = 1, 0
    while True:
        b = _recv_exact(sock, 1)[0]
        length += (b & 0x7F) * mult
        if not (b & 0x80):
            break
        mult *= 128
        if mult > 128 ** 4:
            raise BambuError("MQTT 报文长度非法")
    data = _recv_exact(sock, length) if length else b""
    return first, data


# ---------------------------------------------------------------------------
# 序列号提取
# ---------------------------------------------------------------------------
_SERIAL_RE = re.compile(rb"(0[0-9A-Z]{14})")


def serial_from_cert(der: bytes) -> str:
    """从打印机自签证书里提取序列号（A1 mini 的 CN 里带着）。"""
    m = _SERIAL_RE.search(der or b"")
    return m.group(1).decode("ascii") if m else ""


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------
class BambuPrinter:
    """一台拓竹打印机的 MQTT 连接。

    典型用法::

        p = BambuPrinter("192.168.1.50", "12345678")
        p.connect()
        print(p.status.get("gcode_state"))    # IDLE
        p.gcode_line("M1006 S1")
        p.close()

    也可以当上下文管理器：``with BambuPrinter(...) as p: ...``
    """

    def __init__(self, host: str, access_code: str, serial: str = "",
                 port: int = DEFAULT_PORT, timeout: float = 8.0,
                 on_status: Optional[Callable[[Dict[str, Any]], None]] = None):
        self.host = (host or "").strip()
        self.access_code = (access_code or "").strip()
        self.serial = (serial or "").strip()
        self.port = int(port)
        self.timeout = float(timeout)
        self.on_status = on_status

        self.status: Dict[str, Any] = {}
        self.info: Dict[str, Any] = {}

        self._sock: Optional[ssl.SSLSocket] = None
        self._reader: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.RLock()
        # 保护 socket 写入：多线程同时 sendall 会撕碎 MQTT 字节流
        self._send_lock = threading.Lock()
        self._seq = 0
        self._pid = 0
        self._replies: Dict[str, Dict[str, Any]] = {}
        self._connected = False

    # ------------------------------------------------------------------ 连接
    @property
    def connected(self) -> bool:
        return self._connected

    def connect(self) -> "BambuPrinter":
        if not self.host:
            raise BambuError("未填写打印机 IP 地址")
        if not self.access_code:
            raise BambuError("未填写访问码（打印机「网络」页里的 8 位数字）")

        ctx = ssl._create_unverified_context()   # 打印机是自签证书
        try:
            raw = socket.create_connection((self.host, self.port),
                                           timeout=self.timeout)
        except socket.timeout as e:
            raise BambuError(
                f"连接 {self.host}:{self.port} 超时，打印机没有响应。\n"
                f"{SETUP_HINT}") from e
        except OSError as e:
            raise BambuError(f"无法连接到 {self.host}:{self.port}：{e}") from e

        try:
            raw.settimeout(self.timeout)
            # ★ 实时性的关键一步：关掉 Nagle 算法。
            # Nagle 会把小包攒起来等"够大再发"，对我们这种每条几十字节的
            # 发声指令来说，等于凭空加上 0~40ms 的抖动。弹琴时手感发木，
            # 多半就是它。MQTT 自己是有序可靠传输，不需要 TCP 再帮我们攒包。
            try:
                raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            sock = ctx.wrap_socket(raw, server_hostname=self.host)
        except Exception as e:  # noqa: BLE001
            raw.close()
            raise BambuError(f"TLS 握手失败：{e}") from e

        # 顺手从证书里取序列号（用户没填时很有用）
        if not self.serial:
            try:
                self.serial = serial_from_cert(sock.getpeercert(binary_form=True))
            except Exception:  # noqa: BLE001
                pass
        if not self.serial:
            sock.close()
            raise BambuError(
                "已连上打印机，但无法从它的证书里读出序列号。\n"
                "请确认这是一台拓竹（Bambu Lab）打印机。")

        self._sock = sock
        sock.settimeout(self.timeout)

        # ---- MQTT CONNECT ----
        client_id = f"bm_piano_{int(time.time() * 1000) % 10 ** 9}"
        try:
            sock.sendall(_packet_connect(client_id, MQTT_USERNAME,
                                         self.access_code))
            first, data = _recv_packet(sock)
        except socket.timeout as e:
            sock.close()
            raise BambuError("MQTT 握手超时：打印机无响应") from e

        if first >> 4 != 2:                       # 期望 CONNACK(0x20)
            sock.close()
            raise BambuError(f"MQTT 握手返回异常报文：0x{first:02X}")

        rc = data[1] if len(data) >= 2 else 255
        if rc != 0:
            sock.close()
            hints = {
                1: "协议版本不被支持",
                4: "访问码不正确",
                5: "打印机拒绝接入（未授权）",
            }
            raise BambuError(
                f"打印机拒绝连接（返回码 {rc}）：{hints.get(rc, '未知错误')}")

        self._connected = True
        self._stop.clear()
        self._reader = threading.Thread(target=self._read_loop, daemon=True,
                                        name="bambu-mqtt")
        self._reader.start()

        # 订阅状态主题
        self._subscribe(f"device/{self.serial}/report")

        # ---- 确认连接真正稳定 ----
        # 只发完 SUBSCRIBE 还不够：reader 线程可能刚启动就因异常退出，
        # 此时 self._connected 会在后台被置回 False，后续所有指令都会被
        # publish_json() 直接拒绝。所以这里必须实际收到一次状态推送才算连上。
        try:
            self.request_status()
        except BambuError as e:
            self.close()
            raise BambuError(
                "与打印机的连接刚建立就断开了。\n"
                "常见原因：打印机同时只接受一个 MQTT 会话，"
                "请关掉 Bambu Studio / 手机 App / 另一个本程序的窗口后重试。"
            ) from e
        deadline = time.time() + 8.0
        while time.time() < deadline:
            if not (self._reader and self._reader.is_alive()):
                raise BambuError("与打印机的连接建立后立即断开，请重试")
            if self.status:
                break
            time.sleep(0.1)
        else:
            raise BambuError(
                "已连上打印机但收不到状态推送。\n"
                "请确认打印机已开启「局域网模式」和「开发者模式」。")

        log.info("已连接拓竹 %s（序列号 %s，状态 %s）",
                 self.host, self.serial,
                 self.status.get("gcode_state", "?"))
        return self

    def _subscribe(self, topic: str) -> None:
        with self._lock:
            self._pid += 1
            pid = self._pid
            with self._send_lock:
                self._sock.sendall(_packet_subscribe(topic, pid))

    # ------------------------------------------------------------- 收报文
    def _read_loop(self) -> None:
        sock = self._sock
        last_ping = time.time()
        while not self._stop.is_set() and sock is not None:
            try:
                sock.settimeout(1.0)
                first, data = _recv_packet(sock)
            except socket.timeout:
                # 空闲时定期发心跳，避免被打印机踢掉
                if time.time() - last_ping > 25:
                    try:
                        with self._send_lock:
                            sock.sendall(PINGREQ)
                        last_ping = time.time()
                    except OSError:
                        break
                continue
            except (BambuError, OSError):
                break

            ptype = first >> 4
            if ptype == 3:                       # PUBLISH
                self._handle_publish(data)
            elif ptype == 13:                    # PINGRESP
                last_ping = time.time()
            # SUBACK(9) / PUBACK(4) 等无需处理

        self._connected = False
        log.info("拓竹 MQTT 连接已断开")

    def _handle_publish(self, data: bytes) -> None:
        try:
            tlen = struct.unpack("!H", data[:2])[0]
            payload = data[2 + tlen:]
            obj = json.loads(payload.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return
        if not isinstance(obj, dict):
            return

        # 状态下发
        p = obj.get("print")
        if isinstance(p, dict):
            if p.get("command") == "push_status":
                with self._lock:
                    self.status.update(p)
                if self.on_status:
                    try:
                        self.on_status(dict(p))
                    except Exception:  # noqa: BLE001
                        pass
            # 命令回执（带 sequence_id）
            sid = p.get("sequence_id")
            if sid is not None and p.get("command") != "push_status":
                with self._lock:
                    self._replies[str(sid)] = p
                    # 直发模式（publish_gcode）不等回执，也就不会有人来取。
                    # 不清理的话这个字典会一直涨，弹半小时能攒上万条。
                    # 只留最近 128 条：等回执的那些命令用的都是新 seq，
                    # 早就不需要的旧回执丢掉没有影响。
                    while len(self._replies) > 128:
                        self._replies.pop(next(iter(self._replies)), None)

        # 版本信息
        info = obj.get("info")
        if isinstance(info, dict):
            with self._lock:
                self.info.update(info)

    # ------------------------------------------------------------- 发命令
    def publish_json(self, topic: str, obj: Dict[str, Any]) -> None:
        if not self._connected or self._sock is None:
            raise BambuError("尚未连接打印机")
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        # 关键：不同线程可能**同时**发指令（比如弹琴的线程 + 提示音），
        # sendall 并发会把 MQTT 字节流撕碎，导致后面的指令被打印机丢弃
        # —— 表现为"偶尔没声音/某一步没执行"。
        with self._send_lock:
            if self._sock is None:
                raise BambuError("尚未连接打印机")
            self._sock.sendall(_packet_publish(topic, body))

    def _next_seq(self) -> str:
        with self._lock:
            self._seq += 1
            return str(self._seq)

    def _send(self, obj: Dict[str, Any]) -> None:
        self.publish_json(f"device/{self.serial}/request", obj)

    def gcode_line(self, gcode: str, wait: float = 2.0
                   ) -> Optional[Dict[str, Any]]:
        """下发一条 G 代码（可含 \\n 发多行），返回打印机回执或 None（超时）。

        注意：返回 success 只代表已入队。要让运动真正做完，
        再发一次 `M400` 或自行等待。
        """
        sid = self._next_seq()
        self._send({"print": {"sequence_id": sid,
                              "command": "gcode_line",
                              "param": gcode}})
        t0 = time.time()
        while time.time() - t0 < wait:
            with self._lock:
                rep = self._replies.pop(sid, None)
            if rep is not None:
                return rep
            time.sleep(0.02)
        return None

    def gcode_ok(self, gcode: str, wait: float = 2.0) -> bool:
        """下发并判断是否 success。"""
        rep = self.gcode_line(gcode, wait=wait)
        return bool(rep and rep.get("result") == "success")

    def publish_gcode(self, gcode: str) -> float:
        """★ 直发：只把指令推给打印机，**不等回执**，返回耗时（秒）。

        这是"实时响应"用的路径。区别在于：
          * ``gcode_line`` 发完会一直等打印机回 ``result: success``
            （一个来回通常 5~30ms，网络差时更久），弹琴时每个音都等一次，
            手感立刻变木；
          * 这里发完就返回，MQTT 是 QoS0，本来就"发出即完成"。

        代价：**拿不到执行结果**。发声指令漏一条的后果只是少一个音，
        不会让机器乱动，所以这个取舍对乐器是划算的；需要确认结果的
        动作（收尾 M18、连接测试）仍然走 ``gcode_line``。
        """
        t0 = time.time()
        self._send({"print": {"sequence_id": self._next_seq(),
                              "command": "gcode_line",
                              "param": gcode}})
        return time.time() - t0

    def measure_latency(self, rounds: int = 5) -> dict:
        """测一次"发给打印机 -> 收到回执"的往返时间（毫秒）。

        用 ``M400``（等运动队列清空）当探针：它对空闲的机器是无害的空操作，
        但打印机仍会回一条 ``result: success``，正好用来量 RTT。
        """
        samples: List[float] = []
        for _ in range(max(1, int(rounds))):
            t0 = time.time()
            rep = self.gcode_line("M400", wait=3.0)
            if rep is None:
                continue
            samples.append((time.time() - t0) * 1000.0)
        if not samples:
            return {"rounds": 0, "min": 0.0, "avg": 0.0, "max": 0.0}
        return {
            "rounds": len(samples),
            "min": min(samples),
            "avg": sum(samples) / len(samples),
            "max": max(samples),
        }

    # ------------------------------------------------------------- 提示音
    def play_tune(self, lines: Sequence[str], *, gap: float = 0.28,
                  progress: Optional[Callable[[int, int], None]] = None
                  ) -> int:
        """让打印机播放一段旋律，返回重发过的条数。

        几个实测出来的要点，都体现在这里：
          * 必须先发 ``M1006 S1`` 打开声音，否则一个音都不出；
          * ``M1006 W`` / ``M400`` **都不会等声音播完**（它们只管运动队列），
            所以节奏只能靠这里逐条 ``time.sleep`` 控制；
          * 单条回执偶发 ``result=fail``，但声音往往照常会响，
            所以对 fail 的条目补发一次，**不**以回执判定成败；
          * 每条之间留 ``gap`` 秒，保证前一个音放完再发下一个。

        只在打印机空闲时调用：打印过程中播放会盖掉进度提示音。
        """
        if not self.connected:
            raise BambuError("尚未连接打印机")
        state = str(self.status.get("gcode_state", "") or "")
        if state in ("RUNNING", "PAUSE", "PREPARE"):
            raise BambuError(
                f"打印机正在工作（{state}），此时不便播放提示音。")

        lines = tuple(lines)
        retried = 0
        for i, g in enumerate(lines, 1):
            rep = self.gcode_line(g, wait=gap * 0.6)
            if rep is not None and rep.get("result") != "success":
                # 回执丢了，补发一次（声音事件重发无害）
                self.gcode_line(g, wait=gap * 0.6)
                retried += 1
            if g.startswith("M1006 A") and i < len(lines):
                time.sleep(gap)          # 让这个音放完再发下一个
            if progress:
                try:
                    progress(i, len(lines))
                except Exception:  # noqa: BLE001
                    pass
        return retried

    def request_status(self) -> None:
        """请求完整状态（pushall）。"""
        self._send({"pushing": {"sequence_id": self._next_seq(),
                                "command": "pushall"}})

    def request_version(self) -> None:
        self._send({"info": {"sequence_id": self._next_seq(),
                             "command": "get_version"}})

    def wait_status(self, timeout: float = 6.0) -> Dict[str, Any]:
        """等到至少收到一次状态。"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.status:
                break
            time.sleep(0.05)
        return dict(self.status)

    # ------------------------------------------------------------------ 关闭
    def close(self) -> None:
        self._stop.set()
        sock = self._sock
        self._sock = None
        self._connected = False
        if sock is not None:
            try:
                sock.sendall(bytes([0xE0, 0x00]))    # DISCONNECT
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()
        return False


def probe(host: str, access_code: str, serial: str = "",
          timeout: float = 8.0) -> tuple:
    """测试能否连上打印机，返回 ``(ok, message, client)``。

    成功时 ``client`` 是**没关掉**的连接，可以直接复用发指令；失败时
    一定关闭，不留垃圾会话。调用方用完记得 ``client.close()``。
    """
    p = BambuPrinter(host, access_code, serial, timeout=timeout)
    try:
        p.connect()
        return True, "连接成功", p
    except BambuError as e:
        p.close()
        return False, str(e), None
    except Exception as e:  # noqa: BLE001
        p.close()
        return False, f"{type(e).__name__}: {e}", None
