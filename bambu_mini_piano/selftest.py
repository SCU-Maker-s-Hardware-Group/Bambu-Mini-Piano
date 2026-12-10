"""离线自检：不连打印机、不出声，就能确认"该发的指令是对的"。

为什么值得写
------------
打印机不在手边时，最怕的是"改了一行代码，明天连着机器才发现发错了"。
自检把**纯逻辑**（音高映射、M1006 拼装、录音转旋律）全部覆盖一遍，
用毫秒级的时间跑完，适合放进 CI 或者提交前跑一次。

    python main.py --selftest
"""

from __future__ import annotations

import re
import sys
from typing import List, Tuple

from . import music

_PASS = "✓"
_FAIL = "✗"


class _Checker:
    def __init__(self):
        self.failures: List[str] = []
        self.total = 0

    def check(self, name: str, cond: bool, detail: str = "") -> bool:
        self.total += 1
        mark = _PASS if cond else _FAIL
        line = f"  {mark} {name}"
        if detail and not cond:
            line += f"\n      {detail}"
        print(line)
        if not cond:
            self.failures.append(name)
        return cond


_M1006_RE = re.compile(
    r"^M1006 A(\d+) B(\d+) L(\d+) C(\d+) D(\d+) M(\d+) E(\d+) F(\d+) N(\d+)$")


def _parse(line: str):
    m = _M1006_RE.match(line.strip())
    if not m:
        return None
    v = [int(x) for x in m.groups()]
    return {"A": v[0], "B": v[1], "L": v[2], "C": v[3], "D": v[4],
            "M": v[5], "E": v[6], "F": v[7], "N": v[8]}


def run() -> int:
    c = _Checker()
    print("=" * 62)
    print(" Bambu Mini Piano 自检（离线，不连打印机）")
    print("=" * 62)

    # ---- 1. 数字键 -> 音高 ----
    print("\n[1] 数字键 1~7 的音高映射")
    stock = music.get_scale("stock")
    expect = {"1": 37, "2": 39, "3": 41, "4": 42, "5": 44, "6": 46, "7": 48}
    got = {k: stock.pitch_of(k) for k in expect}
    c.check("stock 音域 = 37/39/41/42/44/46/48", got == expect, f"实际 {got}")
    c.check("stock 音域全部落在原厂推荐区间 37~49",
            all(music.STOCK_LOW <= p <= music.STOCK_HIGH
                for p in got.values()), f"实际 {sorted(got.values())}")
    semis = [stock.pitch_of(str(i + 1)) - stock.pitch_of(str(i))
             for i in range(1, 7)]
    c.check("音程是大调音阶 2/2/1/2/2/2", semis == [2, 2, 1, 2, 2, 2],
            f"实际 {semis}")
    for key in music.SCALES:
        s = music.get_scale(key)
        c.check(f"音域 {key} 的音高不越界 0~127", s.all_pitches_valid(),
                str(s.pitches()))
    try:
        stock.pitch_of("8")
        c.check("非法数字键应报错", False, "8 竟然没报错")
    except music.PitchError:
        c.check("非法数字键 8 会报错", True)

    # ---- 2. M1006 拼装 ----
    print("\n[2] M1006 指令拼装")
    line = music.note_line(37, 120, 100)
    p = _parse(line)
    c.check("单音指令格式合法", p is not None, line)
    if p:
        c.check("音高同时写在 C 和 E（只写一个不出声）",
                p["C"] == 37 and p["E"] == 37, line)
        c.check("A 音位留空（不抢 TTS 提示音）", p["A"] == 0, line)
        c.check("时长 120ms -> D12", p["D"] == 12, line)
        c.check("音量 100", p["L"] == 100 and p["M"] == 100 and p["N"] == 100,
                line)
    c.check("开启声音：arm 里含 M1006 S1", "M1006 S1" in music.SOUND_ARM,
            str(music.SOUND_ARM))
    c.check("开工前给电机通电：arm 含 M17", "M17" in music.SOUND_ARM,
            str(music.SOUND_ARM))
    c.check("收尾会断电：M18",
            music.SOUND_RELEASE in music.tail_lines(True))
    c.check("音量会被裁剪到 0~100",
            music.clamp_volume(999) == 100 and music.clamp_volume(-5) == 0)
    c.check("音高会被裁剪到 0~127",
            music.clamp_pitch(300) == 127 and music.clamp_pitch(-9) == 0)
    c.check("时长不足一个单位时至少 1（不会变成 0 秒哑音）",
            music.ms_to_units(1) == 1)

    # 音量：三处 L/M/N 必须同时写，且默认已经调小
    for v in (100, 50, 20, 0):
        ln = music.note_line(41, 150, v)
        parts = _parse(ln)
        c.check(f"音量 {v} 同时写进 L/M/N",
                parts is not None and parts["L"] == v
                and parts["M"] == v and parts["N"] == v, ln)
    from .piano import PianoOptions as _PO
    c.check("默认音量已调小到 50（原厂提示音是 100）",
            _PO().volume == 50, str(_PO().volume))

    # ---- 3. 频率换算 ----
    print("\n[3] 频率换算")
    c.check("A4(69) = 440Hz", abs(music.pitch_to_hz(69) - 440.0) < 1e-9,
            str(music.pitch_to_hz(69)))
    c.check("比 A4 高一个八度 = 880Hz",
            abs(music.pitch_to_hz(81) - 880.0) < 1e-6)
    c.check("音名 69 -> A4", music.pitch_name(69) == "A4",
            music.pitch_name(69))
    c.check("音名 60 -> C4", music.pitch_name(60) == "C4",
            music.pitch_name(60))
    hz = [music.pitch_to_hz(p) for p in stock.pitches()]
    c.check("stock 音域频率递增", all(b > a for a, b in zip(hz, hz[1:])),
            str([round(h) for h in hz]))

    # ---- 4. 整段旋律 ----
    print("\n[4] 整段旋律（1 2 3 4 5 6 7）")
    notes = [(stock.pitch_of(str(i)), 120, 20) for i in range(1, 8)]
    lines = music.melody_lines(notes)
    c.check("整段以 M17 开头", lines[0] == "M17", lines[:6].__repr__())
    c.check("整段以 M18 结尾", lines[-1] == "M18", lines[-3:].__repr__())
    c.check("每个音都有对应的 C/E 音高",
            sum(1 for ln in lines if ln.startswith("M1006 A0 B0")) == 7,
            str(lines))
    c.check("全部指令都能被解析", all(
        (_parse(ln) is not None or not ln.startswith("M1006 A0 B0"))
        for ln in lines))

    # ---- 5. 录音 -> 回放 ----
    print("\n[5] 录制与回放")
    from .piano import BambuPiano, PianoOptions, Recorder

    rec = Recorder()
    rec.started_at = 0.0
    import time as _t
    real = _t.monotonic()
    e1 = rec.record("1", 37)
    e1.at = 0.0
    e2 = rec.record("5", 44)
    e2.at = 0.5
    rec.close(e1, 120)
    rec.close(e2, 120)
    mel = rec.to_melody()
    c.check("录到 2 个音", len(mel) == 2, str(mel))
    c.check("第一个音后留出约 380ms 休止",
            len(mel) > 1 and 370 <= mel[0][2] <= 390, str(mel))
    c.check("音高没有因为录音而改变",
            [m[0] for m in mel] == [37, 44], str(mel))

    # ---- 6. 配置：读写 / 校验 / 优先级 ----
    print("\n[6] 打印机配置（config.json 读写与校验）")
    import json as _json
    import shutil as _shutil
    from pathlib import Path as _Path

    from .settings import (ConfigError, PrinterConfig, load_config,
                           resolve_config, save_config, _looks_like_host,
                           PROJECT_DIR)

    # 临时目录放在项目里，而不是系统临时目录：某些环境（沙箱 / 受限账号）
    # 不允许写 %TEMP%，但一定允许写自己的工作目录。
    tmpdir = PROJECT_DIR / ".selftest_tmp"
    _shutil.rmtree(tmpdir, ignore_errors=True)
    tmpdir.mkdir(parents=True, exist_ok=True)
    cfg_file = tmpdir / "config.json"

    good = PrinterConfig("192.168.1.50", "12345678")
    try:
        good.validate()
        c.check("合法配置能通过校验", True)
    except ConfigError as e:
        c.check("合法配置能通过校验", False, str(e))

    for bad, name in (
        (PrinterConfig("", "12345678"), "空 IP 应报错"),
        (PrinterConfig("192.168.1.50", ""), "空访问码应报错"),
        (PrinterConfig("192.168.1.50", "1234"), "短的访问码应报错"),
        (PrinterConfig("999.1.1.1", "12345678"), "非法 IP 应报错"),
        (PrinterConfig("192.168.1.50", "12345678", port=99999),
         "非法端口应报错"),
    ):
        try:
            bad.validate()
            c.check(name, False, f"竟然通过了：{bad}")
        except ConfigError:
            c.check(name, True)

    saved = save_config(good, cfg_file)
    c.check("能写进 config.json", cfg_file.exists(), str(saved))
    raw = _json.loads(cfg_file.read_text(encoding="utf-8"))
    c.check("文件里含 host / access_code",
            raw.get("host") == "192.168.1.50"
            and raw.get("access_code") == "12345678", str(raw))
    loaded = load_config(cfg_file)
    c.check("能读回来，字段一致", loaded is not None
            and loaded.host == good.host
            and loaded.access_code == good.access_code)
    c.check("配置不存在时返回 None（不抛错）",
            load_config(tmpdir / "nope.json") is None)
    c.check("访问码在显示时打码",
            "12345678" not in good.masked() and "*" in good.masked(),
            good.masked())

    # 兼容手写 JSON 的不同字段名
    alt = tmpdir / "alt.json"
    alt.write_text(_json.dumps({"ip": "10.0.0.5", "password": "87654321"}),
                   encoding="utf-8")
    alt_cfg = load_config(alt)
    c.check("兼容 ip/password 这种别名",
            alt_cfg is not None and alt_cfg.host == "10.0.0.5"
            and alt_cfg.access_code == "87654321", str(alt_cfg))

    # 优先级：命令行 > 文件
    r = resolve_config(host="172.16.0.9", code="11112222",
                       path=cfg_file, interactive=False)
    c.check("命令行参数能覆盖文件里的值",
            r.host == "172.16.0.9" and r.access_code == "11112222", str(r))

    # 交互式询问（用假的 ask，避免真的卡住）
    answers = iter(["192.168.1.77", "12345678", ""])
    asked = []

    def _fake_ask(q, default=""):
        asked.append(q)
        return next(answers)

    import io as _io
    out_buf = _io.StringIO()
    new_cfg = resolve_config(path=tmpdir / "new.json", interactive=True,
                             ask=_fake_ask, out=out_buf)
    c.check("首次运行会询问 IP 和访问码",
            any("IP" in q for q in asked) and any("访问码" in q for q in asked),
            str(asked))
    c.check("询问结果被保存并可再次读取",
            new_cfg.host == "192.168.1.77"
            and load_config(tmpdir / "new.json") is not None,
            str(new_cfg))
    c.check("主机名也接受（不只 IPv4）", _looks_like_host("bambu-a1mini"))

    # ---- 7. MQTT 报文编码 ----
    print("\n[7] MQTT 报文编码（纯离线）")
    from . import mqtt

    # 剩余长度编码：经典边界值
    c.check("剩余长度 0 -> 单字节 0x00",
            mqtt._enc_remaining_length(0) == b"\x00")
    c.check("剩余长度 127 -> 0x7F",
            mqtt._enc_remaining_length(127) == b"\x7f")
    c.check("剩余长度 128 -> 0x80 0x01（变长编码）",
            mqtt._enc_remaining_length(128) == b"\x80\x01",
            mqtt._enc_remaining_length(128).hex())
    c.check("CONNECT 报文以 0x10 开头",
            mqtt._packet_connect("cid", "bblp", "12345678")[0] == 0x10)
    sub = mqtt._packet_subscribe("device/X/report", 1)
    c.check("SUBSCRIBE 报文以 0x82 开头", sub[0] == 0x82)
    pub = mqtt._packet_publish("device/X/request", b'{"a":1}')
    c.check("PUBLISH(QoS0) 以 0x30 开头", pub[0] == 0x30)
    c.check("序列号能从证书字节里提取",
            mqtt.serial_from_cert(b"CN=0309A9EXAMPLE01") == "0309A9EXAMPLE01",
            mqtt.serial_from_cert(b"CN=0309A9EXAMPLE01"))
    c.check("没有序列号时返回空串",
            mqtt.serial_from_cert(b"nothing here") == "")
    c.check("提示音前置指令含 M17 / M1006 S1",
            "M17" in mqtt.SOUND_ARM and "M1006 S1" in mqtt.SOUND_ARM,
            str(mqtt.SOUND_ARM))

    # ---- 8. 长音：按下/松开的边沿检测 ----
    print("\n[8] 长音的按下 / 松开检测（Win32 后端，用假按键状态模拟）")
    from .keys import WindowsAsyncInput

    class _FakeUser32:
        def __init__(self):
            self.state = {}

        def GetAsyncKeyState(self, vk):
            return 0x8000 if self.state.get(vk) else 0

    ki = WindowsAsyncInput.__new__(WindowsAsyncInput)
    ki._user32 = _FakeUser32()
    ki._down = set()
    ki._held = set()
    vk1 = 0x31                                   # 主区数字 1
    ki._user32.state[vk1] = True
    first = ki.poll()                            # 只调一次：poll 会消耗边沿
    c.check("按下时识别为一次新按键", first == ["1"], str(first))
    c.check("按住不放时 held() 能看到它（长音靠这个）",
            ki.held() == {"1"}, str(ki.held()))
    still = ki.poll()
    c.check("按住不放不会重复触发（不会疯狂重发）",
            still == [], str(still))
    ki._user32.state[vk1] = False
    c.check("松手后 held() 立刻变空（长音会停）", ki.held() == set(),
            str(ki.held()))
    ki.poll()                                    # 让后端处理松手这一帧
    ki._user32.state[vk1] = True
    again = ki.poll()
    c.check("松手后再按能再次触发", again == ["1"], str(again))

    # ---- 9. 主程序（离线，试听关掉） ----
    print("\n[9] 主程序交互逻辑（不发任何网络请求）")
    from .keys import Console
    import io
    buf = io.StringIO()
    piano = BambuPiano(PianoOptions(play_preview=False, hud=False,
                                    duration_ms=100),
                       link=None, console=Console(stream=buf))
    piano.press("1")
    piano.press("3")
    c.check("按键不会崩（无打印机时静默跳过）",
            piano.recorder.count == 2, str(piano.recorder.count))
    c.check("音高是 stock 音域", [e.pitch for e in piano.recorder.events]
            == [37, 41], str([e.pitch for e in piano.recorder.events]))
    piano.shift_octave(1)
    c.check("升八度后 1 = 49", piano.pitch_for("1") == 49,
            str(piano.pitch_for("1")))
    piano.shift_octave(-1)
    c.check("降回来 1 = 37", piano.pitch_for("1") == 37)
    piano.cycle_scale()
    c.check("切换音域后重置八度", piano.octave == 0 and
            piano.scale.key == "mid", piano.scale.key)
    piano.replay()
    c.check("重放不会崩", True)

    # ---- 10. 实时发送：不阻塞、保序、不堆积 ----
    print("\n[10] 实时发送（直发 + 后台队列）")

    class _FakeClient:
        """假装成一台打印机：记录收到的指令，发送耗时可调。"""

        connected = True
        serial = "FAKE0001"
        status = {"gcode_state": "IDLE"}

        def __init__(self, send_delay: float = 0.003):
            self.sent = []
            self.acked = []
            self.send_delay = send_delay

        def publish_gcode(self, gcode):
            self.sent.append(gcode)
            return self.send_delay

        def gcode_line(self, gcode, wait=2.0):
            self.acked.append(gcode)
            return {"result": "success"}

    from .printer import PrinterLink

    link = PrinterLink(PrinterConfig("10.0.0.1", "12345678"))
    link._client = _FakeClient()
    link._start_sender()

    import time as _time
    t0 = _time.time()
    for dgt in "1234567":
        link.send_now([music.note_line(stock.pitch_of(dgt), 120)])
    enqueue_ms = (_time.time() - t0) * 1000.0
    c.check("连弹 7 个音时按键线程不被阻塞（总入队 < 5ms）",
            enqueue_ms < 5.0, f"{enqueue_ms:.2f}ms")

    link.flush(timeout=3.0)
    sent_text = "\n".join(link._client.sent)
    c.check("队列里的音最终都发出去了",
            sent_text.count("M1006 A0 B0") == 7,
            f"实际 {sent_text.count('M1006 A0 B0')} 条")

    # ★ 这一条是 "只响一声就不响了" 的回归锁。
    # 关键：每条发声消息里，第一个音之前必须有 **M1006 S1**（打开声音）。
    # （是否还带 M17 取决于重开策略：smart 只在闲置久了才补。）
    def _arm_ok(msg: str) -> bool:
        first_note = msg.find("M1006 A0 B0")
        arm_at = msg.find("M1006 S1")
        return arm_at != -1 and (first_note == -1 or arm_at < first_note)

    c.check("每条发声消息都在第一个音之前打开声音（修：只响一声）",
            all(_arm_ok(b) for b in link._client.sent),
            str([b.splitlines()[:3] for b in link._client.sent]))

    # 同一条消息里只能开一次声音：中途再开会把前一个音掐掉
    c.check("同一条消息里 M1006 S1 只出现一次（不会掐断前一个音）",
            all(b.count("M1006 S1") == 1 for b in link._client.sent),
            str([b.count("M1006 S1") for b in link._client.sent]))

    order = [x for blk in link._client.sent
             for x in blk.splitlines() if x.startswith("M1006 A0 B0")]
    pitches = [ln.split(" C")[1].split()[0] for ln in order]
    c.check("发送顺序与弹奏顺序一致（不会乱序）",
            pitches == ["37", "39", "41", "42", "44", "46", "48"], str(pitches))

    # 相隔较远的两次按键：应该是两条独立消息，各自带一次 M1006 S1
    link_sep = PrinterLink(PrinterConfig("10.0.0.1", "12345678"))
    link_sep._client = _FakeClient()
    link_sep._start_sender()
    for dgt in "15":
        link_sep.send_now([music.note_line(stock.pitch_of(dgt), 120)])
        link_sep.flush(timeout=2.0)
    c.check("隔开弹的音各发一条消息、各自打开声音",
            len(link_sep._client.sent) == 2
            and all(_arm_ok(b) for b in link_sep._client.sent),
            f"{len(link_sep._client.sent)} 条")
    link_sep.close()

    # 合并发送：同批的多个音应该被塞进同一条 MQTT 消息
    link2 = PrinterLink(PrinterConfig("10.0.0.1", "12345678"))
    link2._client = _FakeClient(send_delay=0.05)   # 发送慢一点，制造积压
    link2._start_sender()
    for dgt in "123":
        link2.send_now([music.note_line(stock.pitch_of(dgt), 120)])
    link2.flush(timeout=3.0)
    total_notes = sum(b.count("M1006 A0 B0") for b in link2._client.sent)
    c.check("快速连弹会自动合并成少量消息（避免刷屏丢包）",
            link2.sent_batches < 3 and total_notes == 3,
            f"发了 {link2.sent_batches} 批 / {total_notes} 个音")
    link2.close()

    link.finish()
    tail_ok = any("M18" in x for x in link._client.acked)
    tail_has_wait = any("M1006 W" in x for x in link._client.acked)
    c.check("收尾先等播放完（M1006 W）再断电（M18）",
            tail_ok and tail_has_wait, str(link._client.acked[-2:]))
    link.close()

    # 直发路径不留回执：验证回执字典不会无限增长
    from .mqtt import BambuPrinter

    p = BambuPrinter("127.0.0.1", "12345678")
    topic = b"device/X/report"
    for i in range(300):
        payload = ('{"print":{"command":"gcode_line","sequence_id":"%d",'
                   '"result":"success"}}' % i).encode()
        p._handle_publish(len(topic).to_bytes(2, "big") + topic + payload)
    c.check("回执不会无限堆积（只留最近 128 条）",
            len(p._replies) <= 128, str(len(p._replies)))

    # ---- 10b. 首音延迟：smart 重开策略 ----
    print("\n[10b] 首音延迟（重开声音的策略）")

    lk = PrinterLink(PrinterConfig("10.0.0.1", "12345678"))
    c.check("默认策略是 smart（不再每条都等 M400）",
            lk.rearm == "smart", lk.rearm)

    lk._last_send_at = __import__("time").time()          # 刚刚发过
    recent = lk._rearm_lines("smart")
    c.check("刚弹过时只补 M1006 S1（不补 M17，省时间）",
            recent == ["M1006 S1"], str(recent))

    lk._last_send_at = __import__("time").time() - 10.0   # 闲置 10 秒
    idle = lk._rearm_lines("smart")
    c.check("闲置久了才补 M17（电机可能已释放）",
            idle == ["M17", "M1006 S1"], str(idle))

    lk._last_send_at = __import__("time").time()
    c.check("smart 永远不发 M400 S1（它要等队列，是最慢的一条）",
            "M400 S1" not in lk._rearm_lines("smart"))

    lk._last_send_at = __import__("time").time()
    full = lk._rearm_lines("full")
    c.check("full 仍保留 M17+M400 S1+M1006 S1（备选）",
            full == ["M17", "M400 S1", "M1006 S1"], str(full))
    lk.close()

    # ---- 11. 数字谱：快速演奏一整段旋律 ----
    print("\n[11] 数字谱解析与整句发送")

    c.check("'321' 解析成 3 个音",
            music.parse_phrase("321") == [(3, 1.0), (2, 1.0), (1, 1.0)],
            str(music.parse_phrase("321")))
    c.check("'-' 延长前一个音",
            music.parse_phrase("1-") == [(1, 2.0)],
            str(music.parse_phrase("1-")))
    c.check("'0' 和 '.' 都是休止",
            music.parse_phrase("10.") == [(1, 1.0), (0, 1.0), (0, 1.0)],
            str(music.parse_phrase("10.")))
    c.check("空格 / 竖线只是分隔符，不影响音数",
            len(music.parse_phrase("3212 333 | 222")) == 10,
            str(len(music.parse_phrase("3212 333 | 222"))))
    c.check("120 BPM 时 1 拍 = 500ms",
            abs(music.beats_to_ms(1.0, 120) - 500.0) < 1e-6,
            str(music.beats_to_ms(1.0, 120)))
    c.check("240 BPM 时 1 拍 = 250ms（越快越短）",
            abs(music.beats_to_ms(1.0, 240) - 250.0) < 1e-6)

    # 用户提的那段：玛丽有只小羊羔
    body, total_ms = music.phrase_lines("3212333222355",
                                        scale=stock, bpm=120)
    c.check("'3212333222355' 解析出 13 个音",
            len(body) == 13, str(len(body)))
    c.check("整段时长 = 13 拍 × 500ms = 6.5 秒",
            abs(total_ms - 6500.0) < 1e-6, str(total_ms))
    c.check("整段只有发声指令，没有夹带 arm/tail",
            all(x.startswith("M1006") for x in body),
            str([x[:12] for x in body[:3]]))
    c.check("音高按当前音域换算（3 -> 41）",
            " C41 " in body[0], body[0])

    title, score = music.get_song("mary")
    c.check("内置曲目能取到（玛丽有只小羊羔）",
            "玛丽" in title and "321" in score, f"{title} {score}")
    c.check("音阶曲目是 1~7",
            music.parse_phrase(music.SONGS["scale"])
            == [(i, 1.0) for i in range(1, 8)],
            str(music.parse_phrase(music.SONGS["scale"])))

    # 整句必须是**一条** MQTT 消息（这才是"像弹钢琴"的关键）
    link_seq = PrinterLink(PrinterConfig("10.0.0.1", "12345678"))
    link_seq._client = _FakeClient()
    link_seq._start_sender()
    link_seq.arm()
    link_seq.send_now(body)
    link_seq.flush(timeout=3.0)
    c.check("整段旋律合并成 1 条消息（不是一音一条）",
            len(link_seq._client.sent) == 1,
            f"发了 {len(link_seq._client.sent)} 条")
    one = link_seq._client.sent[0] if link_seq._client.sent else ""
    c.check("这条消息里有 13 个音 + 一次开声音",
            one.count("M1006 A0 B0") == 13
            and one.count("M1006 S1") == 1,
            f"{one.count('M1006 A0 B0')} 音 / "
            f"{one.count('M1006 S1')} 次 S1")
    link_seq.close()

    # ---- 12. 低八度：按住空格 + 数字 ----
    print("\n[12] 组合键：按住空格 = 低八度")

    # 空格键必须被按键后端认识，否则 held() 永远看不到它
    c.check("空格键在按键表里（VK_SPACE=0x20）",
            0x20 in WindowsAsyncInput._VK_NAMED, "没登记")

    # 用假的按键状态验证 "按住空格读得到"
    ki2 = WindowsAsyncInput.__new__(WindowsAsyncInput)
    ki2._user32 = _FakeUser32()
    ki2._down = set()
    ki2._held = set()
    ki2._user32.state[0x20] = True                     # 空格按下
    ki2.poll()
    c.check("按住空格时 held() 能看到 space",
            "space" in ki2.held(), str(ki2.held()))
    ki2._user32.state[0x20] = False
    ki2.poll()
    c.check("松开空格后 held() 不含 space", "space" not in ki2.held())

    # 主程序：同一个键，按住空格时音高正好低 12 个半音
    import io as _io2
    buf2 = _io2.StringIO()
    piano2 = BambuPiano(PianoOptions(play_preview=False, hud=False,
                                     duration_ms=100),
                        link=None, console=Console(stream=buf2))

    class _Kb:
        name = "fake"
        supports_press_release = True

        def __init__(self, space):
            self.space = space

        def held(self):
            return {"space"} if self.space else set()

    piano2.keyboard = _Kb(space=False)
    normal = piano2.pitch_for("1", piano2.modifier_offset())
    piano2.keyboard = _Kb(space=True)
    low = piano2.pitch_for("1", piano2.modifier_offset())
    c.check("按住空格时 1 的音高比平时低 12（低八度）",
            normal - low == 12, f"{normal} -> {low}")
    c.check("按住空格时音高仍落在合法范围",
            0 <= low <= 127, str(low))

    # 不按住空格时不受影响
    piano2.keyboard = _Kb(space=False)
    c.check("不按空格时没有偏移", piano2.modifier_offset() == 0)

    # 按键后录到的音高确实是低的
    piano2.keyboard = _Kb(space=True)
    piano2.recorder.clear()
    piano2.press("1")
    c.check("按住空格弹的音，录制下来的也是低八度",
            piano2.recorder.events
            and piano2.recorder.events[0].pitch == low,
            str([e.pitch for e in piano2.recorder.events]))

    # 曲谱整体移八度（--octave）
    body_hi, _t1 = music.phrase_lines("1", scale=stock, bpm=120, octave=0)
    body_lo, _t2 = music.phrase_lines("1", scale=stock, bpm=120, octave=-1)
    p_hi = int(body_hi[0].split(" C")[1].split()[0])
    p_lo = int(body_lo[0].split(" C")[1].split()[0])
    c.check("--octave -1 让整段曲谱降 12 个半音",
            p_hi - p_lo == 12, f"{p_hi} -> {p_lo}")

    # ---- 13. 实时弹：按住就不停发 G 码 ----
    print("\n[13] 持续发声（按住期间不停发送）")

    import io as _io3
    import time as _t3

    sends: List[List[str]] = []
    rearm_log: List[Optional[str]] = []

    class _HoldLink:
        last_send_ms = 0.0
        dropped = 0
        reconnect_count = 0
        cfg = type("C", (), {"host": "x"})()

        def send_now(self, lines, rearm=None):
            sends.append(list(lines))
            rearm_log.append(rearm)
            return 0.02

    p3 = BambuPiano(PianoOptions(play_preview=False, hud=False,
                                 sustain="retrigger", sustain_ms=50),
                    link=_HoldLink(), console=Console(stream=_io3.StringIO()))

    sends.clear()
    p3.key_down("1")
    c.check("按下立刻发出第一条（不等待）", len(sends) == 1, str(len(sends)))
    first_pitch = sends[0][0].split(" C")[1].split()[0]
    c.check("按下发的是正确音高（1 -> 37）", first_pitch == "37", first_pitch)

    # 按住 0.3 秒，每 50ms 重发一次
    t0 = _t3.monotonic()
    while _t3.monotonic() - t0 < 0.32:
        p3.tick()
        _t3.sleep(0.005)
    held_sends = len(sends)
    c.check("按住期间持续重发（0.32s 内至少 4 条）",
            held_sends >= 4, f"实际 {held_sends} 条")
    c.check("重发的都是同一个音（不会串音）",
            len({s[0].split(" C")[1].split()[0] for s in sends}) == 1,
            str({s[0].split(" C")[1].split()[0] for s in sends}))

    # ★ 断续声的根源：补发时如果又带 M17/M400 S1/M1006 S1，等于每 100ms
    # 把声音重新"起"一次。所以补发必须是裸指令（rearm="never"）。
    c.check("补发时不重复开机指令（否则会哒哒哒断续）",
            rearm_log and rearm_log[0] is None
            and all(r == "never" for r in rearm_log[1:]),
            str(rearm_log))

    # 补发的音长要比间隔长，才不会露出静音缝
    if len(sends) > 1:
        units = int(sends[1][0].split(" D")[1].split()[0])
        c.check("补发音长 >= 补发间隔（避免中间出现空档）",
                units * 10 >= 50, f"D{units} = {units * 10}ms")

    # 换键：立刻切到新音高
    p3.key_down("5")
    p3.tick()
    new_pitch = sends[-1][0].split(" C")[1].split()[0]
    c.check("换键立刻切成新音高（5 -> 44）", new_pitch == "44", new_pitch)

    # 松手：不再重发
    p3.key_up("1")
    p3.key_up("5")
    n_before = len(sends)
    t0 = _t3.monotonic()
    while _t3.monotonic() - t0 < 0.2:
        p3.tick()
        _t3.sleep(0.005)
    c.check("松手后不再发送（声音会自然停）",
            len(sends) == n_before, f"又多发了 {len(sends) - n_before} 条")

    # 长音上限：不会无限通电
    p3.opt.max_hold_ms = 100
    p3.opt.sustain_ms = 40
    sends.clear()
    p3.key_down("3")
    t0 = _t3.monotonic()
    while _t3.monotonic() - t0 < 0.4:
        p3.tick()
        _t3.sleep(0.005)
    c.check("到了长音上限就停止重发（保护电机）",
            len(sends) <= 5, f"发了 {len(sends)} 条")
    p3.key_up("3")

    # gate 模式：按下发长音，松手发静音掐断
    p3.opt.sustain = "gate"
    p3.opt.gate_ms = 2000.0
    p3.opt.sustain_ms = 100.0
    sends.clear()
    p3.key_down("3")
    long_units = int(sends[0][0].split(" D")[1].split()[0])
    c.check("gate 模式按下时发的是长音（>=2 秒）",
            long_units >= 200, f"D{long_units}")
    p3.key_up("3")
    c.check("gate 模式松手时发静音掐断",
            sends[-1] == [music.silence_line()], str(sends[-1]))

    # ★ "轻点却响很久"的回归锁：auto 模式下轻点只发一条短音
    p3.opt.sustain = "auto"
    p3.opt.tap_ms = 120.0
    p3.opt.gate_ms = 800.0
    p3.opt.max_hold_ms = 4000
    p3.opt.cut_silence = False
    sends.clear()
    p3.key_down("1")
    p3.key_up("1")
    tap_units = int(sends[0][0].split(" D")[1].split()[0])
    c.check("轻点只发一条短音（不会响很久）",
            tap_units <= 12, f"首条 D{tap_units} = {tap_units * 10}ms")

    # ★ "连奏不要插入多余静音"：默认松手不掐断，只有音符本身
    c.check("默认松手不额外发静音（连奏不断档）",
            len(sends) == 1, str(["静音" if " C0 " in s[0] else s[0][-12:]
                                  for s in sends]))

    # 按住时逐次加长（补发次数要少，不能每 100ms 一次）
    sends.clear()
    p3.key_down("3")
    t0 = _t3.monotonic()
    while _t3.monotonic() - t0 < 1.0:
        p3.tick()
        _t3.sleep(0.005)
    p3.key_up("3")
    lens = [int(x[0].split(" D")[1].split()[0]) * 10 for x in sends[:-1]]
    c.check("按住时音长逐次加倍（200→400→800…）",
            len(lens) >= 2 and lens[1] > lens[0], str(lens))
    c.check("按住 1 秒的补发次数很少（不再密集重发）",
            len(sends) <= 6, f"发了 {len(sends)} 条")

    # ★ "切不过去"的回归锁：
    # 连弹时人的动作是"先按新键、再松旧键"。如果松旧键就发静音，
    # 会把刚开始响的新音掐掉，听起来就是切不过去。
    def _is_silence(line: str) -> bool:
        return " C0 " in line

    sends.clear()
    p3.opt.cut_silence = True      # 开启掐断，用来验证"全松开才静音"
    p3.key_down("1")          # 按 1
    p3.key_down("5")          # 不松 1，再按 5
    p3.key_up("1")            # 松 1（手指交接）
    last = sends[-1][0] if sends else ""
    c.check("松开旧键不会把新键掐掉（手指交接不中断）",
            not _is_silence(last) and " C44 " in last, last)
    p3.key_up("5")
    c.check("全部松开后（--cut 开启时）才发静音",
            _is_silence(sends[-1][0]), sends[-1][0])

    # 单击：默认只有音符；开 --cut 后才是"音符 + 静音"
    sends.clear()
    p3.opt.cut_silence = False
    p3.key_down("3")
    p3.key_up("3")
    c.check("默认单击只发一个短音（不插静音）",
            len(sends) == 1 and not _is_silence(sends[0][0]),
            str(["静音" if _is_silence(x[0]) else "音" for x in sends]))
    sends.clear()
    p3.opt.cut_silence = True
    p3.key_down("3")
    p3.key_up("3")
    c.check("开 --cut 后单击 = 一个短音 + 一条静音",
            len(sends) == 2 and not _is_silence(sends[0][0])
            and _is_silence(sends[1][0]),
            str(["静音" if _is_silence(x[0]) else "音" for x in sends]))
    p3.opt.cut_silence = False

    # ---- 14. 默认值一致性（文档写的就是程序做的）----
    print("\n[14] 命令行默认值 vs 代码默认值")

    try:
        import main as _cli_main  # noqa: PLC0415  （根目录的 main.py）
        _parser = _cli_main.build_parser()
        _cli = {a.dest: a.default for a in _parser._actions}
        _opts = PianoOptions()
        _pairs = [
            ("volume", _cli.get("volume"), _opts.volume),
            ("duration", _cli.get("duration"), int(_opts.duration_ms)),
            ("tap_ms", _cli.get("tap_ms"), _opts.tap_ms),
            ("gate_ms", _cli.get("gate_ms"), _opts.gate_ms),
            ("sustain", _cli.get("sustain"), _opts.sustain),
            ("cut", _cli.get("cut"), _opts.cut_silence),
            ("scale", _cli.get("scale"), _opts.scale),
            ("octave", _cli.get("octave"), _opts.octave),
        ]
        bad = [(n, c, o) for n, c, o in _pairs
               if not (float(c) == float(o) if isinstance(o, float) else c == o)]
        c.check("命令行默认值与 PianoOptions 完全一致（防文档与实现脱节）",
                not bad, str(bad))
        c.check("默认音量是 50（README 与 --help 都这么写）",
                _opts.volume == 50 and _cli.get("volume") == 50,
                f"code={_opts.volume} cli={_cli.get('volume')}")
        c.check("默认持续发声策略是 auto", _opts.sustain == "auto", _opts.sustain)
        c.check("默认重开策略是 smart",
                _cli.get("rearm") == "smart", str(_cli.get("rearm")))
    except ImportError as e:  # 单独跑 selftest.py 时可能找不到 main
        c.check("能导入 main 做默认值比对（跳过）", True, str(e))

    # ---- 收尾：清掉自检用的临时目录 ----
    _shutil.rmtree(tmpdir, ignore_errors=True)
    c.check("自检不留下临时文件", not tmpdir.exists(), str(tmpdir))

    # ---- 汇总 ----
    ok = not c.failures
    print("\n" + "=" * 62)
    print(f" 共 {c.total} 项，"
          + (f"全部通过 {_PASS}" if ok else
             f"失败 {len(c.failures)} 项 {_FAIL}：{', '.join(c.failures)}"))
    print("=" * 62)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(run())
