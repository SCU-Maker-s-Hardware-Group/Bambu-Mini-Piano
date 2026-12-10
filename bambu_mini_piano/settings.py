"""项目自己的配置：存打印机 IP / 访问码，落在本项目目录的 config.json。

为什么不再借用别人的 config
---------------------------
本项目是独立的，不应该要求用户先装另一个程序、或者去别人的配置文件里
翻 IP 和访问码。所以这里自带一套最小配置：

    Bambu Mini Piano/config.json      ← 用户自己的（已 gitignore）
    Bambu Mini Piano/config.example.json  ← 模板，进仓库

优先级（高 → 低）
-----------------
    1. 命令行  --host / --code / --serial / --port
    2. 环境变量 BAMBU_HOST / BAMBU_CODE / BAMBU_SERIAL / BAMBU_PORT
    3. config.json
    4. 首次运行时交互式询问，填完自动保存

配置文件路径可以用环境变量 ``BAMBU_MINI_PIANO_CONFIG`` 改到别处
（例如放到 U 盘上，带着走）。
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
HERE = Path(__file__).resolve()
PROJECT_DIR = HERE.parents[1]                       # .../Bambu Mini Piano
CONFIG_NAME = "config.json"
DEFAULT_CONFIG_PATH = PROJECT_DIR / CONFIG_NAME
EXAMPLE_CONFIG_PATH = PROJECT_DIR / "config.example.json"

ENV_CONFIG = "BAMBU_MINI_PIANO_CONFIG"

# 常见拓扑提示：A1 mini 的访问码是 8 位数字
_ACCESS_CODE_RE = re.compile(r"^\d{8}$")
_IPV4_RE = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")


class ConfigError(Exception):
    """配置缺失或不合法。"""


def config_path() -> Path:
    """当前生效的配置文件路径。"""
    env = os.environ.get(ENV_CONFIG, "").strip()
    return Path(env) if env else DEFAULT_CONFIG_PATH


# ---------------------------------------------------------------------------
# 配置对象
# ---------------------------------------------------------------------------
@dataclass
class PrinterConfig:
    """连接一台拓竹打印机需要的全部参数。"""

    host: str = ""
    access_code: str = ""
    serial: str = ""
    port: int = 8883
    timeout: float = 8.0

    # ---------------------------------------------------------------- 校验
    def validate(self) -> None:
        """检查参数格式，出错时抛 ConfigError 并给出可操作的提示。"""
        host = (self.host or "").strip()
        if not host:
            raise ConfigError(
                "还没设置打印机的 IP。\n"
                "  在打印机屏幕上查看：设置 → 网络 → IP 地址\n"
                "  然后运行：python main.py --setup")
        if not _looks_like_host(host):
            raise ConfigError(
                f"打印机 IP 看起来不对：{host!r}\n"
                f"  应该是 192.168.x.x 这样的形式（或打印机主机名）。")

        code = (self.access_code or "").strip()
        if not code:
            raise ConfigError(
                "还没设置访问码。\n"
                "  在打印机屏幕上查看：设置 → 网络 → 访问码（8 位数字）\n"
                "  然后运行：python main.py --setup")
        if not _ACCESS_CODE_RE.match(code):
            raise ConfigError(
                f"访问码应该是 8 位数字，你填的是：{code!r}（{len(code)} 位）\n"
                f"  它显示在打印机「设置 → 网络 → 访问码」，逐位核对一下。")

        try:
            port = int(self.port)
        except (TypeError, ValueError):
            raise ConfigError(f"端口必须是数字，你填的是 {self.port!r}") from None
        if not (1 <= port <= 65535):
            raise ConfigError(f"端口超出范围：{port}")

        if self.serial and not re.match(r"^[0-9A-Z]{8,20}$", self.serial.strip()):
            raise ConfigError(
                f"序列号格式看起来不对：{self.serial!r}\n"
                f"  一般可以先留空，程序会自己从打印机证书里读出来。")

    # 规范化（去掉空格等）
    def normalized(self) -> "PrinterConfig":
        return PrinterConfig(
            host=(self.host or "").strip(),
            access_code=(self.access_code or "").strip(),
            serial=(self.serial or "").strip().upper(),
            port=int(self.port or 8883),
            timeout=float(self.timeout or 8.0),
        )

    # ---------------------------------------------------------------- 显示
    def masked(self) -> str:
        """给人看的连接串：访问码打码，避免截图泄露。"""
        code = self.access_code or ""
        if len(code) > 4:
            shown = code[:2] + "*" * (len(code) - 4) + code[-2:]
        else:
            shown = "*" * len(code)
        return f"{self.host}:{self.port}  访问码 {shown}"

    # ---------------------------------------------------------------- 读写
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d.pop("timeout", None)          # 高级参数，不写进文件也照样能用
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PrinterConfig":
        # 兼容几种常见写法，用户手改文件时不至于一下就报错
        def pick(*names, default=""):
            for n in names:
                if n in data and data[n] not in (None, ""):
                    return data[n]
            return default

        return cls(
            host=str(pick("host", "ip", "printer_ip", "address", default="")),
            access_code=str(pick("access_code", "code", "password",
                                 "accesscode", default="")),
            serial=str(pick("serial", "sn", "serial_number", default="")),
            port=int(pick("port", "mqtt_port", default=8883) or 8883),
            timeout=float(pick("timeout", default=8.0) or 8.0),
        )


# ---------------------------------------------------------------------------
# 校验辅助
# ---------------------------------------------------------------------------
def _looks_like_host(host: str) -> bool:
    """IP 或主机名都接受；IPv4 顺便检查每段范围。"""
    host = host.strip()
    if not host:
        return False
    m = _IPV4_RE.match(host)
    if m:
        return all(0 <= int(g) <= 255 for g in m.groups())
    # 主机名：字母数字、连字符、点；不能有空格
    return bool(re.match(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,253}$", host))


# ---------------------------------------------------------------------------
# 文件的读 / 写
# ---------------------------------------------------------------------------
def load_config(path: Optional[Path] = None) -> Optional[PrinterConfig]:
    """读 config.json。文件不存在时返回 None（而不是抛错）。"""
    p = Path(path) if path else config_path()
    if not p.exists():
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"配置文件格式坏了（{p}）：第 {e.lineno} 行 {e.msg}\n"
            f"  可以删掉它重新运行 python main.py --setup") from e
    except OSError as e:
        raise ConfigError(f"读不了配置文件 {p}：{e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件 {p} 应该是一个 JSON 对象")
    return PrinterConfig.from_dict(data)


def save_config(cfg: PrinterConfig, path: Optional[Path] = None) -> Path:
    """把配置写进 config.json（尽量收紧权限）。"""
    p = Path(path) if path else config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = cfg.normalized().to_dict()
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except OSError as e:
        raise ConfigError(f"写不了配置文件 {p}：{e}") from e

    # 这个文件里有打印机的访问码，尽量别让别人读到。
    # Windows 上 chmod 只影响只读位，真正的隔离靠账号；这里尽力而为。
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


# ---------------------------------------------------------------------------
# 组装：命令行 > 环境变量 > 文件 > 询问
# ---------------------------------------------------------------------------
def resolve_config(host: str = "", code: str = "", serial: str = "",
                   port: int = 0, path: Optional[Path] = None,
                   interactive: bool = True,
                   ask: Optional[callable] = None,
                   out=None) -> PrinterConfig:
    """按优先级拼出一份可用配置；缺关键信息时（可选）当场询问用户。

    ``ask`` 是 ``ask(问题, 默认值) -> str`` 形式的回调，默认用 ``input()``。
    测试时可以传一个假的，避免真的卡在输入上。``out`` 用来重定向提示文字。
    """
    p = Path(path) if path else config_path()
    stored = load_config(p) or PrinterConfig()

    cfg = PrinterConfig(
        host=host or os.environ.get("BAMBU_HOST", "") or stored.host,
        access_code=(code or os.environ.get("BAMBU_CODE", "")
                     or stored.access_code),
        serial=(serial or os.environ.get("BAMBU_SERIAL", "")
                or stored.serial),
        port=int(port or os.environ.get("BAMBU_PORT", 0) or stored.port or 8883),
        timeout=stored.timeout or 8.0,
    ).normalized()

    if _is_complete(cfg):
        return cfg

    if not interactive:
        cfg.validate()          # 抛出带提示的 ConfigError
        return cfg

    # 缺信息：问用户，问完保存
    cfg = prompt_setup(base=cfg, path=p, ask=ask, out=out)
    return cfg


def _is_complete(cfg: PrinterConfig) -> bool:
    return bool(cfg.host and cfg.access_code)


def prompt_setup(base: Optional[PrinterConfig] = None,
                 path: Optional[Path] = None,
                 ask: Optional[callable] = None,
                 out=None) -> PrinterConfig:
    """交互式询问 IP / 访问码 / 序列号，并保存。

    这是第一次运行时的引导，也是 ``--setup`` 的实现。
    """
    base = base or PrinterConfig()
    p = Path(path) if path else config_path()
    out = out or sys.stdout
    ask = ask or _default_ask

    def w(text: str = "") -> None:
        out.write(text + "\n")
        out.flush()

    w("")
    w("=" * 60)
    w("  第一次使用：请填写打印机的连接信息")
    w("=" * 60)
    w("  在打印机触摸屏上找：设置 → 网络")
    w("    · IP 地址（例如 192.168.1.50）")
    w("    · 访问码（8 位数字）")
    w("    · 并确认已打开「局域网模式」和「开发者模式」")
    w("")

    host = ask("  打印机 IP 地址", base.host).strip()
    while not _looks_like_host(host):
        w("  ✗ IP 格式不对，请重新输入（例如 192.168.1.50）")
        host = ask("  打印机 IP 地址", base.host).strip()

    code = ask("  访问码（8 位数字）", "").strip()
    while not _ACCESS_CODE_RE.match(code):
        w("  ✗ 访问码应该是 8 位数字，请重新输入")
        code = ask("  访问码（8 位数字）", "").strip()

    serial = ask("  序列号（可留空，程序会自动读取）", base.serial).strip()
    cfg = PrinterConfig(host=host, access_code=code, serial=serial.upper(),
                        port=base.port or 8883, timeout=base.timeout or 8.0)

    saved = save_config(cfg, p)
    w("")
    w(f"  ✓ 已保存到 {saved}")
    w(f"     {cfg.masked()}")
    w("  下次直接运行 python main.py 就能用，不用再填。")
    w("")
    return cfg


def _default_ask(question: str, default: str = "") -> str:
    tip = f" [{default}]" if default else ""
    try:
        v = input(f"{question}{tip}：").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        raise ConfigError("已取消输入") from None
    return v or default


# ---------------------------------------------------------------------------
# 示例文件（模板）
# ---------------------------------------------------------------------------
EXAMPLE_JSON = {
    "host": "192.168.1.50",
    "access_code": "12345678",
    "serial": "",
    "port": 8883,
}


def write_example(path: Optional[Path] = None) -> Path:
    """生成 config.example.json（不含真实访问码）。"""
    p = Path(path) if path else EXAMPLE_CONFIG_PATH
    with open(p, "w", encoding="utf-8") as f:
        json.dump(EXAMPLE_JSON, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return p
