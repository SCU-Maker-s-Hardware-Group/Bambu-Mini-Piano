---
name: Bug 报告
about: 报告发声 / 连接 / 演奏方面的异常
title: "[Bug] "
labels: bug
---

## 现象

<!-- 描述你听到/看到的，例如"按第二个键就没有声音" -->

## 复现步骤

1.
2.

## 诊断输出

请贴以下命令的完整输出（访问码会自动打码，贴之前自己再看一眼）：

```bash
python main.py --selftest
```

```
（把结果贴在这里）
```

```bash
python main.py --test
```

```
（把结果贴在这里）
```

如果是发声问题，再附上对应诊断：

```bash
python main.py --probe-sound    # 只响一声
python main.py --probe-tone     # 断续
python main.py --latency        # 延迟
```

## 环境

- 打印机型号：<!-- A1 mini / A1 / 其它 -->
- 固件版本：<!-- 打印机屏幕 → 设置 → 设备，或 --test 输出 -->
- 操作系统：
- Python 版本：`python --version`
- 实际执行的命令：<!-- 例如 python main.py --play "3212" -->

## 其他

<!-- 有没有同时开着 Bambu Studio / 手机 App？是否正在打印？ -->
