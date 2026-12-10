# 参与贡献

感谢你愿意帮忙！这个项目的目标是**用最少的依赖、最清楚的代码，把 A1 mini 变成一件乐器**。

---

## 快速上手

```bash
git clone https://github.com/SCU-Maker-s-Hardware-Group/Bambu-Mini-Piano.git
cd Bambu-Mini-Piano
python main.py --selftest      # 不需要打印机，应该 131 项全绿
```

只有 `PyYAML`? 不，**连它也不需要**——项目只用 Python 标准库（3.9+）。

---

## 提交前必做

```bash
python main.py --selftest
```

自检覆盖了纯逻辑部分（音高、G 代码拼装、数字谱、配置、MQTT 报文、长音与连奏、
发送队列、默认值一致性）。**新增功能请顺手加检查项**，这样别人改坏时能立刻发现。

如果你动了发声相关的逻辑，最好也验证一次真机：

```bash
python main.py --play 1234567          # 音阶
python main.py --play "3212333222355"  # 一小段旋律
```

---

## 代码约定

### 分层不能破

```
music.py    纯逻辑：音高 → G 代码。不许 import 网络/IO
mqtt.py     网络：只说 MQTT，不许 import 钢琴相关
printer.py  桥接 + 队列 + 重连
piano.py    交互逻辑
keys.py     输入与显示
```

提交前问自己一句：**`music.py` 知道打印机存在吗？** 如果知道，说明层次错了。

### 注释要写「为什么」

这个项目里几乎每个反直觉的写法都对应一次实测踩坑，例如：

- 为什么音要同时写 `C` 和 `E`（只写一个不出声）；
- 为什么补发不能带 `M1006 S1`（会哒哒哒）；
- 为什么松手不能无条件发静音（会掐掉新音）。

改这些地方时，请把**新的实测结论**写进注释，而不只是改代码。

### 风格

- Python 3.9+，类型注解用 `typing.List/Dict/Optional`（不用 `list[str]`）
- 中文注释与提示信息（目标用户是中文社区），代码标识符用英文
- 命令行帮助与错误提示要**能直接告诉用户下一步做什么**

---

## 报告问题

请附上：

1. `python main.py --selftest` 的结果
2. `python main.py --test` 的输出（**访问码会自动打码**，但贴之前请自己再看一眼）
3. 打印机型号与固件版本
4. 你实际执行的命令

如果是发声问题，先跑对应的诊断并把结果贴上：

```bash
python main.py --probe-sound     # 只响一声
python main.py --probe-tone      # 断续
python main.py --latency         # 延迟
```

---

## 提交 PR

- 一个 PR 只做一件事
- 说明**现象 → 原因 → 改法**，附真机验证结果（如果有）
- 不要提交 `config.json`（含访问码）或 `__pycache__`

---

## 可以做什么

不知道从哪开始？这些都不错：

- 支持其它机型（P2S / A1 / H2D 的声音参数不同）
- 把 MIDI 转成 `M1006`（项目已有数字谱，MIDI 是自然延伸）
- 更好的节奏表达（附点、连音线、三连音）
- 图形界面 / Web 控制
- 音色研究：不同 `D` 与音高下的听感，做成"音色预设"
