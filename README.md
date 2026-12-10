<div align="center">

# 🎹 Bambu Mini Piano

**用一台拓竹 Bambu Lab A1 mini 3D 打印机，弹一首钢琴曲。**

数字键 `1 2 3 4 5 6 7` = `do re mi fa sol la si`，按下即发声。

[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen.svg)](requirements.txt)

独立项目 · 纯 Python 标准库 · 零第三方依赖 · 无需改装硬件

</div>

---

## 一句话简介

> **Bambu Mini Piano —— 把拓竹 A1 mini 3D 打印机变成一架能弹的钢琴：按下键盘 1~7 键，打印机的步进电机就会「唱」出 do–re–mi–fa–sol–la–si。纯 Python 标准库实现，自带配置与连接，零第三方依赖，无需改装硬件。**

<details>
<summary>English description</summary>

> **Bambu Mini Piano — Play the Bambu Lab A1 mini 3D printer like a piano. Press keys 1–7 and the printer's stepper motors sing do–re–mi–fa–sol–la–si. Pure Python (stdlib only), standalone, zero dependencies, no hardware mods.**

</details>

---

## 这是什么

拓竹 A1 / A1 mini 没有蜂鸣器，它的「声音」其实是**步进电机在振动**：
固件往绕组里灌交变电流，电机便以该频率轻微振动，X / Y / Z / E 四个轴被当成了喇叭。
Bambu Mini Piano 把这套机制做成一个随时可弹的键盘。

```
  你按 1        ──▶  M1006 ... C37 ... E37   ──▶  A1 mini 发出 do
  你按 5        ──▶  M1006 ... C44 ... E44   ──▶  A1 mini 发出 sol
  按住 7 不放    ──▶  声音持续，松手才停
  按 r          ──▶  把刚弹的那段整体重放
```

| 功能 | 说明 |
|:---|:---|
| 🎹 **7 音键盘** | 数字键 1~7 = do re mi fa sol la si，主区与小键盘都可用 |
| ⚡ **按下即发声** | 入队 0.1ms + 一次网络往返，按下到出声约 20ms |
| ♾️ **按住持续发声** | 轻点短音、按住自动加长（120→240→480→800ms） |
| 🎛️ **组合键低八度** | **按住空格 + 数字** = 低一个八度（-12 半音） |
| 🎼 **整句演奏** | `--play "3212333222355"` 整段装进一条消息，固件连续播放 |
| 🎵 **数字谱** | `0` 休止、`-` 延长、`--bpm` 调速，内置 5 首曲子 |
| 🎧 **电脑端试听** | 没接打印机也能先听（Windows 用自带 `winsound`） |
| ⚙️ **自带配置** | 首次运行交互式填 IP 与访问码，存进本项目 `config.json` |
| 🔌 **无需改装** | 只用打印机自带的局域网 MQTT + G 代码，不刷固件、不拆机 |
| 🧪 **离线自检** | `--selftest` 131 项检查，没有打印机也能验证逻辑 |

**独立性**：不 import 任何其它项目、不读取别人的配置文件。MQTT 客户端
（`bambu_mini_piano/mqtt.py`）是本项目自带的，只用 `socket` / `ssl` / `struct`。

---

## 快速开始

### 1. 前置条件

- 一台拓竹 **A1 mini**（A1 原理相同）
- Python **3.9+**（无需安装任何第三方包）
- 打印机屏幕 → **设置 → 网络**：
  - ✅ 打开 **局域网模式（LAN Only Mode）**
  - ✅ 打开 **开发者模式（Developer Mode）**
  - 记下 **IP 地址** 与 **访问码（8 位数字）**

> ⚠️ **开发者模式没开时，打印机会拒绝执行 G 代码**（返回 `err_code 84033543`），
> 连 `M400` 这种空指令都不放行。这是能否发声的唯一前提。

### 2. 获取代码

```bash
git clone https://github.com/SCU-Maker-s-Hardware-Group/Bambu-Mini-Piano.git
cd Bambu-Mini-Piano
```

### 3. 设置打印机

首次运行会**交互式询问** IP 和访问码，保存到 `config.json`，之后不必再填：

```bash
python main.py --setup
```

```
============================================================
  第一次使用：请填写打印机的连接信息
============================================================
  在打印机触摸屏上找：设置 → 网络
    · IP 地址（例如 192.168.1.50）
    · 访问码（8 位数字）
    · 并确认已打开「局域网模式」和「开发者模式」

  打印机 IP 地址：192.168.1.50
  访问码（8 位数字）：12345678
  序列号（可留空，程序会自动读取）：

  ✓ 已保存到 .../config.json
     192.168.1.50:8883  访问码 12****78
```

也可以复制模板手写：

```bash
copy config.example.json config.json      # Windows
cp config.example.json config.json       # macOS / Linux
```

### 4. 验证连接

```bash
python main.py --test
```

```
正在连接 192.168.1.50:8883  访问码 12****78 …
✓ 连接成功：序列号 0309A9EXAMPLE01，状态 IDLE，固件 01.05.00.00
```

### 5. 开始弹

```bash
python main.py
```

```
  1 2 3 4 5 6 7   do re mi fa sol la si
  空格 + 数字     低八度（按住空格再按数字）
  按住不放        持续发声；换键立刻切换，松手即停
  8 / =  升八度     9 / -  降八度     0  切换音域
  r  重放刚才弹的一段             h  帮助     esc/q  退出
```

---

## 常用命令

```bash
# 弹一段旋律（整句一次发出，最连贯）
python main.py --play "3212333222355" --bpm 160
python main.py --song twinkle --bpm 100

# 内置曲目
python main.py --song mary          # 玛丽有只小羊羔
python main.py --song tigers        # 两只老虎

# 调音量 / 音域 / 速度
python main.py --volume 30
python main.py --scale mid
python main.py --octave -1

# 不连打印机也能先用
python main.py --demo               # 电脑试听
python main.py --dry-run            # 只打印要发的 G 代码
python main.py --selftest           # 离线自检（131 项）

# 诊断
python main.py --latency            # 往返延迟
python main.py --probe-volume       # 逐档挑音量
python main.py --probe-tone         # 挑持续发声方案
python main.py --probe-sound        # 排查"只响一声"
```

### 全部参数

| 参数 | 说明 |
|:---|:---|
| `--setup` | 交互式设置 IP / 访问码并保存 |
| `--test` | 用当前配置测试连接后退出 |
| `--latency` | 测量往返延迟，验证发声通路 |
| `--probe-volume` | 逐档试音量，挑出舒服的档位 |
| `--probe-tone` | 试 4 种持续发声方案 |
| `--probe-sound` | 排查「只响一声」 |
| `--host` / `--code` / `--serial` / `--port` | 临时覆盖配置 |
| `--config PATH` | 指定配置文件路径 |
| `--rearm smart\|full\|sound\|never` | 每段发声前如何重开声音，默认 `smart` |
| `--scale stock\|mid\|high` | 音域，默认 `stock`（原厂推荐 37~49） |
| `--volume 0~100` | 音量，默认 **50** |
| `--duration MS` | 点一下的时长，默认 120ms |
| `--tap-ms MS` | 轻点音长，默认 120ms（越小越干脆） |
| `--gate-ms MS` | 单条音上限，默认 800ms |
| `--sustain auto\|gate\|retrigger\|off` | 按住时如何持续发声，默认 `auto` |
| `--sustain-ms MS` | retrigger 的补发间隔，默认 100ms |
| `--cut` | 全松开时补一条静音，立刻掐断余音（断奏） |
| `--no-hold` | 关闭长音（按一下一个音） |
| `--play 3212333222355` | 弹一段数字谱（见 [docs/notation.md](docs/notation.md)） |
| `--song mary\|twinkle\|ode\|tigers\|scale` | 内置曲目 |
| `--bpm N` | 速度：每分钟多少拍，默认 120 |
| `--octave N` | 整体移八度（`-1` 低八度） |
| `--loop-play N` | 整段重复 N 遍 |
| `--slow` | 逐音发送（调试用） |
| `--demo` / `--dry-run` | 不连打印机：电脑试听 / 打印 G 代码 |
| `--dry-run-out FILE` | 把 G 代码存成文件 |
| `--no-preview` | 不在电脑上同步试听 |
| `--preview auto\|winsound\|sine\|none` | 电脑试听方式 |
| `--input auto\|win32\|msvcrt\|readchar\|stdin` | 键盘输入后端 |
| `--no-hud` | 不原地刷新琴键条 |
| `--selftest` | 离线自检 |

---

## 配置说明

### 优先级（高 → 低）

1. **命令行**：`--host` / `--code` / `--serial` / `--port`
2. **环境变量**：`BAMBU_HOST` / `BAMBU_CODE` / `BAMBU_SERIAL` / `BAMBU_PORT`
3. **`config.json`**（项目根目录）
4. **首次运行询问**，填完自动保存

### 字段

| 字段 | 必填 | 说明 |
|:---|:---|:---|
| `host` | ✅ | 打印机 IP（也接受主机名） |
| `access_code` | ✅ | 访问码，8 位数字 |
| `serial` | ❌ | 序列号，留空则自动从打印机证书读取 |
| `port` | ❌ | MQTT 端口，默认 8883 |

- 配置文件路径可用 `BAMBU_MINI_PIANO_CONFIG` 改到别处（例如 U 盘）。
- `config.json` 已加入 `.gitignore`，**不会被提交**；写盘时尽量收紧权限。
- 界面与日志中访问码一律打码（`12****78`），截图分享不泄露。

---

## 演奏

### 数字谱

| 写法 | 含义 |
|:---|:---|
| `1`~`7` | 音符，默认 1 拍 |
| `0` 或 `.` | 休止 1 拍 |
| `-` | 延长前一个音 1 拍 |
| 空格 / `\|` | 分隔，不影响演奏 |

```bash
python main.py --play "3212333222355"        # 玛丽有只小羊羔
python main.py --play "1155665 4433221" --bpm 96
```

完整语法与内置曲目见 [docs/notation.md](docs/notation.md)。

### 低八度组合键

按住 **空格** 再按数字，音高降低 12 个半音：

| 操作 | 音高（stock 音域） |
|:---|:---|
| `1` | 37（C#2） |
| 空格 + `1` | 25（C#1） |

> ⚠️ `stock` 已是原厂推荐的最低段（37~49），再降八度可能发虚。
> 想稳定使用低八度，建议 `--scale mid`（1=C3，低八度落在 36~48）。

### 音量

默认 **50**（原厂提示音是 100，偏响）。`M1006` 的 `L/M/N` 必须同时写，代码已处理。

```bash
python main.py --volume 30     # 更安静
python main.py --probe-volume  # 逐档试听挑选
```

---

## 工作原理（简版）

一条发声指令长这样：

```gcode
M17                                          ; 给电机通电，否则没声
M400 S1                                      ; 等运动队列清空
M1006 S1                                     ; 打开声音系统
M1006 A0 B0 L50 C37 D12 M50 E37 F12 N50      ; 发出 do（120ms，音量 50）
M1006 W                                      ; 等播放完毕（实测不等）
M18                                          ; 电机断电复位
```

`M1006` 的 `C/E` 是 **MIDI 音符号**（60 = 中央 C），`D/F` 是时长（单位 10ms），
`L/M/N` 是音量（0~100），`A/B` 留给 TTS，音乐不要碰。

三条实测出来的硬规矩：

1. 音必须**同时**写在 `C` 和 `E` 音位上，只写一个不出声；
2. `M1006 W` 与 `M400` **都不会等声音播完**，节奏必须由电脑控制；
3. A1 / A1 mini 是**单音**机器，同一时刻只能一个音。

更细的原理、音域选择、重开声音策略见 [docs/sound.md](docs/sound.md)。

### 延迟

| 环节 | 耗时 |
|:---|--:|
| 按键检测 → 指令入队 | 0.1ms |
| 后台线程真正发出 | 1.5ms |
| 打印机处理并起振 | ~20ms |

按下到出声约 **20ms**，已接近这条链路的物理下限。

---

## 项目结构

```
Bambu-Mini-Piano/
├── main.py                  # 命令行入口
├── config.example.json      # 配置模板
├── requirements.txt         # 说明"无需第三方依赖"
├── LICENSE
├── CHANGELOG.md
├── CONTRIBUTING.md
├── docs/
│   ├── sound.md             # 发声原理与参数细节
│   ├── notation.md          # 数字谱语法与曲库
│   └── troubleshooting.md   # 疑难排查
└── bambu_mini_piano/
    ├── music.py             # 音高 / M1006 生成（纯逻辑，零依赖）
    ├── settings.py          # config.json 读写、校验、首次设置向导
    ├── mqtt.py              # 拓竹局域网 MQTT 客户端（纯标准库）
    ├── printer.py           # 连接管理、发送队列、重连看门狗
    ├── preview.py           # 电脑端试听
    ├── keys.py              # 键盘输入 / 控制台绘制
    ├── piano.py             # 主循环：交互、长音、录制、回放
    ├── selftest.py          # 离线自检
    └── console.py           # 控制台封装
```

分层原则：**`music.py` 不知道打印机存在，`mqtt.py` 不知道钢琴存在**。
想加功能（MIDI 转换、图形界面、Web 控制），替换最上层即可。

---

## 用代码调用

```python
from bambu_mini_piano import (PrinterConfig, PrinterLink, get_scale,
                              note_line, load_config, save_config)

save_config(PrinterConfig(host="192.168.1.50", access_code="12345678"))
cfg = load_config()

link = PrinterLink(cfg).connect()
link.arm()                                       # 提前开声音
scale = get_scale("stock")                       # 1 = 音高 37
link.send_now([note_line(scale.pitch_of("1"), 120)])   # do
link.send_now([note_line(scale.pitch_of("5"), 120)])   # sol
link.finish()                                    # M18 断电
link.close()
```

---

## 常见问题

<details>
<summary><b>按了键没声音</b></summary>

1. 确认打印机**局域网模式 + 开发者模式**都开着（最常见原因）；
2. `python main.py --test` 检查连接；
3. `python main.py --dry-run --play 1` 看 G 代码是否正确；
4. 确认同一时间只有一个程序连着打印机（打印机限制并发 MQTT 会话）。
</details>

<details>
<summary><b>只响一声，之后全哑</b></summary>

每段发声前必须重新打开声音通路。默认 `--rearm smart` 已处理；
若你的固件更严格，用 `--rearm full`。诊断：`python main.py --probe-sound`。
</details>

<details>
<summary><b>声音断续（哒哒哒）</b></summary>

多因补发时重复"重新起振"。默认 `--sustain auto` 已避免；
仍断续则 `python main.py --probe-tone` 选方案，或 `--sustain gate --gate-ms 2000`。
</details>

<details>
<summary><b>换音切不过去 / 一个音响很久</b></summary>

已修复早期两个 bug：松手静音会误杀新音、轻点也响满长音。
现在轻点只有 `--tap-ms`（120ms），按住才逐次加长。
</details>

更多见 [docs/troubleshooting.md](docs/troubleshooting.md)。

---

## 参与贡献

欢迎 Issue 与 PR，详见 [CONTRIBUTING.md](CONTRIBUTING.md)。提交前请先跑：

```bash
python main.py --selftest
```

## 致谢

- 拓竹（Bambu Lab）把 `M1006` 声音指令留在了原厂 G-code 里，这个项目才可能存在；
- `mqtt.py` 的报文封装与提示音重发策略，最初来自同组织的
  [BambuPatch](https://github.com/SCU-Maker-Org) 项目（同为 MIT License），
  本项目将其**内联**以保持零外部依赖。

## 免责声明

本项目为独立第三方项目，**与拓竹（Bambu Lab）官方无任何隶属或背书关系**。
所有运动与发声均通过拓竹设备原生支持的 G 代码完成，不涉及固件破解或刷写。
使用产生的风险由使用者自行承担。

## License

[MIT](LICENSE) © 2026 SCU Maker's Hardware Group

<div align="center">

**祝你的 A1 mini 弹得开心 🎵**

</div>
