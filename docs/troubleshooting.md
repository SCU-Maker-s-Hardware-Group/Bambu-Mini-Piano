# 疑难排查

按"现象"查。每一步都给出可执行的命令，不要跳过 `--test` 和 `--dry-run`。

---

## 0. 先做这两个基础检查

```bash
python main.py --test        # 能不能连上、开发者模式开没开
python main.py --dry-run     # 程序认为该发什么 G 代码（不碰硬件）
```

`--test` 能连上、`--dry-run` 输出正常，说明**程序侧没问题**，剩下都是打印机行为。

---

## 1. 按了键完全没声音

| 可能原因 | 检查 |
|:---|:---|
| 局域网模式没开 | 打印机 → 设置 → 网络 |
| **开发者模式没开** | 同上。没开时 G 代码会被拒（`err_code 84033543`） |
| 电脑与打印机不在同一网段 | `ping <打印机IP>` |
| 同时有别的程序连着 | 关掉 Bambu Studio / 手机 App / 另一个本程序窗口 |
| 音量是 0 | `--volume 50` |

```bash
python main.py --test
python main.py --play 1234567 --volume 50
```

---

## 2. 只响一声，之后全哑

**原因**：`M1006` 靠电机通电振动发声，电机被释放后指令仍返回 `success`，
但一点声音都没有；同时固件会在一次发声后关闭声音通路。

**对策**：每段发声前重新打开。默认 `--rearm smart` 已处理；仍不行就加大力度：

```bash
python main.py --rearm full        # 每条都补 M17+M400 S1+M1006 S1
```

**定位**：

```bash
python main.py --probe-sound
```

它会用 4 种策略各弹 3 个音，你回答"听到几声"，程序直接告诉你用哪个 `--rearm`。

---

## 3. 声音断续（哒哒哒）

**原因**：补发时重复"重新起振"。如果每条补发都带 `M1006 S1`，等于每秒把音
重新起十次。

**对策**：默认 `--sustain auto` 已经用"轻点短、按住才加长"规避了这个问题。

```bash
python main.py --sustain auto         # 默认
python main.py --sustain gate --gate-ms 2000   # 更长单条音，接缝更少
```

**定位**：

```bash
python main.py --probe-tone
```

4 种方案各放 2 秒，回答"连续 / 断续 / 没声音"，程序给出建议参数。

---

## 4. 一个音响很久 / 轻点也拖尾

**原因**：早期版本轻点会发一条长音；现在默认 `auto` 只发 `--tap-ms`（120ms）。

```bash
python main.py --tap-ms 80        # 更短促
python main.py --gate-ms 400      # 按住时的单条上限也压低
```

如果连"按住"都不想要：`python main.py --no-hold`（按一下一个音）。

---

## 5. 换音切不过去

**原因**：早期版本在"松开旧键"时无条件发静音，而连弹时手指是"先按新键、
再松旧键"，于是新音刚响就被掐掉。

现在已修正：只有**所有键都松开**才考虑静音。若仍有问题，确认没有用
`--sustain off` 之外的旧参数，并跑一次自检：

```bash
python main.py --selftest
```

---

## 6. 第一个音特别慢

| 原因 | 对策 |
|:---|:---|
| 闲置后 MQTT 会话被踢，第一次按键才重连 | 已内置看门狗（每 4s 检查），正常不会发生 |
| 曾用 `--rearm full`（每条带 `M400 S1`，多约 60ms） | 用默认 `--rearm smart` |
| 打印机正在打印 | 等打印结束；打印中发声会抢占资源 |
| Wi-Fi 信号差 | `python main.py --latency` 看往返时间 |

期待值：按下到出声约 **20ms**。

---

## 7. 声音太响 / 太轻

```bash
python main.py --volume 50     # 默认
python main.py --volume 30     # 更轻
python main.py --probe-volume  # 逐档试听挑一个
```

---

## 8. 音色发虚、发不出来

低音和高音两端最容易"唱不出来"。

```bash
python main.py --scale mid     # 1=C3，比 stock 高一个八度，整体更稳
python main.py --scale stock   # 1=C#2，原厂推荐区间
```

用空格组合键降八度时，`stock` 会降到 25~36（低于推荐区间），
建议配 `--scale mid` 使用。

---

## 9. 键盘没反应 / 组合键无效

| 现象 | 原因 |
|:---|:---|
| 要按回车才生效 | 输入后端退化成 `stdin`。Windows 应自动用 `win32` |
| 空格 + 数字无效 | 只有能感知"按住/松开"的后端支持组合键（`win32`） |
| 按键重复触发 | 用 `--input win32` 强制走 Win32 轮询 |

```bash
python main.py --input win32
python main.py --help    # 看 --input 的可选值
```

macOS / Linux 建议 `pip install readchar`。

---

## 10. 连接偶发失败

打印机同一时刻只接受**一个** MQTT 会话。若上一条会话还没释放，握手会失败；
程序会自动重试一次。

```bash
python main.py --test
```

仍失败时：关掉 Bambu Studio、手机 App，等 5 秒再试。

---

## 11. 提交前的自检

```bash
python main.py --selftest
```

131 项检查全部通过（不需要打印机）。它覆盖：音高映射、M1006 拼装、
频率换算、数字谱解析、配置读写校验、MQTT 报文编码、长音/连奏/换音逻辑、
实时发送队列、默认值一致性。

如果失败，请把输出贴到 Issue 里。
