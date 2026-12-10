"""Bambu Mini Piano —— 把拓竹 A1 mini 当钢琴弹。

数字键 1~7 对应 do re mi fa sol la si，按下即通过打印机的局域网 MQTT
接口下发 ``M1006`` 指令，让打印机的步进电机"唱"出对应的音高。

这是一个**完全独立**的项目：只用 Python 标准库，不依赖任何外部工程，
打印机 IP / 访问码存在本项目目录下的 config.json 里。

模块划分：
    music.py     音高 / M1006 G 代码生成（纯逻辑）
    settings.py  配置（config.json 读写 + 首次设置向导）
    mqtt.py      拓竹局域网 MQTT 客户端（纯标准库）
    printer.py   据上述两者拼出"发声通道"
    preview.py   电脑端试听
    keys.py      键盘输入 / 控制台绘制
    piano.py     主循环（交互、录制、回放）
"""

from .music import (SCALES, DEFAULT_SCALE, Scale, get_scale, note_line,
                    pitch_to_hz, pitch_name, melody_lines)
from .settings import (ConfigError, PrinterConfig, load_config, save_config,
                       resolve_config, prompt_setup, config_path)
from .printer import PrinterLink, PianoError, probe
from .piano import BambuPiano, PianoOptions

__version__ = "1.2.0"
__all__ = [
    "SCALES", "DEFAULT_SCALE", "Scale", "get_scale", "note_line",
    "pitch_to_hz", "pitch_name", "melody_lines",
    "ConfigError", "PrinterConfig", "load_config", "save_config",
    "resolve_config", "prompt_setup", "config_path",
    "PrinterLink", "PianoError", "probe",
    "BambuPiano", "PianoOptions",
]
