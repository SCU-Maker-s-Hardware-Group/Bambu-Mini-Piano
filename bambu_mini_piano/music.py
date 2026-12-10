"""音高与 M1006 指令生成（纯逻辑，零依赖，可离线单测）。

这一层只回答两个问题：
    1. 数字键 1~7 分别对应哪个音；
    2. 这个音该怎么写成让 A1 mini 发声的 G 代码。

它**不碰网络、不碰打印机**，所以可以放心复用到别的项目里。

================================ 发音原理 ================================
A1 mini（以及 A1）没有真正的蜂鸣器，它的"声音"来自**四个步进电机**：
固件往电机绕组里灌一个交变电流，绕组以这个频率轻微振动，就把
X / Y / Z / E 四个轴"当喇叭用"。所以：

    * 同一时刻只能有一个音（单音 / monophonic），不能弹和弦；
    * 音高越往两端走越容易发虚、带啸叫——真正好听的区间很窄。

官方固件里的指令格式（从拓竹原厂机器的 start/end G-code 抄录）::

    M17                                    ; 给电机通电，否则没声
    M400 S1                                ; 等运动队列清空、电机稳住
    M1006 S1                               ; ★ 打开声音，不发这句一个音都没有
    M1006 A0 B0 L100 C37 D10 M100 E37 F10 N100   ; 一个音
    M1006 W                                ; 等播放完毕
    M18                                    ; 断电复位，避免电机长时间通电发热

M1006 的参数：
    C / E   音高 —— ★ 就是 MIDI 音符号（0~127，60 = 中央 C / C4）
    D / F   每个音的时长，单位是 **10ms**（D10 = 0.1 秒）
    L / M / N  每个音的音量（0~100）
    A / B   第 1 个"音位"。TTS 提示音会占用它，音乐不要碰（填 0）
            否则打印机可能一边说话一边弹琴。

单音的写法有两条硬规矩，都是实测踩出来的：

    1. **音必须写在 C 和 E 两个音位上**。只填一个音位（例如只写 C60）
       的 M1006 在 A1 mini 上不出声，必须 C、E 各写一遍；
    2. ``M1006 W`` 和 ``M400`` **都不会等声音播完**，所以音与音之间的
       节奏只能由电脑这边控制（本项目靠逐条下发 + 延时）。

固件文档给的使用音域是音高 37~49（约 C#2~C#3）。这个区间来自原厂开机音：
原厂开机音正好用了 37 / 39 / 41 / 43 / 44 / 46 / 48 / 49 这几个音高。
但反过来一样可以：音符号本身是通用的，把旋律整体移到 37~49 就落在
"原厂音色区"。本项目的默认配置就是这样做的（见 piano.py 的 SCALES）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# 固件参数
# ---------------------------------------------------------------------------
PITCH_MIN = 0
PITCH_MAX = 127

# M1006 D / F 的单位是 10ms，所以时长的整数表示 = 毫秒 / 10
DURATION_UNIT_MS = 10
DUR_MIN = 1
DUR_MAX = 6553           # 单音最长约 65 秒，够用且不会撑爆固件整数

# 单音音域：原厂开机音用的就是这几个音高，也是固件文档推荐区间
STOCK_LOW = 37
STOCK_HIGH = 49

# 出厂默认音量 100（和原厂提示音一致）
DEFAULT_VOLUME = 100

# 播放前后的固定动作（顺序不能变，理由见模块文档）
SOUND_ARM: Tuple[str, ...] = (
    "M17",                # 给电机通电
    "M400 S1",            # 等同步
    "M1006 S1",           # 打开声音系统
)
SOUND_TAIL = "M1006 W"    # 等播放完毕（注意：不等，仅保留与原厂一致）
SOUND_RELEASE = "M18"     # 断电复位

# 数字键 -> 唱名 / 音名（简谱惯例：1=do 2=re 3=mi 4=fa 5=sol 6=la 7=si）
DIGIT_NAMES: Dict[str, Tuple[str, str]] = {
    "1": ("do", "C"),
    "2": ("re", "D"),
    "3": ("mi", "E"),
    "4": ("fa", "F"),
    "5": ("sol", "G"),
    "6": ("la", "A"),
    "7": ("si", "B"),
}


class PitchError(ValueError):
    """音高 / 参数超出固件可接受范围。"""


# ---------------------------------------------------------------------------
# 音域（音阶映射）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Scale:
    """一种"1~7 对应到哪些音高"的方案。

    ``base`` 是 1(do) 的音高（MIDI 音符号），其余音按 2/2/1/2/2/2 的半音
    间隔推出。``labels`` 用来在界面上标出实际频率，方便和真实钢琴对照。
    """

    key: str
    name: str
    base: int
    description: str

    # ---------------------------------------------------------------- 推导
    _SEMITONES = (0, 2, 4, 5, 7, 9, 11)          # 大调音阶 do re mi fa sol la si

    def pitch_of(self, digit: str) -> int:
        """数字键 '1'~'7' -> 音高（MIDI 音符号）。"""
        d = str(digit).strip()
        if d not in DIGIT_NAMES:
            raise PitchError(f"不是 1~7 的数字键：{digit!r}")
        semitone = self._SEMITONES[int(d) - 1]
        return clamp_pitch(self.base + semitone)

    def pitches(self) -> List[int]:
        return [self.pitch_of(str(i)) for i in range(1, 8)]

    def all_pitches_valid(self) -> bool:
        return all(PITCH_MIN <= p <= PITCH_MAX for p in self.pitches())


# 可选音域。顺序就是 piano.py --cycle-scale 的轮换顺序。
SCALES: Dict[str, Scale] = {
    "stock": Scale(
        "stock", "原厂音色区（推荐）", 37,
        "1=C#2。整组音高 37~49，就是固件文档和原厂开机音用的那一段，"
        "最不容易发虚、啸叫，但听起来偏低、偏闷。"),
    "mid": Scale(
        "mid", "中央音域", 48,
        "1=C3。高一个八度，音色更亮，但会离开原厂推荐区间，"
        "部分机器高音可能稍带啸叫。"),
    "high": Scale(
        "high", "明亮音域", 60,
        "1=C4（中央 C）。很多人熟悉的「钢琴中音区」，但已明显高于"
        "原厂推荐区间，建议先试听再使用。"),
}
DEFAULT_SCALE = "stock"


def get_scale(key: Optional[str]) -> Scale:
    k = (key or DEFAULT_SCALE).strip().lower()
    if k not in SCALES:
        raise PitchError(f"未知音域 {key!r}，可选：{', '.join(SCALES)}")
    return SCALES[k]


# ---------------------------------------------------------------------------
# 音高 <-> 频率（只用于显示和 PC 端试听）
# ---------------------------------------------------------------------------
def pitch_to_hz(pitch: float) -> float:
    """MIDI 音符号 -> 频率（Hz）。A4 = 69 = 440Hz。"""
    return 440.0 * (2.0 ** ((float(pitch) - 69.0) / 12.0))


def pitch_name(pitch: int) -> str:
    """69 -> 'A4'。音名用升号表示，足够描述本项目的音域。"""
    names = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
    p = int(pitch)
    return f"{names[p % 12]}{p // 12 - 1}"


def clamp_pitch(value: float) -> int:
    """把音高裁剪到固件可接受的 0~127。"""
    return max(PITCH_MIN, min(PITCH_MAX, int(round(value))))


def clamp_volume(value: float) -> int:
    """音量裁剪到 0~100（固件超过 100 也按 100 处理）。"""
    return max(0, min(100, int(round(value))))


def ms_to_units(ms: float) -> int:
    """毫秒 -> M1006 的时长单位（10ms），并裁剪到合法范围。"""
    units = int(round(float(ms) / DURATION_UNIT_MS))
    return max(DUR_MIN, min(DUR_MAX, units))


# ---------------------------------------------------------------------------
# 生成指令
# ---------------------------------------------------------------------------
def note_line(pitch: int, duration_ms: float = 120,
              volume: int = DEFAULT_VOLUME) -> str:
    """生成"一个音"的 M1006 指令（C 和 E 两个音位都填，A 音位留空）。"""
    p = clamp_pitch(pitch)
    if p <= 0:
        raise PitchError("音高必须大于 0（0 表示静音，不是音）")
    d = ms_to_units(duration_ms)
    v = clamp_volume(volume)
    return (f"M1006 A0 B0 L{v} C{p} D{d} M{v} "
            f"E{p} F{d} N{v}")


def rest_line(duration_ms: float = 120, volume: int = DEFAULT_VOLUME) -> str:
    """生成"一拍休止"：三个音位全填 0，固件把它当作静音。"""
    d = ms_to_units(duration_ms)
    v = clamp_volume(volume)
    return f"M1006 A0 B{d} L{v} C0 D{d} M{v} E0 F{d} N{v}"


def silence_line() -> str:
    """生成"立刻收声"指令（需要硬掐断时用）。

    为什么能用它来"停音"：实测固件对**新到的 M1006** 会打断正在播放的
    那一个（这也是为什么两条 M1006 之间要留间隔，否则前一个会被吃掉）。
    所以发一条极短、音量为 0 的 M1006，就等于把当前的声音掐断。

    时长已经压到**最小单位**（``D1`` = 10ms）：连奏时这点空档听不出来，
    既能立刻止音，又不会插进一段明显更长、听得出来的空档。
    """
    return "M1006 A0 B1 L0 C0 D1 M0 E0 F1 N0"


def arm_lines() -> List[str]:
    """播放前必须发的三条（通电 / 同步 / 开声音）。"""
    return list(SOUND_ARM)


def tail_lines(release: bool = True) -> List[str]:
    """播放结束后的收尾（等播放完 + 断电）。"""
    out = [SOUND_TAIL]
    if release:
        out.append(SOUND_RELEASE)
    return out


def melody_lines(notes: Iterable[Tuple[int, float, float]],
                 *, volume: int = DEFAULT_VOLUME,
                 release: bool = True,
                 include_arm: bool = True) -> List[str]:
    """把 ``[(音高, 时长ms, 休止ms), ...]`` 编成一整段 G 代码。

    休止不用单独的指令，而是把"音结束时的空档"写进节奏：因为固件播放
    一条 M1006 后会立刻返回，节奏由电脑控制，所以休止就是"发完这个音
    等一会儿"。这里用 0 号音位的时长 B 来占住休止，保证一整段连发时
    节奏不会被电脑端的抖动打乱。
    """
    lines: List[str] = list(SOUND_ARM) if include_arm else []
    for item in notes:
        pitch, dur_ms, gap_ms = item
        if int(pitch) <= 0:
            lines.append(rest_line(max(dur_ms, gap_ms), volume))
        else:
            lines.append(note_line(pitch, dur_ms, volume))
            if gap_ms and gap_ms > 0:
                lines.append(rest_line(gap_ms, volume))
    if release:
        lines.extend(tail_lines(release=True))
    return lines


# ===========================================================================
# 数字谱（简谱简写）—— 让"快速演奏一段旋律"变得好写
# ===========================================================================
# 记法（够用就好，不追求完整简谱）：
#     1~7      音符，默认 1 拍
#     0 或 .   休止，1 拍
#     -        延长前一个音 1 拍（简谱里的横线）
#     空格 / |  分隔，忽略（方便对齐小节）
#
# 例：《玛丽有只小羊羔》
#     3212 333 222 355
DEFAULT_BPM = 120.0


def parse_phrase(text: str) -> List[Tuple[int, float]]:
    """把数字谱解析成 ``[(音高或0, 拍数), ...]``。

    音高这里先返回**数字键 1~7**（不是绝对音高），由调用方按当前音域
    换算——这样同一段谱子换音域不用重写。0 表示休止。
    """
    out: List[Tuple[int, float]] = []
    for ch in str(text or ""):
        if ch in "1234567":
            out.append((int(ch), 1.0))
        elif ch in "0.":
            out.append((0, 1.0))
        elif ch in "-_":
            # 延长前一个音；前面没有音就当休止
            if out:
                prev, beats = out[-1]
                out[-1] = (prev, beats + 1.0)
            else:
                out.append((0, 1.0))
        # 其它字符（空格、竖线、逗号）一律当分隔符忽略
    return out


def beats_to_ms(beats: float, bpm: float = DEFAULT_BPM) -> float:
    """拍数 -> 毫秒。bpm = 每分钟多少拍（1 拍 = 1 个四分音符）。"""
    bpm = float(bpm) if bpm and float(bpm) > 0 else DEFAULT_BPM
    return max(20.0, beats * 60000.0 / bpm)


def phrase_lines(text: str, *, scale: "Scale", bpm: float = DEFAULT_BPM,
                 volume: int = DEFAULT_VOLUME,
                 octave: int = 0) -> Tuple[List[str], float]:
    """数字谱 -> 一整段 G 代码 + 总时长（毫秒）。

    ``octave`` 整体移八度（-1 = 低一个八度），用来弹低音声部。

    返回的两样东西都是"一次发给打印机"用的：
        lines   一条消息里的所有 M1006（**不含** arm/tail）
        total   这段音乐要播放多久（毫秒），用来决定什么时候可以收尾

    为什么一次发：固件会按每条 M1006 的时长顺序播放，整段音乐的时间
    精度由机器自己保证，不受网络抖动影响。这才是"像弹钢琴"的关键——
    一个音一个音地发，每个音都要等一个网络来回，中间必然有空隙。
    """
    tokens = parse_phrase(text)
    shift = 12 * int(octave)
    lines: List[str] = []
    total = 0.0
    for key, beats in tokens:
        ms = beats_to_ms(beats, bpm)
        total += ms
        if key <= 0:
            lines.append(rest_line(ms, volume))
        else:
            pitch = clamp_pitch(scale.pitch_of(str(key)) + shift)
            lines.append(note_line(pitch, ms, volume))
    return lines, total


# 内置曲谱（简谱数字，空格只是分隔，方便读小节）
SONGS: Dict[str, str] = {
    # 玛丽有只小羊羔 —— 就是 "3212333222355" 那一首
    "mary": "3212 333 222 355 3212 3332 211",
    # 小星星
    "twinkle": "1155665 4433221 5544332 5544332 1155665 4433221",
    # 欢乐颂
    "ode": "3345 5432 1123 322 3345 5432 1123 211",
    # 两只老虎
    "tigers": "1231 1231 345 345 565431 565431 251 251",
    # 音阶（调音 / 自检用）
    "scale": "1234567",
}

SONG_TITLES: Dict[str, str] = {
    "mary": "玛丽有只小羊羔",
    "twinkle": "小星星",
    "ode": "欢乐颂",
    "tigers": "两只老虎",
    "scale": "音阶",
}


def get_song(key: str) -> Tuple[str, str]:
    """按名字取曲谱，返回 ``(标题, 数字谱)``。"""
    k = (key or "").strip().lower()
    if k not in SONGS:
        raise PitchError(
            f"没有这首曲子 {key!r}，可选：{', '.join(SONGS)}")
    return SONG_TITLES.get(k, k), SONGS[k]
