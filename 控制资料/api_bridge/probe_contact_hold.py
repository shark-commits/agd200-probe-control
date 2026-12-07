"""AGD200 探针接触-扫描流程（电脑端位置环，控制器内部力控不启用）。

流程：
1. 连控制器；连不上 -> 直接打印"连接失败，需要重启控制器"并退出。
2. 使能伺服 -> 移动中位 -> 停住，等待回车。
3. 回车后下探；一旦检测到电压变化（接触）立刻进入扫描模式。
4. 扫描模式：比例微调保持微弱接触，全程采样并写入独立 CSV；等待回车退出。
5. 沿分离方向回中位，验证停稳后保持使能。
6. 可选 --park-end：现场确认工件移开后移至停车位置，验证到位再下使能。

安全：除最后一步在最低点下使能外，全程保持使能；任何异常先 AStop 停稳。
方向按实测：位置增大=向下压；下压使 AIn1 电压变负；delta = 零点 - 电压。
"""
import argparse
import csv
from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
from pathlib import Path
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import deque
from statistics import median

import agito_bridge as bridge

STATUS_KEYS = ("APos", "AMotionStat", "AMotorOn", "AConFlt", "AAInPort[1]")
POLL_S = 0.010
CONFIRM_S = 0.015
GAP_S = 0.050
HEADER = ("t_s", "phase", "position_counts", "motion", "enabled", "fault",
          "input_mv", "zero_mv", "drop_mv", "scan_measured",
          "input_filt_mv", "drop_filt_mv")  # input_mv/drop_mv 为原始值；后者为控制判据所用
VIEW_HTML = Path(__file__).with_name("probe_live_view.html")

# 实时监视：采样线程写 LIVE，HTTP 线程读；只在本进程内，不碰控制器会话。
LIVE = {"lock": threading.Lock(), "data": {"ok": False}, "target": 50.0}


class LiveHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/api/live"):
            with LIVE["lock"]:
                body = json.dumps(LIVE["data"], ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
        else:
            body = VIEW_HTML.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_live_server(port):
    """启动本地只读监视页；端口占用则只提示，不影响主流程。"""
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), LiveHandler)
    except OSError as exc:
        print(f"实时监视页未启动（端口 {port} 被占用）：{exc}", flush=True)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"实时监视页：http://127.0.0.1:{port}/  （在浏览器打开，别点控制面板的连接）", flush=True)
    return srv


@dataclass(frozen=True)
class Sample:
    pos: int
    motion: int
    enabled: int
    fault: int
    voltage: int


class ContactDetector:
    """压降连续确认，滤掉单点尖峰。"""
    def __init__(self, threshold):
        self.threshold = threshold
        self.since = None
        self.last = None

    def observe(self, now, drop):
        if drop is None or drop < self.threshold:
            self.since = None
        elif self.since is None or now - self.last > GAP_S:
            self.since = now
        self.last = now
        return self.since is not None and now - self.since >= CONFIRM_S




class ZeroTracker:
    """只在外部确认悬空时跟踪零点，接触阶段保持最后的估计。"""
    def __init__(self, tau=5.0, max_rate=1.0):
        if tau <= 0 or max_rate <= 0:
            raise ValueError("零点跟踪参数必须为正")
        self.tau = tau
        self.max_rate = max_rate
        self.zero = None
        self.previous = None

    def update(self, now, voltage, clear_confirmed, max_rate=None):
        if not math.isfinite(now) or not math.isfinite(voltage):
            raise ValueError("零点跟踪输入必须有限")
        if self.previous is not None and now < self.previous:
            raise ValueError("零点跟踪时间必须递增")
        dt = 0 if self.previous is None else now - self.previous
        self.previous = now
        if not clear_confirmed:
            return self.zero
        if self.zero is None:
            self.zero = float(voltage)
        else:
            rate = self.max_rate if max_rate is None else max_rate
            if rate <= 0:
                raise ValueError("零点跟踪速率必须为正")
            change = (1 - math.exp(-dt / self.tau)) * (voltage - self.zero)
            self.zero += max(-rate * dt, min(change, rate * dt))
        return self.zero


def compensation_test(device, args, writer):
    """仅记录悬空零点跟踪效果，不下发任何使能或运动命令。"""
    tracker = ZeroTracker()
    start = time.monotonic()
    initial = device.sample()
    next_print = 5.0
    while time.monotonic() - start < args.zero_comp_test_seconds:
        state = device.sample()
        if state.motion != 0 or state.fault != 0 or abs(state.pos - initial.pos) > 10:
            raise RuntimeError("零点补偿试验期间轴状态变化，结束记录")
        now = time.monotonic() - start
        zero = tracker.update(now, state.voltage, clear_confirmed=True)
        writer.writerow((now, "zero_comp_test", state.pos, state.motion, state.enabled,
                         state.fault, state.voltage, zero, zero - state.voltage, ""))
        if now >= next_print:
            print(f"悬空补偿 {now:.0f}s：输入 {state.voltage} mV，"
                  f"跟踪零点 {zero:.2f} mV，残差 {zero-state.voltage:+.2f} mV", flush=True)
            next_print += 5
        time.sleep(0.05)


def zero_statistics(samples):
    """用五个时间分段的均值估计悬空漂移，保留原始记录。"""
    if len(samples) < 20:
        raise RuntimeError("悬空取零的有效样本不足")
    duration = samples[-1][0] - samples[0][0]
    if duration <= 0:
        raise RuntimeError("悬空取零时间无效")
    blocks = [[] for _ in range(5)]
    for timestamp, value in samples:
        index = min(4, int((timestamp - samples[0][0]) / duration * 5))
        blocks[index].append((timestamp, value))
    points = []
    for block in blocks:
        if len(block) < 3:
            raise RuntimeError("悬空取零的有效样本不足")
        ordered = sorted(block, key=lambda item: item[1])
        trim = len(ordered) // 20
        core = ordered[trim:len(ordered) - trim] if trim else ordered
        points.append((sum(t for t, _ in core) / len(core),
                       sum(v for _, v in core) / len(core)))
    average_t = sum(t for t, _ in points) / len(points)
    average_v = sum(v for _, v in points) / len(points)
    slope = sum((t - average_t) * (v - average_v) for t, v in points) / sum(
        (t - average_t) ** 2 for t, _ in points)
    values = sorted(value for _, value in samples)
    trim = len(values) // 20
    core = values[trim:len(values) - trim]
    mu = sum(core) / len(core)
    sigma = (sum((v - mu) ** 2 for v in core) / len(core)) ** 0.5
    # 取最后一段均值为起始零点，减少缓慢残留漂移的时间偏差。
    return points[-1][1], sigma, slope


def correction(drop, target, band):
    """返回沿下探方向的修正符号：压过了就回退(-1)，压不够就前进(+1)。"""
    if drop > target + band:
        return -1
    if drop < target - band:
        return 1
    return 0


def correction_step(drop, target, band, min_step, max_step, gain_mv_per_count):
    """按误差比例给出修正步距（沿下探方向带符号）。

    固定小步距在持续顶起/大误差时收敛太慢：误差 400 mV、梯度 2.5 mV/count
    需要 160 步。改成误差/梯度的比例步距，接近目标时退化为 min_step 精修。
    """
    direction = correction(drop, target, band)
    if direction == 0:
        return 0
    error = abs(drop - target) - band
    steps = int(error / gain_mv_per_count) + 1
    steps = max(min_step, min(steps, max_step))
    return direction * steps


class Device:
    def __init__(self, api, controller, axis):
        self.api, self.controller = api, controller
        self.io = controller.GetIO(axis.A)
        self.analog = self.io.AInPort

    def read(self, key):
        r = bridge.read_value(self.api, self.controller, key)
        if not r["ok"] or r["value"] is None:
            raise RuntimeError(f"{key} 读取失败：{r['raw']}")
        return r["value"]

    def sample(self):
        vals = bridge.bulk_read(self.api, self.controller, STATUS_KEYS)
        if vals is None:
            raise RuntimeError("状态批读失败")
        return Sample(*vals)

    def cmd(self, command):
        ok, resp = bridge.action(self.api, self.controller, command)
        if not ok or "ERR" in resp.upper():
            raise RuntimeError(f"{command} 未获确认：{resp}")

    def servo_on(self):
        self.cmd("AMotorOn=1")
        time.sleep(0.4)
        if self.read("AMotorOn") != 1:
            raise RuntimeError("使能后回读 AMotorOn != 1")

    def servo_off(self):
        self.cmd("AMotorOn=0")
        time.sleep(0.3)
        if self.read("AMotorOn") != 0:
            raise RuntimeError("下使能后回读 AMotorOn != 0")


@contextmanager
def connect(ip):
    """复用桥接程序的配套服务和会话清理路径。"""
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex(("127.0.0.1", 8080)) == 0:
            raise RuntimeError("AGD200 面板正在运行，请先退出以释放会话")
    with bridge.session(ip) as (api, ct, ar, controller, connected):
        if not connected:
            raise ConnectionError(bridge.connection_hint())
        yield Device(api, controller, ar)


class Session:
    def __init__(self, device, args, writer, clock=time.monotonic, sleep=time.sleep):
        self.dev, self.args, self.writer = device, args, writer
        self.clock, self.sleep = clock, sleep
        self.poll_s = args.poll_ms / 1000.0   # 采样循环间隔；与硬件无关，仅调度粒度
        self.t0 = self.clock()
        self.zero = None
        self.zero_tracker = ZeroTracker(tau=args.zero_track_tau, max_rate=args.zero_track_rate)
        self.lower = device.read("ARevPLim")
        self.upper = device.read("AFwdPLim")
        self.max_speed = device.read("AMaxVel")
        self.lo = self.lower + args.margin
        self.hi = self.upper - args.margin
        self.last_pos = None
        self.moving = False
        self.contact_pos = None
        self.scan_good_since = None
        self.scan_qualified = False
        self.stop_flag = threading.Event()
        self.filt_buf = deque(maxlen=args.filt_points)
        self.home_pos = None       # 本轮中位，异常退出时回此位置
        self.home_speed = None     # 回中位用行程速度

    def sample(self, phase):
        s = self.dev.sample()
        if s.fault != 0 or s.enabled != 1:
            now = round(self.clock() - self.t0, 6)
            drop = "" if self.zero is None else self.zero - s.voltage
            self.writer.writerow((now, phase, s.pos, s.motion, s.enabled, s.fault,
                                  s.voltage, "" if self.zero is None else self.zero, drop, "",
                                  s.voltage, drop))
            with LIVE["lock"]:
                LIVE["data"] = {"ok": False, "t": now, "phase": phase, "pos": s.pos,
                                "motion": s.motion, "enabled": s.enabled, "fault": s.fault,
                                "voltage": s.voltage, "error": "伺服已关闭或控制器出现故障"}
            description = "速度过高保护" if s.fault == 1019 else "控制器故障或伺服关闭"
            raise RuntimeError(f"{phase}：{description}，使能={s.enabled}，故障={s.fault}，位置={s.pos}")
        if not self.lower <= s.pos <= self.upper:
            raise RuntimeError(f"{phase}：位置 {s.pos} 超出控制器软限位")
        if self.last_pos is not None and abs(s.pos - self.last_pos) > self.args.max_jump:
            raise RuntimeError(f"{phase}：位置异常跳变")
        self.last_pos = s.pos
        if abs(s.voltage) >= self.args.input_limit_mv:
            raise RuntimeError(f"{phase}：模拟输入达到保护值")
        # 全程跟踪慢漂（含接触/扫描段），但接触后速率上限收紧：
        # 悬空零漂可达 ~1 mV/s，接触后若仍按此速率跟，会把接触压降当成
        # 漂移吃掉，形成"压力掉→下压→压力又掉"的正反馈。
        if self.zero is not None:
            if phase in ("ready", "seek"):
                rate = self.args.zero_track_rate
            else:
                rate = self.args.zero_track_rate_contact
            self.zero = self.zero_tracker.update(self.clock(), s.voltage,
                                                 clear_confirmed=True, max_rate=rate)
        self.filt_buf.append(s.voltage)
        filt = median(self.filt_buf)
        drop_raw = None if self.zero is None else self.zero - s.voltage
        drop = None if self.zero is None else self.zero - filt  # 控制/接触判据用滤波值
        # 压降超限保护针对下压方向；抬起/回退时压降只会减小，不能被它挡住。
        # 否则异常退出时压降已超限，回中位第一步就会被同一保护拦下，探针压在工件上抬不回来。
        if drop_raw is not None and drop_raw >= self.args.max_drop_mv \
                and phase not in ("error_return", "return"):
            raise RuntimeError(f"{phase}：压降 {drop_raw:.1f} mV 达到停止值")
        measured = ""
        if phase in ("scan", "scan_move") and s.motion == 0 and drop is not None \
                and correction(drop, self.args.target_mv, self.args.band_mv) == 0:
            measured = s.pos
        now = round(self.clock() - self.t0, 6)
        if phase in ("scan", "scan_move"):
            if measured != "":
                if self.scan_good_since is None:
                    self.scan_good_since = self.clock()
                if self.clock() - self.scan_good_since >= 0.2:
                    self.scan_qualified = True
            else:
                self.scan_good_since = None
        self.writer.writerow((now, phase, s.pos, s.motion,
                              s.enabled, s.fault, s.voltage,
                              "" if self.zero is None else self.zero,
                              "" if drop_raw is None else round(drop_raw, 3), measured,
                              round(filt, 3),
                              "" if drop is None else round(drop, 3)))
        with LIVE["lock"]:
            LIVE["data"] = {"ok": True, "t": now, "phase": phase, "pos": s.pos,
                            "motion": s.motion, "enabled": s.enabled, "fault": s.fault,
                            "voltage": s.voltage,
                            "zero": self.zero if self.zero is not None else "—",
                            "drop": None if drop is None else round(drop, 3),
                            "target": self.args.target_mv}
        return s, drop

    def stop_motion(self):
        self.dev.cmd("AStop")
        deadline = self.clock() + self.args.stop_timeout
        while self.clock() < deadline:
            if self.dev.read("AMotionStat") == 0:
                self.moving = False
                return
            self.sleep(self.poll_s)
        raise RuntimeError("AStop 后未确认停稳")

    def return_to_home(self):
        """异常退出时把探针抬回本轮中位，全程保持使能、绝不卸力。
        只在抬起方向执行：若中位落在继续下压方向则跳过，避免把探针压向工件。
        任何失败都只报告，不改变原始异常。"""
        if self.home_pos is None:
            return "未设定中位，停在原地"
        try:
            s = self.dev.sample()
            if s.enabled != 1 or s.fault != 0 or s.motion != 0:
                return f"使能/故障/运动状态不安全(enabled={s.enabled},fault={s.fault},motion={s.motion})，停在原地"
            if abs(s.pos - self.home_pos) <= self.args.tolerance:
                return "已在中位"
            if (self.home_pos - s.pos) * self.args.down_direction > 0:
                return "中位处于继续下压方向，跳过以免压向工件"
            self.move(self.home_pos, self.home_speed, "error_return")
            return f"已抬回中位 {self.home_pos} counts"
        except Exception as exc:
            return f"回中位失败：{exc}"

    def move(self, target, speed, phase, detector=None, abortable=False):
        if not self.lo <= target <= self.hi:
            raise RuntimeError(f"{phase}：目标 {target} 超出安全行程")
        before, _ = self.sample(phase)
        if before.motion != 0:
            raise RuntimeError(f"{phase}：轴仍在运动")
        if before.pos == target:
            return before, False
        if not 0 < speed <= self.max_speed:
            raise RuntimeError(f"{phase}：速度超过控制器限制")
        if phase == "scan_move":
            if self.contact_pos is None or abs(target - self.contact_pos) > self.args.hold_travel:
                raise RuntimeError("扫描修正目标超出本轮接触保持行程")
        self.moving = True
        try:
            # 扫描微调：AMotionMode/ASpeed 在进入扫描前设一次，不再每步重发。
            # 原每步 3 条命令 + 1 次回读 = 4 次往返，是纠偏间隔的主要耗时。
            if phase != "scan_move":
                self.dev.cmd("AMotionMode=1")
                self.dev.cmd(f"ASpeed={speed}")
            self.dev.cmd(f"AAbsTrgt={target}")
            if phase != "scan_move" and self.dev.read("AAbsTrgt") != target:
                raise RuntimeError(f"{phase}：目标位置回读不一致")
            self.dev.cmd("ABegin")
            travel = abs(target - before.pos)
            timeout = max(self.args.move_timeout, travel / speed * 1.5 + 3.0)
            deadline = self.clock() + timeout
            while self.clock() < deadline:
                if abortable and enter_pressed():
                    self.stop_flag.set()
                if abortable and self.stop_flag.is_set():
                    self.stop_motion()
                    return self.dev.sample(), False
                s, drop = self.sample(phase)
                if detector is not None and detector.observe(self.clock(), drop):
                    self.stop_motion()
                    stopped, _ = self.sample("contact_stop")
                    return stopped, True
                if s.motion == 0 and abs(s.pos - target) <= self.args.tolerance:
                    self.moving = False
                    return s, False
                self.sleep(self.poll_s)
            raise RuntimeError(f"{phase}：未确认到位")
        except BaseException:
            if self.moving:
                try:
                    self.stop_motion()
                except Exception as stop_error:
                    print(f"停止未确认：{stop_error}", flush=True)
            raise


def enter_pressed():
    """主线程读取终端按键，避免限时扫描留下后台 input 线程。"""
    import msvcrt
    while msvcrt.kbhit():
        if msvcrt.getwch() in ("\r", "\n"):
            return True
    return False


def drain_input():
    """清空键盘缓冲区；在接触后调用，避免下探期间的按键残留到扫描阶段。"""
    import msvcrt
    while msvcrt.kbhit():
        msvcrt.getwch()



def wait_ready(session):
    """等待操作者调整手摇台时继续记录，故障立即退出。"""
    print("确认探针悬空、工件调好后按回车开始下探；等待期间持续监测伺服。", flush=True)
    while True:
        state, _ = session.sample("ready")
        if state.motion != 0:
            raise RuntimeError("等待调整工件时，轴仍在运动")
        if enter_pressed():
            return
        session.sleep(0.05)


def run(session, args):
    dev = session.dev
    # 2) 使能 + 中位（未指定时取最底端往上 home-offset）
    initial = dev.sample()
    if initial.fault != 0 or initial.motion != 0:
        raise RuntimeError("启动前需要轴静止且故障码为零")
    if not session.lower <= initial.pos <= session.upper or session.lo >= session.hi:
        raise RuntimeError("启动位置或限位余量无效")
    if args.speed > session.max_speed or args.seek_speed > session.max_speed:
        raise RuntimeError("速度超过控制器限制")
    center = args.start_pos if args.start_pos is not None else (session.hi - args.home_offset if args.down_direction == 1 else session.lo + args.home_offset)
    if not session.lo <= center <= session.hi:
        raise RuntimeError(f"计算出的中位 {center} 不在安全行程 [{session.lo}, {session.hi}]")
    dev.servo_on()
    travel_speed = min(args.travel_speed, max(1, int(session.max_speed * 0.8)))
    session.home_pos, session.home_speed = center, travel_speed
    print(f"伺服已使能，额定速度 {session.max_speed}，行程速度 {travel_speed}，移动到中位 {center} counts ...", flush=True)
    session.move(center, travel_speed, "center")
    print("已在中位停住。", flush=True)
    if args.center_test_seconds > 0:
        print(f"仅验证中位保持 {args.center_test_seconds:g} 秒。", flush=True)
        deadline = session.clock() + args.center_test_seconds
        while session.clock() < deadline:
            state, _ = session.sample("center_hold")
            if state.motion != 0:
                raise RuntimeError("中位保持时轴意外进入运动状态")
            session.sleep(0.02)
        print("中位保持验证完成，伺服保持使能。", flush=True)
        return
    wait_ready(session)

    # 3) 测零点
    baseline = []
    deadline = time.monotonic() + args.zero_seconds
    while time.monotonic() < deadline:
        s, _ = session.sample("zero")
        if s.motion != 0:
            raise RuntimeError("取零时轴在运动")
        baseline.append((time.monotonic(), s.voltage))
        time.sleep(session.poll_s)
    zero, sigma, slope = zero_statistics(baseline)
    print(f"悬空检查：波动 {sigma:.2f} mV，零漂斜率 {slope:+.3f} mV/s。", flush=True)
    if sigma >= args.zero_sigma_mv:
        raise RuntimeError(f"悬空读数未稳定（σ={sigma:.1f} mV）")
    session.zero = zero
    session.zero_tracker.zero = zero
    session.zero_tracker.previous = time.monotonic()
    if abs(slope) > args.zero_drift_mv_s:
        print(f"注意：悬空零漂 {slope:+.3f} mV/s 偏高，下探期间由零点跟踪持续补偿，接触后冻结。",
              flush=True)
    print(f"本轮悬空零点 {session.zero:.2f} mV；下探时跟踪慢漂，接触时冻结。", flush=True)

    # 4) 下探，接触即进扫描
    print("开始下探 ...", flush=True)
    detector = ContactDetector(args.contact_mv)
    origin = session.sample("seek")[0].pos
    contacted = False
    deadline = time.monotonic() + max(args.seek_timeout, args.seek_travel / args.seek_speed * 1.5 + 10.0)
    while time.monotonic() < deadline:
        s, drop = session.sample("seek")
        if detector.observe(time.monotonic(), drop):
            session.stop_motion()
            contacted = True
            break
        if drop is not None and drop >= args.contact_mv:
            time.sleep(session.poll_s)
            continue
        target = s.pos + args.down_direction * args.step
        if abs(target - origin) > args.seek_travel:
            raise RuntimeError("已到下探最大行程，未确认接触")
        _, hit = session.move(target, args.seek_speed, "seek", detector=detector)
        if hit:
            contacted = True
            break
    if not contacted:
        raise RuntimeError("下探超时，未确认接触")
    contact, _ = session.sample("contact_stop")
    session.contact_pos = contact.pos
    print("检测到接触，进入扫描模式。先保持接触 5~10 秒待力稳定，再按回车退出扫描。", flush=True)

    # 5) 扫描：保持微弱接触 + 全程采集
    # 位置模式与微调速度只设一次，后续 scan_move 不再重复下发。
    dev.cmd("AMotionMode=1")
    dev.cmd(f"ASpeed={args.hold_speed}")
    # 接触前按过的回车可能残留在缓冲区（下探阶段不读键），进入扫描前清空。
    drain_input()
    deadline = time.monotonic() + args.scan_seconds if args.scan_seconds > 0 else None
    lost_since = None
    while not session.stop_flag.is_set():
        if enter_pressed():
            session.stop_flag.set()
            break
        s, drop = session.sample("scan")
        if drop < args.contact_mv / 2:
            lost_since = time.monotonic() if lost_since is None else lost_since
            if time.monotonic() - lost_since >= args.lost_contact_seconds:
                raise RuntimeError("持续失去接触，停止本轮")
        else:
            lost_since = None
        step = correction_step(drop, args.target_mv, args.band_mv,
                               args.hold_step, args.max_hold_step, args.step_gain)
        if step:
            target = s.pos + step * args.down_direction
            session.move(target, args.hold_speed, "scan_move", abortable=True)
        if deadline is not None and time.monotonic() >= deadline:
            break
        time.sleep(session.poll_s)
    print("退出扫描模式。", flush=True)

    # 6) 回中位，停住等回车
    print(f"回到中位 {center} counts ...", flush=True)
    current, _ = session.sample("return")
    if (center - current.pos) * args.down_direction > args.tolerance:
        raise RuntimeError("中位处于继续下压方向，无法作为本轮分离位置")
    session.move(center, travel_speed, "return")
    print("已回中位，保持不动。", flush=True)
    if not session.scan_qualified:
        raise RuntimeError("本轮未连续 0.2 秒停稳在目标带内；已回中位，接触保持未通过")
    if not args.park_end:
        print("本轮结束，伺服保持使能。", flush=True)
        return
    confirmation = input("确认工件已移开、下降路径无障碍，输入 PARK 执行停车并下使能：")
    if confirmation.strip() != "PARK":
        print("保持中位使能，结束本轮。", flush=True)
        return
    bottom = session.hi if args.down_direction == 1 else session.lo
    session.move(bottom, travel_speed, "to_bottom")
    s, _ = session.sample("bottom")
    if s.motion != 0 or abs(s.pos - bottom) > args.tolerance:
        raise RuntimeError("未确认到达停车位置")
    dev.servo_off()
    print("已确认停车到位，伺服已下使能。", flush=True)


def build_parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--ip", default=bridge.DEFAULT_IP)
    p.add_argument("--out", type=Path, help="扫描数据 CSV；默认写到 AGD200采集数据/")
    p.add_argument("--start-pos", type=int, default=-50000, help="中位绝对坐标 counts；默认 -50000")
    p.add_argument("--zero-comp-test-seconds", type=float, default=0.0,
                   help="已确认悬空后，只读记录慢速零点跟踪效果")
    p.add_argument("--center-test-seconds", type=float, default=0.0,
                   help="大于零时只验证中位保持，记录指定秒数后结束")
    p.add_argument("--travel-speed", type=int, default=1000, help="行程移动速度；受 AMaxVel 80%% 限制")
    p.add_argument("--home-offset", type=int, default=3000, help="默认中位=最底端往上多少 counts")
    p.add_argument("--down-direction", type=int, choices=(-1, 1), default=1,
                   help="下探方向；实测位置增大=下压，默认 1")
    p.add_argument("--speed", type=int, default=60, help="接触后修正/保持速度 counts/s")
    p.add_argument("--seek-speed", type=int, default=600,
                   help="悬空下探速度 counts/s；仅用于接触前的快速接近，接触即停")
    p.add_argument("--poll-ms", type=float, default=5.0,
                   help="采样调度间隔 ms（读数本身约 2 ms，不含在内）；仅影响采样密度，不改变控制律")
    p.add_argument("--hold-speed", type=int, default=200,
                   help="接触后微调速度 counts/s；hold_step=2 下 200 c/s 约 10 ms 到位，60 c/s 需 33 ms")
    p.add_argument("--step", type=int, default=30, help="下探步距 counts"
                   "（接触后修正改用 --hold-step）")
    p.add_argument("--hold-step", type=int, default=2,
                   help="接触保持最小修正步距 counts；误差大时由比例步距接管")
    p.add_argument("--max-hold-step", type=int, default=40,
                   help="比例修正最大步距 counts；限制大误差时的过冲")
    p.add_argument("--step-gain", type=float, default=2.5,
                   help="比例步距增益 mV/count；从静止轮实测梯度中位 2.5 取值")
    p.add_argument("--park-end", action="store_true", help="结束后现场确认工件移开，再停车下使能")
    p.add_argument("--hold-travel", type=int, default=6000,
                   help="相对首次接触位置的最大修正距离 counts；按 0.05 μm/count 估算，0.2 mm 凸起需约 4000，留余量")
    p.add_argument("--lost-contact-seconds", type=float, default=0.15, help="持续失去接触的停止时长 s")
    p.add_argument("--seek-travel", type=int, default=20000, help="中位起最大下探行程 counts")
    p.add_argument("--contact-mv", type=float, default=10.0)
    p.add_argument("--zero-seconds", type=float, default=10.0, help="下探前悬空判稳时长 s")
    p.add_argument("--zero-drift-mv-s", type=float, default=0.1, help="零漂提示门限 mV/s；超过只提示，不中止（由跟踪器补偿）")
    p.add_argument("--zero-track-tau", type=float, default=5.0, help="零点跟踪时间常数 s；越大越稳、跟随越慢")
    p.add_argument("--zero-track-rate", type=float, default=1.0, help="悬空段零点跟踪最大速率 mV/s；须大于实际零漂")
    p.add_argument("--zero-track-rate-contact", type=float, default=0.05,
                   help="接触/扫描段零点跟踪速率 mV/s；远小于悬空段，避免把接触压降当漂移吃掉")
    p.add_argument("--zero-sigma-mv", type=float, default=5.0, help="悬空判稳阈值(去尖峰后σ)；与接触阈值分开")
    p.add_argument("--target-mv", type=float, default=50.0,
                   help="目标压降 mV；差分口径 0.316 mN/με、5 mV/με 下约 3.2 mN（79 mV≈5 mN）")
    p.add_argument("--band-mv", type=float, default=6.0, help="保持目标带半宽 mV；需 ≥ 半步压降")
    p.add_argument("--filt-points", type=int, choices=(1, 3, 5), default=3,
                   help="控制判据中值滤波点数；1=不滤波。接触态尖峰多，建议 3")
    p.add_argument("--max-drop-mv", type=float, default=500.0,
                   help="下压方向压降停止线 mV；临时放宽以排查探针信号异常（原 200）")
    p.add_argument("--scan-seconds", type=float, default=0.0, help=">0 限时扫描；0=等回车退出")
    p.add_argument("--margin", type=int, default=200)
    p.add_argument("--tolerance", type=int, default=1)
    p.add_argument("--max-jump", type=int, default=4000)
    p.add_argument("--input-limit-mv", type=float, default=9500.0)
    p.add_argument("--seek-timeout", type=float, default=30.0)
    p.add_argument("--move-timeout", type=float, default=15.0)
    p.add_argument("--stop-timeout", type=float, default=1.0)
    p.add_argument("--view-port", type=int, default=8081, help="实时监视页端口；0=不启动")
    return p


def validate(p, args):
    if args.selftest:
        return
    if args.out is None:
        p.error("缺少 --out")
    positive = ("speed", "seek_speed", "travel_speed", "home_offset", "step", "hold_step", "max_hold_step", "step_gain", "filt_points", "seek_travel", "contact_mv", "zero_sigma_mv", "zero_seconds", "zero_drift_mv_s", "zero_track_tau", "zero_track_rate", "zero_track_rate_contact", "target_mv", "band_mv", "poll_ms", "hold_speed",
                "max_drop_mv", "hold_travel", "lost_contact_seconds", "margin", "max_jump", "input_limit_mv",
                "seek_timeout", "move_timeout", "stop_timeout")
    bad = [n for n in positive if not math.isfinite(getattr(args, n)) or getattr(args, n) <= 0]
    if bad:
        p.error("必须为正值：" + "、".join(bad))
    if not math.isfinite(args.zero_comp_test_seconds) or args.zero_comp_test_seconds < 0:
        p.error("--zero-comp-test-seconds 必须为有限非负值")
    if not math.isfinite(args.center_test_seconds) or args.center_test_seconds < 0:
        p.error("--center-test-seconds 必须为有限非负值")
    if not math.isfinite(args.scan_seconds) or args.scan_seconds < 0:
        p.error("--scan-seconds 不能为负")
    if args.tolerance < 0:
        p.error("到位容差不能为负")
    if args.step > args.hold_travel:
        p.error("步距超过允许的保持行程")
    if args.step <= args.tolerance:
        p.error("步距必须大于到位容差")
    if not args.contact_mv < args.target_mv - args.band_mv < args.target_mv + args.band_mv < args.max_drop_mv:
        p.error("应满足：接触阈值 < 保持带下缘 < 保持带上缘 < 停止值")


def selftest():
    d = ContactDetector(10)
    assert not d.observe(0.0, -20)
    assert not d.observe(0.01, 11)
    assert not d.observe(0.20, 11)
    assert not d.observe(0.21, 11)
    assert d.observe(0.22, 11)
    assert [correction(x, 20, 3) for x in (30, 20, 10)] == [-1, 0, 1]
    print("SELFTEST OK")
    return 0


def main():
    p = build_parser()
    args = p.parse_args()
    if args.selftest:
        return selftest()
    if args.out is None:
        args.out = Path(bridge.DATA_DIR).parents[2] / "AGD200采集数据" / \
            ("扫描_20261205_%s.csv" % time.strftime("%H%M%S"))
    validate(p, args)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    srv = start_live_server(args.view_port) if args.view_port > 0 else None
    session = None
    try:
        with connect(args.ip) as dev:
            with args.out.open("x", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(HEADER)
                session = Session(dev, args, writer)
                try:
                    if args.zero_comp_test_seconds > 0:
                        compensation_test(dev, args, writer)
                    else:
                        run(session, args)
                except BaseException:
                    # 通讯上下文和日志都仍有效时：先停稳 → 抬回中位 → 才释放会话。
                    if session.moving:
                        try:
                            session.stop_motion()
                        except Exception as stop_error:
                            print(f"停止未确认：{stop_error}", flush=True)
                    if session.home_pos is not None:
                        try:
                            print(f"异常退出：试图回中位。{session.return_to_home()}", flush=True)
                        except Exception as home_error:
                            print(f"回中位调用异常：{home_error}", flush=True)
                    raise
        print(f"数据已保存：{args.out}", flush=True)
        return 0
    except ConnectionError as exc:
        print(f"连接失败：{exc}。需要重启控制器。", flush=True)
        return 1
    except KeyboardInterrupt:
        print("\n中断：伺服保持现状，未卸力。", flush=True)
        return 130
    except (RuntimeError, OSError, ValueError, EOFError) as exc:
        print(f"错误：{exc}", flush=True)
        print("本轮结束；若反馈显示使能为 0，保持力已丢失，请从现场确认探针状态。", flush=True)
        return 1
    finally:
        if srv is not None:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
