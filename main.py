"""Bambu Mini Piano 启动入口（命令行）。

常用方式::

    python main.py --setup            # 第一次：设置打印机 IP 和访问码
    python main.py                    # 开始弹琴
    python main.py --demo             # 不连打印机，只用电脑试听
    python main.py --dry-run          # 不连打印机，打印出要发的 G 代码
    python main.py --selftest         # 离线自检（不需要打印机）

打印机的 IP / 访问码保存在本项目自己的 config.json 里，也可以用
--host / --code 临时覆盖，或用环境变量 BAMBU_HOST / BAMBU_CODE。
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bambu-mini-piano",
        description="用拓竹 A1 mini 弹钢琴：数字键 1~7 = do re mi fa sol la si",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n"
               "  python main.py --setup\n"
               "  python main.py --demo\n"
               "  python main.py --play 1234567 --scale mid\n")

    g = p.add_argument_group("打印机连接（保存在本项目 config.json）")
    g.add_argument("--setup", action="store_true",
                   help="交互式设置打印机 IP / 访问码（存进 config.json）")
    g.add_argument("--test", action="store_true",
                   help="测试当前配置能否连上打印机，然后退出")
    g.add_argument("--latency", action="store_true",
                   help="测量到打印机的往返延迟，并验证发声直发通路")
    g.add_argument("--probe-sound", action="store_true", dest="probe_sound",
                   help="逐个试 4 种发声策略，定位只响一声之类的问题")
    g.add_argument("--probe-tone", action="store_true", dest="probe_tone",
                   help="试 4 种持续发声方案，找出听感连续的那个")
    g.add_argument("--probe-volume", action="store_true", dest="probe_volume",
                   help="逐档试音量，挑一个你觉得舒服的")
    g.add_argument("--host", default="", help="打印机 IP（临时覆盖已保存的）")
    g.add_argument("--code", default="", help="访问码 8 位数字（临时覆盖）")
    g.add_argument("--serial", default="", help="序列号（一般留空自动获取）")
    g.add_argument("--port", type=int, default=0, help="MQTT 端口，默认 8883")
    g.add_argument("--config", default="",
                   help="指定配置文件路径（默认 ./config.json）")
    g.add_argument("--rearm", default="smart",
                   choices=["smart", "full", "sound", "never"],
                   help="每段发声前重新开声音的方式："
                        "smart=每条只补 M1006 S1，闲置久了才补 M17（默认，最快）；"
                        "full=每条补 M17+M400 S1+M1006 S1（保险但慢约 60ms）；"
                        "sound=每条只补 M1006 S1；never=只在开始时开一次")

    g = p.add_argument_group("弹奏")
    g.add_argument("--scale", default="stock", choices=["stock", "mid", "high"],
                   help="音域：stock=原厂推荐(37~49) mid/high 更高更亮")
    g.add_argument("--volume", type=int, default=5,
                   help="音量 0~100，默认 50（原厂提示音是 100，比较响）")
    g.add_argument("--duration", type=int, default=120,
                   help="点一下的时长（毫秒），越大越慢")
    g.add_argument("--no-hold", action="store_true",
                   help="关闭「按住=长音」，按一下一个音")
    g.add_argument("--sustain", default="auto",
                   choices=["auto", "gate", "retrigger", "off"],
                   help="按住时怎么持续发声："
                        "auto=轻点短音、按住才加长（默认）；"
                        "gate=固定发长音；retrigger=固定间隔补发；off=只发一次")
    g.add_argument("--tap-ms", type=float, default=120.0,
                   help="auto 模式下轻点的音长（毫秒），默认 120；越小越干脆")
    g.add_argument("--cut", action="store_true", dest="cut",
                   help="全部松开时补一条静音，立刻掐断余音"
                        "（默认不掐：连奏更顺；想听断奏时加这个）")
    g.add_argument("--sustain-ms", type=float, default=100.0,
                   help="retrigger 模式的补发间隔（毫秒），默认 100")
    g.add_argument("--gate-ms", type=float, default=800.0,
                   help="单条音的上限（毫秒）：auto 加长的天花板 / gate 的固定长度，默认 800")
    g.add_argument("--cycle", type=int, default=1,
                   help="每个音重复次数（试听用）")
    g.add_argument("--play", default="",
                   help="直接弹一段数字谱，例如 3212333222355；"
                        "0 或 . 表示休止，- 表示延长前一个音")
    g.add_argument("--song", default="",
                   choices=["mary", "twinkle", "ode", "tigers", "scale"],
                   help="弹内置曲目（mary=玛丽有只小羊羔 twinkle=小星星 "
                        "ode=欢乐颂 tigers=两只老虎 scale=音阶）")
    g.add_argument("--bpm", type=float, default=120.0,
                   help="速度：每分钟多少拍，默认 120（越大越快）")
    g.add_argument("--octave", type=int, default=0,
                   help="整体移八度：-1 = 低八度，1 = 高八度（默认 0）")
    g.add_argument("--slow", action="store_true",
                   help="慢速模式：一个音一个音地发（默认整句一次发，更连贯）")
    g.add_argument("--loop-play", type=int, default=1,
                   help="配合 --play：整串重复次数")

    g = p.add_argument_group("其它")
    g.add_argument("--demo", action="store_true",
                   help="不连打印机，只做电脑端试听")
    g.add_argument("--dry-run", action="store_true", dest="dry_run",
                   help="不连打印机，打印将要发送的 G 代码")
    g.add_argument("--no-preview", action="store_true",
                   help="不在电脑上同步试听")
    g.add_argument("--preview", default="auto",
                   choices=["auto", "winsound", "sine", "none"],
                   help="电脑试听方式")
    g.add_argument("--input", default="auto",
                   choices=["auto", "win32", "msvcrt", "readchar", "stdin"],
                   help="键盘输入后端；win32 支持长音，推荐")
    g.add_argument("--no-hud", action="store_true", help="不原地刷新琴键条")
    g.add_argument("--dry-run-out", default="",
                   help="把 G 代码另存到该文件")
    g.add_argument("--selftest", action="store_true", help="离线自检后退出")
    g.add_argument("--log-level", default="WARNING")
    return p


def make_options(args):
    from bambu_mini_piano.piano import PianoOptions

    return PianoOptions(
        scale=args.scale,
        duration_ms=max(30, args.duration),
        volume=max(0, min(100, args.volume)),
        hold=not args.no_hold,
        preview=args.preview,
        input_backend=args.input,
        play_preview=not args.no_preview,
        hud=not args.no_hud,
        cycle_len=max(1, args.cycle),
        octave=max(-3, min(3, int(getattr(args, "octave", 0) or 0))),
        sustain=getattr(args, "sustain", "auto"),
        sustain_ms=max(40.0, float(getattr(args, "sustain_ms", 100.0) or 100.0)),
        gate_ms=max(100.0, float(getattr(args, "gate_ms", 1500.0) or 1500.0)),
        tap_ms=max(40.0, float(getattr(args, "tap_ms", 120.0) or 120.0)),
        cut_silence=bool(getattr(args, "cut", False)),
    )


def get_config(args, interactive: bool = True):
    """按 命令行 > 环境变量 > config.json > 询问 的顺序拿到配置。"""
    from bambu_mini_piano.settings import resolve_config

    path = Path(args.config) if args.config else None
    return resolve_config(host=args.host, code=args.code,
                          serial=args.serial, port=args.port,
                          path=path, interactive=interactive)


def run_dry_run(args) -> int:
    """只打印 G 代码，不连打印机。适合先看清楚发的是什么。"""
    from bambu_mini_piano import music

    scale = music.get_scale(args.scale)
    text = args.play or ""
    if getattr(args, "song", ""):
        title, text = music.get_song(args.song)
        print(f"《{title}》")
    if not text.strip():
        text = "1234567"

    print(f"音域：{scale.name}  1 = {music.pitch_name(scale.base)}"
          f"（{scale.base}）")
    print("数字键 -> 音高 / 频率 / 唱名：")
    zh = {1: "do", 2: "re", 3: "mi", 4: "fa", 5: "sol", 6: "la", 7: "si"}
    for i in range(1, 8):
        p = scale.pitch_of(str(i))
        print(f"  {i}  ->  {p:>3}  {music.pitch_name(p):<3}"
              f" {music.pitch_to_hz(p):7.1f}Hz  {zh[i]}")

    bpm = float(getattr(args, "bpm", 120.0) or 120.0)
    body, total_ms = music.phrase_lines(text, scale=scale, bpm=bpm,
                                        volume=args.volume)
    lines = music.arm_lines() + body + music.tail_lines(release=True)

    print(f"\n数字谱：{text}")
    print(f"速度：{bpm:.0f} BPM（每拍 {60000.0 / bpm:.0f}ms），"
          f"全长 {total_ms / 1000:.1f} 秒，{len(body)} 条发声指令")
    print("\n要发送的 G 代码（整段作为一条消息发出去）：")
    print("\n".join(lines))
    if args.dry_run_out:
        Path(args.dry_run_out).write_text("\n".join(lines) + "\n",
                                          encoding="utf-8")
        print(f"\n已保存到 {args.dry_run_out}")
    return 0


def make_link(cfg, args=None):
    """按命令行里的 --rearm 策略建立连接对象（尚未 connect）。"""
    from bambu_mini_piano.printer import PrinterLink

    rearm = getattr(args, "rearm", "smart") if args is not None else "smart"
    return PrinterLink(cfg, rearm=rearm)


def run_probe_sound(args) -> int:
    """逐个试几种发声策略，用耳朵判断哪种在你的机器上有效。

    为什么要这个：不同机型/固件的"声音通路"行为不完全一样。社区反馈里
    最常见的就是"只响一声，后面全哑"——原因通常是固件在一次发声结束后
    关掉了声音通路，必须重新 ``M1006 S1``。这个命令把几种可能一次试完，
    你只要回答"听到了几声"，就能定位到底属于哪种情况。
    """
    import time

    from bambu_mini_piano import music
    from bambu_mini_piano.settings import ConfigError

    try:
        cfg = get_config(args)
    except ConfigError as e:
        print(f"配置有问题：{e}", file=sys.stderr)
        return 1

    scale = music.get_scale("stock")
    notes = [music.note_line(scale.pitch_of(d), 200, 100) for d in "135"]

    print(f"连接 {cfg.masked()} …")
    link = make_link(cfg, args).connect()
    base_rearm = link.rearm
    try:
        print(f"已连接：{link.serial}")
        print("")
        print("接下来会试 4 种发法，每种都是 3 个音（do mi sol，各 0.2 秒）。")
        print("请仔细听，记住每种**响了几声**。")
        input("准备好后按回车开始…")

        def attempt(title: str, payloads: list, rearm: str,
                    gap: float = 0.45) -> None:
            print(f"\n--- {title} ---")
            link.rearm = rearm
            link.arm(force=True)
            time.sleep(0.3)
            for p in payloads:
                link.send_now(p)
                time.sleep(gap)
            link.flush(timeout=3.0)
            time.sleep(0.6)
            heard = input("  听到了几声？（0/1/2/3）> ").strip() or "?"
            results.append((title, heard))

        results: list = []

        attempt("策略 1：只在开始时开声音，每个音单独发", [notes[0:1], notes[1:2], notes[2:3]],
                link.REARM_NEVER)

        attempt("策略 2：每个音前面补 M1006 S1（当前默认）",
                [notes[0:1], notes[1:2], notes[2:3]], link.REARM_SOUND)

        attempt("策略 3：每个音前面补 M17+M400 S1+M1006 S1",
                [notes[0:1], notes[1:2], notes[2:3]], link.REARM_FULL)

        attempt("策略 4：三个音一次性发（和原厂 G-code 一样连成一串）",
                [notes], link.REARM_FULL, gap=0.0)

        print("\n" + "=" * 60)
        print("  结果：")
        for title, heard in results:
            print(f"    {title[:26]:<28} 听到 {heard} 声")
        print("=" * 60)

        def heard_3(row):
            return row[1].strip() == "3"

        good = [t for t, h in results if heard_3((t, h))]
        if good:
            print(f"  能连续响 3 声的是：{good[0]}")

        if heard_3(results[3]):
            print("  → 建议保持默认（--rearm sound），三种都正常。")
        elif heard_3(results[2]):
            print("  → 你的固件需要完整重开：请用 --rearm full")
        elif heard_3(results[1]):
            print("  → 默认参数（--rearm sound）即可")
        elif heard_3(results[0]):
            print("  → 只在开始时开一次就够：可用 --rearm never")
        else:
            print("  → 都没能连续响 3 声。请检查：")
            print("     1) 开发者模式是否开启（否则只部分命令被执行）")
            print("     2) 打印机是否在打印中（会抢占声音通路）")
            print("     3) 运行 python main.py --latency 看命令是否都被接受")
        return 0
    finally:
        try:
            link.rearm = base_rearm
            link.finish()
        except Exception:  # noqa: BLE001
            pass
        link.close()


def run_probe_volume(args) -> int:
    """逐档试音，找出你觉得舒服的音量。

    音量就是 M1006 的 ``L/M/N``（0~100）。不同机器/固件的响度曲线不一样，
    同一串数字在 A1 mini 和 P2S 上听着完全不同，所以最好的办法是现场听。
    """
    import time

    from bambu_mini_piano import music
    from bambu_mini_piano.settings import ConfigError

    try:
        cfg = get_config(args)
    except ConfigError as e:
        print(f"配置有问题：{e}", file=sys.stderr)
        return 1

    scale = music.get_scale(args.scale)
    levels = [100, 70, 50, 35, 20, 10]
    print(f"连接 {cfg.masked()} …")
    link = make_link(cfg, args).connect()
    try:
        print(f"已连接：{link.serial}")
        print("\n同一个音（mi），从响到轻依次放一遍，每档 0.6 秒。")
        input("准备好后按回车开始…")
        link.arm()
        for v in levels:
            print(f"  音量 {v:>3} …", end="", flush=True)
            for _ in range(2):
                link.send_now([music.note_line(scale.pitch_of("3"), 300, v)])
                time.sleep(0.3)
            link.flush(timeout=2.0)
            time.sleep(0.15)
            print(" 完成")
        link.finish()

        print("\n" + "=" * 56)
        ans = input("  哪个音量最合适？（填数字，或回车跳过）> ").strip()
        if ans.isdigit():
            v = max(0, min(100, int(ans)))
            print(f"\n  以后这样启动就是该音量：\n"
                  f"    python main.py --volume {v}")
            print(f"  （也可以直接改代码里的默认值：main.py 的 --volume 与 "
                  f"piano.py 的 volume）")
        else:
            print("  已跳过。随时可用 --volume 调整。")
        return 0
    finally:
        try:
            link.finish()
        except Exception:  # noqa: BLE001
            pass
        link.close()


def run_probe_tone(args) -> int:
    """现场试 4 种"持续发声"方案，用耳朵选出不断续的那个。

    背景：M1006 只能"响一声"，要一直响就得不停补发。补发方式不同，
    听感差别很大（有的会有哒哒哒的重复起振声）。这个命令逐个放 2 秒，
    你只要回答"连续 / 断续"，就能定下参数。
    """
    import time

    from bambu_mini_piano import music
    from bambu_mini_piano.settings import ConfigError

    try:
        cfg = get_config(args)
    except ConfigError as e:
        print(f"配置有问题：{e}", file=sys.stderr)
        return 1

    scale = music.get_scale("stock")
    pitch = scale.pitch_of("3")
    print(f"连接 {cfg.masked()} …")
    link = make_link(cfg, args).connect()
    base_rearm = link.rearm
    results = []
    try:
        print(f"已连接：{link.serial}")
        print("\n每个方案都会按住 2 秒（同一个音 mi），请听是否**连续**。")
        input("准备好后按回车开始…")

        def run(title: str, sender) -> None:
            print(f"\n--- {title} ---")
            link.arm(force=True)
            time.sleep(0.25)
            sender()
            link.flush(timeout=4.0)
            time.sleep(0.5)
            ans = input("  听感？（1=连续  2=断续  3=没声音）> ").strip() or "?"
            results.append((title, ans))

        def gate_long():
            # 一条 2 秒的长音：最纯粹的"持续"
            link.send_now([music.note_line(pitch, 2000, 100)])

        def retrigger(duration_ms: float, interval_ms: float):
            def _f():
                t0 = time.time()
                while time.time() - t0 < 2.0:
                    link.send_now([music.note_line(pitch, duration_ms, 100)],
                                  rearm="never")
                    time.sleep(interval_ms / 1000.0)
            return _f

        run("方案1：单条 2 秒长音（最像持续音）", gate_long)
        run("方案2：每 100ms 补发，音长 200ms（重叠补发）",
            retrigger(200, 100))
        run("方案3：每 50ms 补发，音长 100ms（更密）",
            retrigger(100, 50))
        run("方案4：每 200ms 补发，音长 400ms（更疏、省流量）",
            retrigger(400, 200))

        # ★ 关键：验证"松手静音"到底生不生效。
        # 长音 3 秒，但 0.8 秒后就发静音；如果只听到 0.8 秒，说明掐断有效。
        print("\n--- 方案5：3 秒长音，0.8 秒后立刻发静音 ---")
        link.arm(force=True)
        time.sleep(0.25)
        link.send_now([music.note_line(pitch, 3000, 100)])
        time.sleep(0.8)
        link.send_now([music.silence_line()], rearm="never")
        link.flush(timeout=4.0)
        time.sleep(0.6)
        ans5 = input("  响了多久？（1=马上就停了  2=响满 3 秒没停）> ").strip()
        results.append(("方案5：松手静音是否生效", ans5))

        print("\n" + "=" * 62)
        for title, ans in results:
            if title.startswith("方案5"):
                mark = {"1": "生效 ✓（按一下就是一下）",
                        "2": "没生效（松手后还会拖尾）"}.get(ans, "?")
            else:
                mark = {"1": "连续 ✓", "2": "断续", "3": "没声音"}.get(ans, "?")
            print(f"  {title[:34]:<36} {mark}")
        print("=" * 62)
        cut_ok = any(t.startswith("方案5") and a == "1"
                     for t, a in results)
        good = [t for t, a in results
                if not t.startswith("方案5") and a == "1"]
        if good:
            print(f"  → 最连续的是：{good[0]}")
            if "长音" in good[0]:
                print("     建议：python main.py --sustain gate --gate-ms 2000")
            else:
                print("     建议：python main.py --sustain retrigger --sustain-ms 100")
        if not cut_ok:
            print("  ⚠ 松手静音没生效：轻点会响满整条音长。")
            print("     对策：把音长调短，让尾巴自然结束——")
            print("       python main.py --tap-ms 120 --gate-ms 400")
        else:
            print("  ✓ 松手静音有效：轻点就是一下，按住才会持续。")
        return 0
    finally:
        try:
            link.rearm = base_rearm
            link.finish()
        except Exception:  # noqa: BLE001
            pass
        link.close()


def run_play(args, link) -> int:
    """--play / --song：把一段旋律弹出来。

    默认走**整句一次发**（fast）：所有音装进一条 MQTT 消息，由固件按
    各音的时长连续播放。这样整句的节奏由机器自己保证，不受网络抖动影响，
    听感就是连贯的一段旋律，而不是"一个音一顿"。
    """
    import time

    from bambu_mini_piano import music
    from bambu_mini_piano.preview import make_player

    scale = music.get_scale(args.scale)

    # 曲谱来源：--song 优先，其次 --play 的数字谱
    text = args.play or ""
    if getattr(args, "song", ""):
        title, text = music.get_song(args.song)
        print(f"《{title}》")
    tokens = music.parse_phrase(text)
    if not tokens:
        print("没有可弹的音。--play 用 1~7 表示音，0 或 . 表示休止，- 表示延长")
        return 1

    bpm = float(getattr(args, "bpm", music.DEFAULT_BPM) or music.DEFAULT_BPM)
    octv = max(-3, min(3, int(getattr(args, "octave", 0) or 0)))
    lines, total_ms = music.phrase_lines(
        text, scale=scale, bpm=bpm, volume=args.volume, octave=octv)
    n_notes = sum(1 for k, _b in tokens if k > 0)
    loops = max(1, args.loop_play)

    oct_note = "" if octv == 0 else f"，{'低' if octv < 0 else '高'}{abs(octv)}八度"
    print(f"{scale.name}：{n_notes} 个音，{bpm:.0f} BPM{oct_note}，"
          f"每拍 {60000.0 / bpm:.0f}ms，全长 {total_ms * loops / 1000:.1f} 秒")

    player = make_player(args.preview) if not args.no_preview else None

    if getattr(args, "slow", False):
        # 慢速模式：逐个音发，方便观察/调试（会有网络空隙）
        shift = 12 * octv
        for _ in range(loops):
            for key, beats in tokens:
                ms = music.beats_to_ms(beats, bpm)
                if key > 0:
                    pitch = music.clamp_pitch(
                        scale.pitch_of(str(key)) + shift)
                    if link is not None:
                        link.send_now([music.note_line(pitch, ms, args.volume)])
                    if player is not None:
                        player.play(pitch, ms, args.volume)
                    else:
                        time.sleep(ms / 1000.0)
                else:
                    time.sleep(ms / 1000.0)
        if link is not None:
            link.finish()
        if player is not None:
            player.close()
        return 0

    # ★ 快速模式：整句一条消息发出去
    body = lines * loops
    if link is not None:
        link.arm()                       # 先通电开声音
        t0 = time.time()
        link.send_now(body)              # 一条消息装下整段旋律
        dt = (time.time() - t0) * 1000.0
        link.flush(timeout=5.0)
        print(f"  整段已发出（入队 {dt:.1f}ms，实际发送 "
              f"{link.last_send_ms:.1f}ms，共 {len(body)} 条指令）")
    if player is not None:
        # 电脑端同步试听：逐个音放出，节奏和打印机一致
        shift = 12 * octv
        for _ in range(loops):
            for key, beats in tokens:
                ms = music.beats_to_ms(beats, bpm)
                if key > 0:
                    player.play(music.clamp_pitch(
                        scale.pitch_of(str(key)) + shift), ms, args.volume)
                else:
                    time.sleep(ms / 1000.0)
    elif link is not None:
        # 没开电脑试听：等打印机把这段放完再收尾，否则 M18 会把声音掐断
        time.sleep(total_ms * loops / 1000.0 + 0.2)
    else:
        time.sleep(total_ms * loops / 1000.0)

    if link is not None:
        link.finish()
    if player is not None:
        player.close()
    return 0


def run_latency(args) -> int:
    """--latency：量一下本机到打印机的往返延迟，顺便验证声音能开。

    这一项很能说明"实时性"的底子：
      * RTT < 15ms  → 手感很跟手；
      * RTT 15~40ms → 正常局域网，够用；
      * RTT > 40ms  → 可能有 Wi-Fi 干扰 / 走了中继，建议改用有线或靠近路由器。
    """
    from bambu_mini_piano.settings import ConfigError
    import time

    try:
        cfg = get_config(args)
    except ConfigError as e:
        print(f"配置有问题：{e}", file=sys.stderr)
        return 1

    print(f"连接 {cfg.masked()} …")
    link = make_link(cfg, args).connect()
    try:
        print(f"已连接：{link.serial}  状态：{link.print_state() or '?'}")
        print("测量往返延迟（M400 探针，5 次）…")
        stat = link.client.measure_latency(rounds=5)
        if not stat["rounds"]:
            print("✗ 没收到任何回执，打印机可能拒绝执行 G 代码（检查开发者模式）")
            return 1
        print(f"  往返：最低 {stat['min']:.0f}ms  平均 {stat['avg']:.0f}ms"
              f"  最高 {stat['max']:.0f}ms")
        if stat["avg"] < 15:
            print("  ✓ 很跟手")
        elif stat["avg"] < 40:
            print("  ✓ 正常局域网水平，够用")
        else:
            print("  ! 偏慢，可能有 Wi-Fi 干扰或走了中继")

        print("测试开声音…")
        t0 = time.time()
        link.arm()
        print(f"  ✓ 已就绪（{(time.time() - t0) * 1000:.0f}ms）")

        print("测试直发（不等回执的 5 个音）…")
        from bambu_mini_piano import music
        scale = music.get_scale(args.scale)
        t0 = time.time()
        for i in range(5):
            link.send_now([music.note_line(scale.pitch_of(str(i % 7 + 1)),
                                          args.duration, args.volume)])
        enqueue_ms = (time.time() - t0) * 1000.0
        link.flush(timeout=3.0)
        print(f"  5 个音入队共 {enqueue_ms:.1f}ms（每次 "
              f"{enqueue_ms / 5:.2f}ms），后台实际发送 "
              f"{getattr(link, 'last_send_ms', 0):.1f}ms/条")
        link.finish()
        print("✓ 通路正常，可以开始弹了")
        return 0
    finally:
        link.close()


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.WARNING),
        format="%(levelname)-7s %(name)-24s %(message)s")

    # ---- 离线自检 ----
    if args.selftest:
        from bambu_mini_piano import selftest
        return selftest.run()

    # ---- 只打印 G 代码 ----
    if args.dry_run:
        return run_dry_run(args)

    from bambu_mini_piano.settings import ConfigError

    # ---- --setup：交互式设置 ----
    if args.setup:
        from bambu_mini_piano.settings import prompt_setup
        try:
            cfg = prompt_setup(path=Path(args.config) if args.config else None)
        except ConfigError as e:
            print(f"设置失败：{e}", file=sys.stderr)
            return 1
        ans = input("  现在就测试一下连接吗？[Y/n]：").strip().lower()
        if ans in ("", "y", "yes"):
            from bambu_mini_piano.printer import probe
            print("  正在连接…")
            ok, msg = probe(cfg)
            print(("  ✓ " if ok else "  ✗ ") + msg.replace("\n", "\n    "))
        return 0

    # ---- --test：只测连接 ----
    if args.test:
        from bambu_mini_piano.printer import probe
        try:
            cfg = get_config(args)
        except ConfigError as e:
            print(f"配置有问题：{e}", file=sys.stderr)
            return 1
        print(f"正在连接 {cfg.masked()} …")
        ok, msg = probe(cfg)
        print(("✓ " if ok else "✗ ") + msg)
        return 0 if ok else 1

    # ---- --probe-volume：挑音量 ----
    if args.probe_volume:
        return run_probe_volume(args)

    # ---- --probe-tone：现场试持续发声方案 ----
    if args.probe_tone:
        return run_probe_tone(args)

    # ---- --probe-sound：现场定位发声问题 ----
    if args.probe_sound:
        return run_probe_sound(args)

    # ---- --latency：测往返延迟 ----
    if args.latency:
        return run_latency(args)

    # ---- 连打印机 ----
    link = None
    if not args.demo:
        from bambu_mini_piano.printer import PianoError
        try:
            cfg = get_config(args)          # 首次运行会在这里询问并保存
            print(f"连接打印机 {cfg.masked()} …")
            link = make_link(cfg, args).connect()
            print(f"已连接：{link.serial}  状态：{link.print_state() or '?'}")
            print(f"发音策略：{link.rearm}"
                  + ("（每个音前补 M1006 S1）" if link.rearm == "sound" else ""))
            reason = link.busy_reason()
            if reason:
                print(f"警告：{reason}，此时弹琴会盖掉打印进度提示音。")
        except ConfigError as e:
            print(f"配置有问题：{e}", file=sys.stderr)
            return 1
        except PianoError as e:
            print(f"连接失败：{e}", file=sys.stderr)
            print("可以先用 --demo 离线试听，确认程序本身正常。",
                  file=sys.stderr)
            return 1
        except Exception as e:  # noqa: BLE001
            print(f"连接失败：{type(e).__name__}: {e}", file=sys.stderr)
            print("可以先用 --demo 离线试听，确认程序本身正常。",
                  file=sys.stderr)
            return 1

    try:
        if args.play or getattr(args, "song", ""):
            return run_play(args, link)
        from bambu_mini_piano.console import Console
        from bambu_mini_piano.piano import BambuPiano
        piano = BambuPiano(make_options(args), link=link, console=Console())
        return piano.run()
    finally:
        if link is not None:
            try:
                link.finish()
                link.close()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    sys.exit(main())
