# -*- coding: utf-8 -*-
"""
AGD200 官方 API 桥（只读 + 受控写）

依据：Agito-AAmotion 用户编程手册 v1.1.0（p14-18、p22、p29-40、p82-87）
      AGD200 产品手册 Rev2.3（p11、p40）
      PCSuite UM 3.0（p138-139，AACommServer 支持多重访问）
DLL：控制资料/controller/bin/Debug/net10.0-windows/
     AAMotion 9.1.1（.NET 8）+ AAComm 12.1.1

用法：
  python agito_bridge.py selftest                 只加载 DLL，不碰控制器
  python agito_bridge.py status                   读一组只读状态
  python agito_bridge.py read APos                读单个只读关键字
  python agito_bridge.py probe K1 K2              批量试只读关键字
  python agito_bridge.py arm                      预检（默认只输出计划，不动电机）
  python agito_bridge.py arm --yes                真正使能
  python agito_bridge.py disarm --yes             下使能
  python agito_bridge.py jog 5000 --ms 200        预检点动
  python agito_bridge.py jog 5000 --ms 200 --yes  真正点动
  python agito_bridge.py move 12000 --speed 5000  预检绝对定位
  python agito_bridge.py move 12000 --yes         真正定位
  python agito_bridge.py log --seconds 5          静止记录 5 秒（测基线噪声）
  python agito_bridge.py scan --from 0 --to 20000 --speed 5000 --passes 2
                                                  预检恒速扫描
  python agito_bridge.py scan --from 0 --to 20000 --yes --arm
                                                  真正扫描并写 CSV
  python agito_bridge.py homing                   预检回零（自动放宽限位→触发→恢复）
  python agito_bridge.py homing --yes             真正回零
  python agito_bridge.py homingdef                查看回零序列及与标准序列的差异
  python agito_bridge.py homingdef --restore --yes 还原 9 步标准序列
  python agito_bridge.py set ARevPLim=-31558 --yes 批量写限位/速度/电流（白名单）
  python agito_bridge.py fault                    读故障码与错误日志
  python agito_bridge.py fault --clear --yes      清故障
  python agito_bridge.py save --yes               存闪存（要求伺服已关闭）

安全约定：
  1. 所有写命令默认 dry-run：只做预检、打印计划，必须显式加 --yes 才下发。
  2. 预检读全部状态；任何一项不过（故障、未使能、超限位余量、超速、超时）直接拒绝。
  3. 速度上限 20,000 counts/s（= AMaxVel 现值，1 mm/s）；距软限位保留 2,000 counts。
  4. 点动一律 Jog → sleep → Stop，写在 finally 里，异常也保证发停止。
  5. 退出调用 Disconnect(controller)；本进程启动的服务再调用 Shutdown(controller)。不调用 SetPosition。
  6. 控制器型号固定 ControllerType.AGD200 = 5，不用学长代码里的 AGM800 = 10。
  7. homing 会临时把软限位放到 ±2,000,000，成功后自动收紧回原值；
     失败时停止回零并恢复原保护参数，逐项回读确认，暂停后续运动。

2026-11-16 实机验证结论（AGD200-ET-2D02 / FW 3.0.42）：
  a. 所有写操作走 SendCommandString 命令行，**不走 .NET 反射**。
     原因：api 是 CLRMetatype（静态类），api.GetType() 在 pythonnet 下直接抛
     "not enough arguments"，method_of()/Invoke() 那条路完全不可用。
  b. 运动前必须先设 MotionMode，这是最容易踩的坑：
       AMotionMode=0  → Jog，达到 ASpeed 后恒速走，直到 AStop
       AMotionMode=1  → PTP，走到 AAbsTrgt 就停
     实测：MotionMode 残留在 0 时，设了 AAbsTrgt 再 ABegin，电机会越过目标一路走。
  c. 到位判据用 AMotionStat：1=运动中，33=减速/到位窗口，0=已停止。
  d. 已验证可用的关键字：AMotorOn、AMotionMode、ASpeed、AAccel、ADecel、
     AAbsTrgt、ABegin、AStop、AConFlt、APos、APosErr、AMotionStat、AMotionReason、
     AHomingOn、AHomingStat、AHomingStep。
  e. 不存在（ERR 13 无此 CAN 映射）：AJog、AMoveVel、AFpos、ACurr、AStatus、AVersion、
     AHomingSt、AHomingErr、AHomingDone、AHomingState、AHomingCnt、AClearFlt。
     读 AErrLog 必须带下标：AErrLog[1] 可读，裸 AErrLog → ERR 24，AErrLog[0] → ERR 20。
  f. 回零状态码（HomingStat）：0 未执行 / 正值(非100) 正在执行第 N 步 / 100 成功 /
     -1 参数错 / -2 超时 / -3 电机意外下使能 / -4 运动原因不符 / -5 步骤类型错 /
     -6 运动中 / -7 步骤数超范围 / -8 意外超限 / -9 SetPosition 被拒。
     注意 HomingStep 是“第几步”(1..N)，不是步骤类型；类型看 AHomingDef[(N-1)*10+1]。
  g. 回零必须先放宽软限位：第 3 步是“高位置误差检测撞硬停止”，往负方向走；
     限位是紧的时候（-31,558）上电位置常贴在限位上，一动就被挡 → 超时 ERR -2。
     homing 子命令把“先放宽 ±2,000,000、成功后收紧”固化了；速度闸 AMaxVel 也一并
     临时放开到 2,000,000，否则撞端振动会触发 1019 速度过高 → 回零 -3。
  h. 第 3 步（类型 10 撞硬停止）是粗定位，不能省。把它换成类型 13 后，第 4 步
     “JOG 到锁定”的起点落在索引另一侧，永远扫不到索引，会一路顶到正端机械限位，
     最后 1044 把电机踢掉。2026-11-16 实际踩过，特征：10 s 内位置从 2.9 万跑到 6.3 万。
  i. AHomingDef 每步的“未列参数”不能想当然清零：第 8 步（类型 6 设置位置）的
     [3] 实际是最大步进时间，被清成 0 会让该步立即 ERR -2（位置已设成 0，但回零判失败）。
  j. ASave 要求伺服关闭：使能状态下返回 ERR 22，不是关键字不存在。
  k. 2026-12-05 连接排查更正：SDK AAComm 12.1.1 配套项目目录的
     AACommServer 12.1.1。独立脚本曾优先启动 E:/PCSuite 的 14.0 服务。
     配套服务实测 Disconnect 后可再次 Connect，不应认定每次断开都必须断电。
     退出时调用 Disconnect(controller)，本进程启动的服务再用 Shutdown(controller)
     释放。无参 Shutdown() 会抛异常，清理失败应向调用者报告。
  l. 关闭使能后动子会自行滑到约 +4,650 counts（约 0.23 mm）的力学平衡点，两次实测
     4,613 / 4,650，可重复。说明该轴无抱闸且存在恒定的重力/线缆偏载，做实验时应
     保持使能，或每次动作前重新回零。
  m. 批量读取用 SendBulkCommandString：命令用 ';' 分隔，响应用 '>' 分隔，最多 50 条。
     实测 5 通道（Pos/Vel/Curr/PosErr/MotionStat）1.917 ms/次 ≈ 520 Hz，数值与逐条
     SendCommandString 完全一致。换行 / 逗号 / 竖线做分隔符均报错（ERR 13 / ERR 8）。
  n. 编程手册 p23 明确 SetPosition 的 5 个禁止条件，其中一条是“值超出软件位置限制”，
     这解释了回零第 3 步的 ERR -9：撞停后要设为 0，而当时软限位为 123,469/203,388。
"""

import argparse
import contextlib
import csv
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

_HERE = os.path.dirname(os.path.abspath(__file__))
DLL_DIR = os.path.join(
    os.path.dirname(_HERE), "controller", "bin", "Debug", "net10.0-windows"
)
DEFAULT_IP = "172.1.1.101"

SAFE_LIMITS = {
    "max_vel": 20000,       # counts/s，与控制器 AMaxVel 现值一致（1 mm/s）
    "margin": 2000,         # 距软限位保留的 counts（0.1 mm）
    "max_jog_ms": 2000,     # 单次点动最长 2 s
    "default_jog_ms": 200,
    "move_timeout_s": 6.0,  # 绝对定位等待上限
    "settle_counts": 200,   # 认为到位的 |位置误差|
}

# 2026-11-16 在 AGD200（FW 3.0.42）上逐条实测过的关键字。
# 不可用：AFpos / ACurr / AStatus / ASt / AVersion → ERR 13（无此 CAN 映射）；
#        AVel 必须带索引（AVel[1] 可读），裸 AVel → ERR 24；
#        '?' 前缀语法在 SendCommandString 里 → ERR 2，必须用 A 轴前缀。
STATUS_KEYS = [
    "APos", "APosRef", "APosErr", "AVel[1]", "AMotorCurr", "AVelRef",
    "ACurrRef", "AMotionStat", "AMotorOn", "AConFlt", "AMotorReason",
    "ARevPLim", "AFwdPLim",
]

GUARD_KEYS = [
    "APos", "APosRef", "APosErr", "AVel[1]", "AMotorCurr", "AMotionStat",
    "AMotorOn", "AConFlt", "AMotorReason", "ARevPLim", "AFwdPLim", "AMaxVel",
]

# 即便不带 '=' 也一律拒绝的写/动作类关键字（save 走独立通道）
WRITE_BLACKLIST = {
    "ASAVE", "ACLEARFLT", "ARESET", "APROGRUN", "APROGHALT",
    "AHOMING", "AKILL", "AKILLALL", "ASTOP", "AABORT",
    "AMOTOROFF", "AGO", "ABEGIN", "AENABLEDRIVE",
}
SAFE_CMD_RE = re.compile(r"^\??[A-Za-z][A-Za-z0-9_\[\]\*\.]*$")

# 回零相关（编程手册 p178 / p286-290）
# HomingStat：0=未执行，正值(非100)=正在执行第 N 步，100=成功，负值=失败
HOMING_STAT_TEXT = {
    0: "未执行",
    100: "成功完成",
    -1: "参数错误",
    -2: "超时",
    -3: "电机意外下使能",
    -4: "运动结束原因不符",
    -5: "步骤类型错误",
    -6: "运动中启动",
    -7: "步骤数超出范围",
    -8: "意外超出限制",
    -9: "SetPosition 被拒绝（值超出软限位等）",
}

# HomingDef[] 步骤类型（编程手册 p290）
HOMING_STEP_TEXT = {
    0: "结束回零", 1: "JOG 进入限位", 2: "检查是否超限", 3: "相对 PTP",
    4: "JOG 到索引", 5: "移动到索引位置", 6: "设置位置", 7: "等待 N 个样本",
    8: "使能/禁用电机", 9: "移动到硬停止（堵转）", 10: "移动到硬停止（高位置误差）",
    11: "JOG 到 Home 输入", 12: "绝对 PTP", 13: "设置位置软限位",
    14: "配置位置锁定", 15: "JOG 到锁定（硬件索引）", 16: "移动到锁定位置",
}

# 回零前把软限位放到这个范围：第 3 步要往负方向撞硬停止，
# 若限位是紧的（如 -31,558），一动就被挡住 → 30 s 后 ERR -2。
HOMING_WIDE_LIMIT = 2000000

# 回零期间临时放开 MaxVel：撞机械端那一瞬间，机械冲击会让编码器读数抖几十个
# counts（0.05 μm/count → 1 μm 就是 20 counts），在 1 ms 内发生即被判成上万
# counts/s，正好顶到 200,000 的闸门 → 1019 速度过高 → 回零 -3 失败。实测踩过。
HOMING_WIDE_VEL = 2000000

# 已知可用的 9 步回零序列（来自 2026-11-16 实测跑通并存入闪存的那版参数备份）。
# 步骤类型 10 = 移动到硬停止（高位置误差检测），是“粗定位”，不能省：
# 省掉它，第 4 步 JOG 找索引时起点在索引的另一侧，会一路顶到反向机械端。
HOMING_SEQUENCE = [
    # (起始下标, 类型, {参数偏移: 值})
    (1,  8,  {2: 1, 3: 16384}),                                  # 使能电机
    (11, 14, {2: 1, 3: 32, 4: 1638}),                            # 配置位置锁定
    (21, 10, {2: -10000, 3: 50000, 4: 500000, 5: 200, 6: 0, 7: 491520}),  # 撞硬停止（负向）
    (31, 15, {2: 5000, 3: 50000, 4: 500000, 5: 491520}),          # JOG 到锁定（索引，正向）
    (41, 16, {2: 5000, 3: 50000, 4: 500000, 5: 491520}),          # 移动到锁定位置
    (51, 14, {2: 0, 3: 0, 4: 1638}),                              # 关闭位置锁定
    (61, 7,  {2: 4915}),                                          # 等待约 307 ms
    (71, 6,  {2: 0, 3: 16384}),                                   # 设置位置 = 0（[3] 为最大步进时间，不能省）
    (81, 0,  {}),                                                 # 结束回零
]


def homing_flat():
    """把 HOMING_SEQUENCE 摊平成 {下标: 值}。

    步骤参数编号 2..9 对应的数组下标是 base+1..base+8
    （HomingDef[1] 是类型，HomingDef[2-10] 是该步的 9 个参数）。
    """
    flat = {}
    for base, typ, params in HOMING_SEQUENCE:
        flat[base] = typ
        for pno, v in params.items():
            flat[base + pno - 1] = v
    return flat


# save 前打印的“即将写入闪存”的参数快照
SAVE_SNAPSHOT_KEYS = [
    "AEncType", "AEncRes", "AEncDir", "AMotorType",
    "AContCL", "APeakCL", "AMaxVel", "ARevPLim", "AFwdPLim", "AMotionMode",
]

# 采集通道。用 SendBulkCommandString 一次读回：命令用 ';' 分隔，响应用 '>' 分隔。
# 2026-11-16 实测：5 通道 1.917 ms/次（约 520 Hz），数值与逐条 SendCommandString 完全一致。
SAMPLE_KEYS = ["APos", "AVel[1]", "AMotorCurr", "APosErr", "AMotionStat"]
SAMPLE_HEADER = ["t_s", "pass", "dir", "pos", "vel", "curr_mA", "pos_err", "motion_stat"]
DATA_DIR = os.path.join(_HERE, "data")


def load_api():
    sys.path.append(DLL_DIR)
    if not os.path.isfile(os.path.join(DLL_DIR, "AAMotion.dll")):
        raise RuntimeError("找不到 AAMotion.dll: " + DLL_DIR)
    # pythonnet 依赖的 cffi/pycparser 在首次导入时会往“当前工作目录”写一个
    # 约 200 KB 的 yacctab.py（C 语法表）。临时切到系统临时目录，避免污染项目文件夹。
    cwd = os.getcwd()
    try:
        os.chdir(tempfile.gettempdir())
        from pythonnet import load
        load("coreclr")
        import clr
    finally:
        os.chdir(cwd)
    for name in ("AAComm", "AACommServerAPI", "AAMotion"):
        clr.AddReference(os.path.join(DLL_DIR, name + ".dll"))
    from AAMotion import AAMotionAPI, ControllerType, AxisRef
    return AAMotionAPI, ControllerType, AxisRef


def check_readonly(cmd):
    if not SAFE_CMD_RE.match(cmd):
        raise ValueError("拒绝：命令含赋值符号或非法字符 -> " + cmd)
    bare = cmd.lstrip("?").upper()
    if bare in WRITE_BLACKLIST:
        raise ValueError("拒绝：写/动作类命令 -> " + cmd)


def send(api, controller, cmd):
    """SendCommandString 带 out string response；pythonnet 返回 (bool, str) 元组。"""
    check_readonly(cmd)
    result = api.SendCommandString(controller, cmd)
    if isinstance(result, tuple) and len(result) >= 2:
        return bool(result[0]), str(result[1])
    return bool(result), ""


def raw_send(api, controller, cmd):
    """不做只读校验，仅供 save 这类受控动作使用。"""
    result = api.SendCommandString(controller, cmd)
    if isinstance(result, tuple) and len(result) >= 2:
        return bool(result[0]), str(result[1])
    return bool(result), ""


# 独立脚本优先使用与 AAComm.dll 同目录的服务，避免混用 PCSuite 的其他版本。
# 用户显式指定的 AACommServer_PATH 优先；会话负责清理自己启动的服务。
SERVER_CANDIDATES = [
    os.environ.get("AACommServer_PATH", ""),
    os.path.join(DLL_DIR, "AACommServer.exe"),
    os.path.join("E:" + os.sep, "PCSuite", "AACommServer.exe"),
    os.path.join("C:" + os.sep, "Program Files", "Agito", "PCSuite", "AACommServer.exe"),
    os.path.join("C:" + os.sep, "Program Files (x86)", "Agito", "PCSuite", "AACommServer.exe"),
]
_SERVER_STARTED = None


def comm_server_listening(host="127.0.0.1", port=399, timeout=0.3):
    """AACommServer 在 127.0.0.1:399 上监听。先探端口，避免重复起实例。"""
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def connection_hint():
    if comm_server_listening():
        return ("AACommServer 在监听，但控制器未接受连接。先关闭其他控制器客户端；"
                "仍连接失败时，请给控制器断电重启后再连接。")
    return ("AACommServer 未就绪。检查配套服务路径和启动权限，"
            "再检查控制器供电与网络连接。")


def start_comm_server():
    """只在没有实例监听时才启动。重复启动会因端口占用而初始化失败。"""
    global _SERVER_STARTED
    if comm_server_listening():
        return "already-running"
    for path in SERVER_CANDIDATES:
        if path and os.path.isfile(path):
            try:
                # PCSuite 也是用 `AACommServer.exe --headless` 启动的；
                # 不加这个参数会去创建托盘界面，在非交互环境下初始化失败。
                subprocess.Popen(
                    [path, "--headless"], cwd=os.path.dirname(path),
                    creationflags=0x00000008,          # DETACHED_PROCESS
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                _SERVER_STARTED = path
                return path
            except Exception:
                continue
    return None


def kill_comm_server():
    """强制结束 AACommServer。仅在连接异常、确认服务半死时使用。

    用 Stop-Process 而不是 taskkill /F：后者会连带占死控制器的会话槽位，
    实测比重启服务更糟。
    """
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Process AACommServer -ErrorAction SilentlyContinue | Stop-Process -Force"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        return True
    except Exception:
        return False


_ACTIVE = {"api": None, "ct": None, "ar": None, "controller": None, "ip": None, "connected": False}
_LAST_SESSION_CLOSE_RESULT = {"ok": True, "error": None}


def last_session_close_result():
    """Return the result of the most recent session context cleanup."""
    return dict(_LAST_SESSION_CLOSE_RESULT)


@contextmanager
def connection_guard():
    """跨进程文件锁可以在面板的另一个退出线程中正常释放。"""
    import msvcrt
    path = os.path.join(_HERE, ".agd200_connection.lock")
    with open(path, "a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("已有项目程序持有控制器会话，请先正常退出该程序") from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


@contextmanager
def session(ip):
    if _ACTIVE["api"] is not None:
        with _controller_session(ip) as value:
            yield value
        return
    with connection_guard():
        with _controller_session(ip) as value:
            yield value


@contextmanager
def _controller_session(ip):
    """同一进程复用活动会话；使用配套服务，只尝试一次控制器连接。"""
    if _ACTIVE["api"] is not None:
        if _ACTIVE["ip"] != ip:
            raise RuntimeError("当前进程已有另一控制器会话")
        yield (_ACTIVE["api"], _ACTIVE["ct"], _ACTIVE["ar"],
               _ACTIVE["controller"], _ACTIVE["connected"])
        return

    api, ct, ar = load_api()
    service = start_comm_server()
    if service is None:
        raise RuntimeError("未能启动 AACommServer")
    owns_service = service != "already-running"
    controller = None
    connected = False
    try:
        deadline = time.monotonic() + 8.0
        while not comm_server_listening():
            if time.monotonic() >= deadline:
                raise RuntimeError("AACommServer 启动超时")
            time.sleep(0.2)
        controller = api.Initialize(ct.AGD200)
        connected = bool(api.Connect(controller, ip, False, False))
        _ACTIVE.update({"api": api, "ct": ct, "ar": ar, "controller": controller,
                        "ip": ip, "connected": connected})
        yield api, ct, ar, controller, connected
    finally:
        close_error = None
        try:
            if connected:
                if not api.Disconnect(controller):
                    close_error = RuntimeError("Disconnect 返回失败，控制器会话未确认释放")
        except Exception as exc:
            close_error = RuntimeError("Disconnect 异常：%s: %s" % (type(exc).__name__, exc))

        if controller is not None and owns_service and os.environ.get("AGITO_KEEP_SERVER") != "1":
            # SDK 的真实签名是 Shutdown(MotionController)，需在进程结束前调用。
            try:
                api.Shutdown(controller)
            except Exception as exc:
                if close_error is None:
                    close_error = RuntimeError("AACommServer Shutdown 异常：%s: %s" %
                                               (type(exc).__name__, exc))

        if close_error is not None:
            _LAST_SESSION_CLOSE_RESULT.update({"ok": False, "error": str(close_error)})
            # 保留 _ACTIVE 状态，阻止本进程把仍占用/状态未知的会话当作已断开。
            raise close_error

        _ACTIVE.update({"api": None, "ct": None, "ar": None, "controller": None,
                        "ip": None, "connected": False})
        _LAST_SESSION_CLOSE_RESULT.update({"ok": True, "error": None})



def read_value(api, controller, key):
    try:
        ok, resp = send(api, controller, key)
        txt = resp.strip()
        try:
            val = int(txt)
        except ValueError:
            val = None
        return {"key": key, "ok": ok, "raw": txt, "value": val}
    except Exception as exc:
        return {"key": key, "ok": False, "raw": "", "value": None, "error": str(exc)}


def guard(api, controller):
    return {k: read_value(api, controller, k) for k in GUARD_KEYS}


def plain(g):
    return {k: v["raw"] for k, v in g.items()}


def val(g, key):
    return g.get(key, {}).get("value")


def check(rule, ok, detail):
    return {"rule": rule, "ok": bool(ok), "detail": detail}


# 历史包袱：曾用反射按参数个数取重载，但 api 是 CLRMetatype，
# api.GetType() 在 pythonnet 下抛 "not enough arguments"，整条路不可用。
# 现全部改走 SendCommandString（见文件头 2026-11-16 验证结论 a）。
def action(api, controller, cmd):
    """受控动作通道：不做只读校验，用于 MotorOn/MotionMode/Begin/Stop 这类动作。"""
    return raw_send(api, controller, cmd)


def run_write(args, action, plan, checker, executor, need_connected=True):
    """统一的写命令外壳：预检 -> 计划 -> (--yes) 执行 -> 回读 -> JSON。"""
    out = {
        "action": action,
        "ip": args.ip,
        "dry_run": not args.yes,
        "limits": SAFE_LIMITS,
    }
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["connected"] = connected
        if not connected:
            out["ok"] = False
            out["error"] = ("连接失败：AACommServer 未运行。请先启动 PCSuite（它会托管 AACommServer），或在桌面手动运行 E://PCSuite//AACommServer.exe，然后再试。" if not comm_server_listening() else "连接失败：AACommServer 在运行但拒绝连接，请检查是否有多个实例（端口 127.0.0.1:399）。")
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        g = guard(api, controller)
        out["precheck"] = plain(g)
        out["checks"] = checker(g)
        failed = [c for c in out["checks"] if not c["ok"]]
        if failed:
            out["ok"] = False
            out["refused"] = True
            out["reason"] = "预检未通过：" + "；".join(
                "不满足【%s】：%s" % (c["rule"], c["detail"]) for c in failed
            )
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 3

        out["plan"] = plan
        if not args.yes:
            out["ok"] = True
            out["executed"] = False
            out["note"] = "未执行。确认无误后加 --yes 才会真正下发。"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        try:
            res = executor(api, controller, ar, args)
            out["result"] = res
            # 执行器内部可能自己判定失败（例如所有候选关键字都不可用），要如实传递
            out["ok"] = not (isinstance(res, dict) and res.get("ok") is False)
            out["executed"] = True
        except Exception as exc:
            out["ok"] = False
            out["executed"] = True
            out["error"] = "%s: %s" % (type(exc).__name__, exc)
        finally:
            if not out.get("ok"):
                cleanup = restore_homing_protection(api, controller, rev0, fwd0, vel0)
                out["failure_cleanup"] = cleanup
                if not cleanup["verified"]:
                    out["warning"] = "回零失败且保护参数恢复未全部确认，停止后续运动"
            time.sleep(0.25)
            out["after"] = plain(guard(api, controller))
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0


def cmd_selftest(args):
    api, ct, ar = load_api()
    methods = [m for m in dir(api) if not m.startswith("_")]
    print(json.dumps({
        "ok": True,
        "dll_dir": DLL_DIR,
        "controller_type_AGD200": int(ct.AGD200),
        "api_method_count": len(methods),
        "key_methods": [m for m in (
            "Initialize", "Init", "Connect", "Disconnect", "SendCommandString",
            "SendBulkCommandString", "MotorOn", "MotorOff", "MoveAbs",
            "MoveRel", "Jog", "Stop", "SetPosition", "Shutdown",
        ) if m in methods],
        "controller_touched": False,
    }, ensure_ascii=False, indent=2))


def cmd_status(args):
    out = {"ok": False, "ip": args.ip, "writes_sent": 0, "reads": {}}
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["ok"] = connected
        if not connected:
            out["error"] = connection_hint()
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        for key in STATUS_KEYS:
            r = read_value(api, controller, key)
            out["reads"][key] = {"ok": r["ok"], "response": r["raw"]}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_read(args):
    out = {"ok": False, "ip": args.ip, "writes_sent": 0}
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["ok"] = connected
        if not connected:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        out["keyword"] = args.keyword
        try:
            ok, resp = send(api, controller, args.keyword)
            out["read_ok"] = ok
            out["response"] = resp.strip()
        except Exception as exc:
            out["error"] = str(exc)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_probe(args):
    out = {"ok": False, "ip": args.ip, "writes_sent": 0, "probes": {}}
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["ok"] = connected
        if not connected:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        for key in args.keywords:
            r = read_value(api, controller, key)
            out["probes"][key] = {"ok": r["ok"], "response": r["raw"]}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_arm(args):
    def checker(g):
        return [
            check("无控制器故障", val(g, "AConFlt") == 0, "AConFlt=%s" % val(g, "AConFlt")),
            check("当前位置在软限位内",
                  val(g, "ARevPLim") is not None and val(g, "AFwdPLim") is not None
                  and val(g, "ARevPLim") < val(g, "APos") < val(g, "AFwdPLim"),
                  "APos=%s, 限位=[%s, %s]" % (val(g, "APos"), val(g, "ARevPLim"), val(g, "AFwdPLim"))),
        ]

    def executor(api, controller, ar, a):
        ok, resp = action(api, controller, "AMotorOn=1")
        time.sleep(0.4)
        return {"cmd": "AMotorOn=1", "response": resp,
                "AMotorOn": read_value(api, controller, "AMotorOn")["raw"]}

    return run_write(args, "arm", "MotorOn(A 轴)", checker, executor)


def cmd_disarm(args):
    def checker(g):
        return [check("允许下使能", True, "下使能是安全动作，任何时候都放行")]

    def executor(api, controller, ar, a):
        ok, resp = action(api, controller, "AMotorOn=0")
        time.sleep(0.3)
        return {"cmd": "AMotorOn=0", "response": resp,
                "AMotorOn": read_value(api, controller, "AMotorOn")["raw"]}

    return run_write(args, "disarm", "MotorOff(A 轴)", checker, executor)


def cmd_jograw(args):
    """直接下发 Jog/Stop，不做安全检查，供常驻会话被闭环程序高频调用。

    为什么要它：cmd_jog 每调用一次要读六七个参数做检查，几毫秒起步，
    闭环 60~100 Hz 下负担太重。这个口子只做一件事——发速度或停。

    安全责任在使用方：闭环程序自己负责故障码、软限位、位置跳变判断。
    """
    out = {"ok": False, "speed": args.speed}
    with session(args.ip) as (api, ct, ar, controller, connected):
        if not connected:
            out["error"] = connection_hint()
            print(json.dumps(out, ensure_ascii=False))
            return 1
        try:
            if int(args.speed) == 0:
                api.Stop(controller, ar.A)
                out["action"] = "stop"
            else:
                api.Jog(controller, ar.A, int(args.speed))
                out["action"] = "jog"
            out["ok"] = True
        except Exception as exc:
            out["error"] = "%s: %s" % (type(exc).__name__, exc)
        print(json.dumps(out, ensure_ascii=False))
        return 0


def cmd_jog(args):
    vel = int(args.velocity)
    ms = int(args.ms)

    def checker(g):
        pos, rev, fwd = val(g, "APos"), val(g, "ARevPLim"), val(g, "AFwdPLim")
        max_vel = min(SAFE_LIMITS["max_vel"], val(g, "AMaxVel") or SAFE_LIMITS["max_vel"])
        margin = SAFE_LIMITS["margin"]
        room_ok = (pos is not None and fwd is not None and rev is not None
                   and ((vel > 0 and fwd - pos > margin) or (vel < 0 and pos - rev > margin)))
        return [
            check("无控制器故障", val(g, "AConFlt") == 0, "AConFlt=%s" % val(g, "AConFlt")),
            check("电机已使能", val(g, "AMotorOn") == 1, "AMotorOn=%s" % val(g, "AMotorOn")),
            check("速度非零且不超上限", 0 < abs(vel) <= max_vel, "|%d| vs 上限 %d" % (vel, max_vel)),
            check("点动时长合规", 0 < ms <= SAFE_LIMITS["max_jog_ms"], "%d ms（上限 %d）" % (ms, SAFE_LIMITS["max_jog_ms"])),
            check("该方向限位余量足够", room_ok, "APos=%s, [%s, %s], 需>%d" % (pos, rev, fwd, margin)),
        ]

    def executor(api, controller, ar, a):
        before = read_value(api, controller, "APos")["raw"]
        sent_stop = False
        try:
            action(api, controller, "AMotionMode=0")      # 0 = Jog：恒速走到 Stop
            action(api, controller, "ASpeed=%d" % vel)    # 符号决定方向
            action(api, controller, "ABegin")
            time.sleep(ms / 1000.0)
        finally:
            try:
                action(api, controller, "AStop")
                sent_stop = True
            except Exception as exc:
                sent_stop = "Stop 失败: %s" % exc
        time.sleep(0.2)
        return {
            "cmd": "MotionMode=0, ASpeed=%d, Begin, sleep %d ms, Stop" % (vel, ms),
            "pos_before": before,
            "pos_after": read_value(api, controller, "APos")["raw"],
            "stop_sent": sent_stop,
        }

    return run_write(args, "jog",
                     "Jog(A, %d counts/s) 持续 %d ms，然后 Stop" % (vel, ms),
                     checker, executor)


def cmd_move(args):
    target = int(args.position)
    speed = int(args.speed)

    def checker(g):
        pos, rev, fwd = val(g, "APos"), val(g, "ARevPLim"), val(g, "AFwdPLim")
        margin = SAFE_LIMITS["margin"]
        max_vel = min(SAFE_LIMITS["max_vel"], val(g, "AMaxVel") or SAFE_LIMITS["max_vel"])
        inside = (rev is not None and fwd is not None
                  and rev + margin <= target <= fwd - margin)
        return [
            check("无控制器故障", val(g, "AConFlt") == 0, "AConFlt=%s" % val(g, "AConFlt")),
            check("电机已使能", val(g, "AMotorOn") == 1, "AMotorOn=%s" % val(g, "AMotorOn")),
            check("目标在限位安全区内", inside,
                  "目标 %d, 允许 [%s, %s]" % (target,
                                             (rev + margin) if rev is not None else None,
                                             (fwd - margin) if fwd is not None else None)),
            check("速度不超上限", 0 < speed <= max_vel, "%d vs 上限 %d" % (speed, max_vel)),
            check("目标与当前位置不同", pos is not None and target != pos, "APos=%s" % pos),
        ]

    def executor(api, controller, ar, a):
        action(api, controller, "AMotionMode=1")        # 1 = PTP：走到 AbsTrgt 停
        action(api, controller, "ASpeed=%d" % speed)
        action(api, controller, "AAbsTrgt=%d" % target)
        readback = read_value(api, controller, "AAbsTrgt")["raw"]
        ok, resp = action(api, controller, "ABegin")

        deadline = time.time() + SAFE_LIMITS["move_timeout_s"]
        settled = False
        last_err = None
        while time.time() < deadline:
            time.sleep(0.1)
            stat = read_value(api, controller, "AMotionStat")["value"]
            last_err = read_value(api, controller, "APosErr")["value"]
            if stat == 0:                 # 0 = 已停止
                settled = True
                break
        if not settled:
            action(api, controller, "AStop")
        return {
            "cmd": "MotionMode=1, ASpeed=%d, AbsTrgt=%d, Begin" % (speed, target),
            "target_readback": readback,
            "begin": resp,
            "settled": settled,
            "last_pos_err": last_err,
            "pos": read_value(api, controller, "APos")["raw"],
        }

    return run_write(args, "move",
                     "MoveAbs(A, %d, speed=%d)（等待到位，超时 %.0f s 则 Stop）"
                     % (target, speed, SAFE_LIMITS["move_timeout_s"]),
                     checker, executor)


def bulk_read(api, controller, keys=SAMPLE_KEYS):
    """一次读回多个通道：命令用 ';' 分隔，响应用 '>' 分隔。失败返回 None。"""
    try:
        res = api.SendBulkCommandString(controller, ";".join(keys))
    except Exception:
        return None
    if isinstance(res, tuple) and len(res) >= 2:
        ok, resp = bool(res[0]), str(res[1])
    else:
        ok, resp = bool(res), ""
    if not ok or "ERR" in resp:
        return None
    parts = [p.strip() for p in resp.split(">")]
    if len(parts) != len(keys):
        return None
    try:
        return [int(p) for p in parts]
    except ValueError:
        return None


def default_csv(prefix):
    return os.path.join(DATA_DIR, "%s_%s.csv" % (prefix, time.strftime("%Y%m%d_%H%M%S")))


def csv_writer(path):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    f = open(path, "w", encoding="utf-8-sig", newline="")
    w = csv.writer(f)
    w.writerow(SAMPLE_HEADER)
    return f, w


def wait_still(api, controller, timeout=3.0):
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout:
        time.sleep(0.04)
        s = bulk_read(api, controller)
        if s is not None and s[4] == 0:
            return True
    return False


def goto_abs(api, controller, target, speed, timeout=8.0):
    """PTP 到绝对位置并等待停止。返回是否在超时前停下。"""
    action(api, controller, "AMotionMode=1")
    action(api, controller, "ASpeed=%d" % speed)
    action(api, controller, "AAbsTrgt=%d" % target)
    action(api, controller, "ABegin")
    t0 = time.perf_counter()
    started = False
    while time.perf_counter() - t0 < timeout:
        time.sleep(0.03)
        s = bulk_read(api, controller)
        if s is None:
            continue
        if s[4] != 0:
            started = True
        elif started:
            return True
        elif time.perf_counter() - t0 > 0.4:
            return True          # 本来就在目标附近，没有产生运动
    action(api, controller, "AStop")
    return False


def scan_stats(rows, duration, times=None):
    """采集质量统计：平均/中位采样率、最大间隔、停顿次数与总时长。

    单看中位数会被"追赶期"拉高（停顿后连发几十个 1 ms 样本），
    单看平均值又会被停顿拉低，所以两者都给，并单独报停顿。
    """
    if not rows:
        return {}
    pos = [r[0] for r in rows]
    curr = [abs(r[2]) for r in rows]
    err = [abs(r[3]) for r in rows]
    out = {
        "samples": len(rows),
        "duration_s": round(duration, 2),
        "avg_hz": round(len(rows) / duration, 1) if duration > 0 else None,
        "pos_min": min(pos),
        "pos_max": max(pos),
        "pos_span": max(pos) - min(pos),
        "max_abs_curr_mA": max(curr),
        "max_abs_pos_err": max(err),
    }
    if times and len(times) > 4:
        d = [b - a for a, b in zip(times, times[1:]) if b > a]
        if d:
            ds = sorted(d)
            stalls = [x for x in d if x > 0.05]          # >50 ms 视为一次通信停顿
            free = sum(d) - sum(stalls)
            out["median_dt_ms"] = round(ds[len(ds) // 2] * 1000, 2)
            out["max_gap_ms"] = round(ds[-1] * 1000, 1)
            out["stalls"] = {
                "count": len(stalls),
                "total_s": round(sum(stalls), 2),
                "max_ms": round(max(stalls) * 1000, 1) if stalls else 0,
            }
            out["hz_excl_stall"] = round(len(d) / free, 0) if free > 0 else None
    return out


def cmd_log(args):
    """静止状态下的多通道记录，用于测基线噪声与漂移。"""
    seconds = float(args.seconds)
    hz = float(args.hz)
    out = {"action": "log", "ip": args.ip, "seconds": seconds, "hz": hz}
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["connected"] = connected
        if not connected:
            out["ok"] = False
            out["error"] = ("连接失败：AACommServer 未运行。请先启动 PCSuite（它会托管 AACommServer），或在桌面手动运行 E://PCSuite//AACommServer.exe，然后再试。" if not comm_server_listening() else "连接失败：AACommServer 在运行但拒绝连接，请检查是否有多个实例（端口 127.0.0.1:399）。")
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        g = guard(api, controller)
        out["precheck"] = plain(g)
        if val(g, "AConFlt") != 0:
            out["ok"] = False
            out["refused"] = True
            out["reason"] = "存在活动故障 AConFlt=%s" % val(g, "AConFlt")
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 3

        path = args.csv or default_csv("log")
        f, w = csv_writer(path)
        rows = []
        dropped = 0
        period = (1.0 / hz) if hz > 0 else 0.0    # hz<=0 表示不限速，读多快算多快
        t0 = time.perf_counter()
        try:
            n = 0
            times = []
            while True:
                if time.perf_counter() - t0 >= seconds:
                    break
                s = bulk_read(api, controller)
                t = time.perf_counter() - t0      # 读完再打时间戳，否则读数与时刻错位
                if s is None:
                    dropped += 1
                else:
                    w.writerow([round(t, 4), 0, 0] + s)
                    rows.append(s)
                    times.append(t)
                n += 1
                if period > 0:
                    dt = t0 + n * period - time.perf_counter()
                    if dt > 0:
                        time.sleep(dt)
        finally:
            f.close()
        duration = time.perf_counter() - t0
        out["stats"] = scan_stats(rows, duration, times)
        out["dropped"] = dropped
        out["csv"] = path
        out["ok"] = bool(rows)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 4


def cmd_scan(args):
    frm, to = int(args.start), int(args.end)
    speed = int(args.speed)
    passes = int(args.passes)
    hz = float(args.hz)

    def checker(g):
        rev, fwd = val(g, "ARevPLim"), val(g, "AFwdPLim")
        margin = SAFE_LIMITS["margin"]
        max_vel = min(SAFE_LIMITS["max_vel"], val(g, "AMaxVel") or SAFE_LIMITS["max_vel"])
        inside = (rev is not None and fwd is not None
                  and all(rev + margin <= x <= fwd - margin for x in (frm, to)))
        return [
            check("无控制器故障", val(g, "AConFlt") == 0, "AConFlt=%s" % val(g, "AConFlt")),
            check("电机已使能", val(g, "AMotorOn") == 1 or args.arm, "AMotorOn=%s" % val(g, "AMotorOn")),
            check("两端点都在限位安全区内", inside,
                  "区间 [%d, %d]，允许 [%s, %s]"
                  % (frm, to,
                     (rev + margin) if rev is not None else None,
                     (fwd - margin) if fwd is not None else None)),
            check("速度不超上限", 0 < speed <= max_vel, "%d vs 上限 %d" % (speed, max_vel)),
            check("两端点不同", frm != to, "起点 %d，终点 %d" % (frm, to)),
            check("往返次数 1~20", 1 <= passes <= 20, str(passes)),
        ]

    def executor(api, controller, ar, a):
        if val(guard(api, controller), "AMotorOn") != 1:
            action(api, controller, "AMotorOn=1")
            time.sleep(0.4)

        path = args.csv or default_csv("scan")
        f, w = csv_writer(path)
        rows, times, per_pass = [], [], []
        period = (1.0 / hz) if hz > 0 else 0.0    # hz<=0 表示不限速
        t_start = time.perf_counter()
        try:
            goto_ok = goto_abs(api, controller, frm, speed)
            for p in range(passes):
                target = to if p % 2 == 0 else frm
                cur = bulk_read(api, controller)
                if cur is None:
                    break
                direction = 1 if target >= cur[0] else -1
                deadline = (time.perf_counter()
                            + abs(target - cur[0]) / max(speed, 1) * 4.0 + 5.0)
                n0 = len(rows)
                # 用 PTP 而不是 Jog：PTP 精确停在目标点，不会像 AStop 那样滑出上千 counts；
                # 加减速段各约 125 counts（v²/2a = 5000²/200000），占 20,000 行程的 0.6%。
                action(api, controller, "AMotionMode=1")
                action(api, controller, "ASpeed=%d" % speed)
                action(api, controller, "AAbsTrgt=%d" % target)
                action(api, controller, "ABegin")
                started = False
                try:
                    while True:
                        s = bulk_read(api, controller)
                        t = time.perf_counter() - t_start
                        if s is not None:
                            w.writerow([round(t, 4), p + 1, direction] + s)
                            rows.append(s)
                            times.append(t)
                            if s[4] != 0:
                                started = True
                            elif started:
                                break                                  # 已到位
                        if time.perf_counter() > deadline:
                            break
                        if period > 0:
                            time.sleep(period)
                finally:
                    action(api, controller, "AStop")
                wait_still(api, controller)
                per_pass.append({"pass": p + 1, "dir": direction, "target": target,
                                 "samples": len(rows) - n0})
        finally:
            try:
                action(api, controller, "AStop")
            finally:
                f.close()

        duration = time.perf_counter() - t_start
        stats = scan_stats(rows, duration, times)
        stats["passes"] = per_pass
        stats["goto_start_ok"] = goto_ok
        return {"cmd": "scan [%d, %d] speed=%d passes=%d" % (frm, to, speed, passes),
                "csv": path, "stats": stats,
                "final_pos": read_value(api, controller, "APos")["raw"]}

    return run_write(args, "scan",
                     "恒速往返扫描：起点 %d、终点 %d、速度 %d counts/s、往返 %d 次、采样 %.0f Hz"
                     % (frm, to, speed, passes, hz),
                     checker, executor)


def cmd_save(args):
    # 手册里没有独立的“保存”关键字页，DLL 也没有 Save 方法，
    # 只能按候选名逐个试；ERR 13 = 该 CAN 映射不存在，换下一个。
    candidates = args.keyword or ["ASave", "Save", "ASave=1", "SaveParams"]

    def checker(g):
        return [
            check("无控制器故障", val(g, "AConFlt") == 0, "AConFlt=%s" % val(g, "AConFlt")),
            # 实测：伺服使能时 ASave 返回 ERR 22，必须先把电机禁能
            check("电机已禁能", val(g, "AMotorOn") == 0, "AMotorOn=%s" % val(g, "AMotorOn")),
        ]

    def executor(api, controller, ar, a):
        tried = []
        for cmd in candidates:
            try:
                ok, resp = raw_send(api, controller, cmd)
            except Exception as exc:
                tried.append({"cmd": cmd, "ok": False, "response": str(exc)})
                continue
            body = resp.strip()
            tried.append({"cmd": cmd, "ok": ok, "response": body})
            # ERR 13 = 无此 CAN 映射 → 换下一个候选；其余响应视为已执行
            if "ERR 13" in body or "ERR 2" in body:
                continue
            return {"cmd": cmd, "ok": ok, "response": body, "tried": tried,
                    "snapshot": {k: read_value(api, controller, k)["raw"]
                                 for k in SAVE_SNAPSHOT_KEYS}}
        return {"ok": False, "tried": tried,
                "error": "候选关键字全部不可用，请按 PCSuite 手册确认保存命令"}

    return run_write(args, "save", "把当前 RAM 参数写入控制器闪存（断电不丢）",
                     checker, executor)



def restore_homing_protection(api, controller, reverse, forward, max_velocity):
    """停止回零，并逐项恢复临时修改的保护参数，记录每一步的回读。"""
    commands = ["AHomingOn=0", "AStop"]
    expected = {"ARevPLim": reverse, "AFwdPLim": forward, "AMaxVel": max_velocity}
    commands.extend(f"{key}={value}" for key, value in expected.items() if value is not None)
    failures = []
    for command in commands:
        try:
            ok, response = action(api, controller, command)
            if not ok or "ERR" in str(response).upper():
                failures.append(f"{command}: {response}")
        except Exception as exc:
            failures.append(f"{command}: {exc}")
    actual = {key: read_value(api, controller, key) for key in expected}
    for key, value in expected.items():
        if value is None or actual[key]["value"] != value:
            failures.append(f"{key} 未确认恢复")
    motion = read_value(api, controller, "AMotionStat")
    if motion["value"] != 0:
        failures.append("未确认停止")
    return {"verified": not failures, "readback": actual, "failures": failures}


def cmd_homing(args):
    """回零包装：临时放宽软限位 → 触发 → 轮询 → 成功后恢复限位。

    为什么不直接用 PCSuite：回零第 3 步是“高位置误差检测撞硬停止”，
    往负方向走；而正常运行时限位是紧的（-31,558），上电位置常常贴在
    限位上，一动就被挡 → 超时 ERR -2。这是实测踩过的坑，所以这里把
    “先放宽、后收紧”固化进命令。
    """
    wide = int(args.wide_limit)
    restore = not args.no_restore
    out = {"action": "homing", "ip": args.ip, "dry_run": not args.yes}

    with session(args.ip) as (api, ct, ar, controller, connected):
        out["connected"] = connected
        if not connected:
            out["ok"] = False
            out["error"] = ("连接失败：AACommServer 未运行。请先启动 PCSuite（它会托管 AACommServer），或在桌面手动运行 E://PCSuite//AACommServer.exe，然后再试。" if not comm_server_listening() else "连接失败：AACommServer 在运行但拒绝连接，请检查是否有多个实例（端口 127.0.0.1:399）。")
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        def rd(key):
            return read_value(api, controller, key)

        def step_label(n):
            """HomingStep 是“第几步”(1..N)，不是步骤类型；类型要去 AHomingDef 里查。"""
            if n is None:
                return "未知"
            if n == 0:
                return "未执行"
            typ = rd("AHomingDef[%d]" % ((n - 1) * 10 + 1))["value"]
            return "第%d步（类型 %s：%s）" % (n, typ, HOMING_STEP_TEXT.get(typ, "未知"))

        g = guard(api, controller)
        pos0, rev0, fwd0 = val(g, "APos"), val(g, "ARevPLim"), val(g, "AFwdPLim")
        vel0 = val(g, "AMaxVel")
        h_on, h_stat, h_step = rd("AHomingOn"), rd("AHomingStat"), rd("AHomingStep")

        out["precheck"] = plain(g)
        out["homing_before"] = {
            "HomingOn": h_on["raw"],
            "HomingStat": h_stat["raw"],
            "HomingStatText": HOMING_STAT_TEXT.get(h_stat["value"], "未知"),
            "HomingStep": h_step["raw"],
            "HomingStepText": step_label(h_step["value"]),
        }

        out["checks"] = [
            check("无控制器故障", val(g, "AConFlt") == 0, "AConFlt=%s" % val(g, "AConFlt")),
            check("轴静止", val(g, "AMotionStat") == 0, "AMotionStat=%s" % val(g, "AMotionStat")),
            check("没有正在进行的回零", h_on["value"] == 0, "AHomingOn=%s" % h_on["raw"]),
            check("放宽后的限位能包住当前位置",
                  pos0 is not None and -wide < pos0 < wide,
                  "APos=%s, 放宽后=[%d, %d]" % (pos0, -wide, wide)),
        ]
        failed = [c for c in out["checks"] if not c["ok"]]
        if failed:
            out["ok"] = False
            out["refused"] = True
            out["reason"] = "预检未通过：" + "；".join(
                "不满足【%s】：%s" % (c["rule"], c["detail"]) for c in failed
            )
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 3

        out["plan"] = {
            "1": "临时放宽软限位 ARevPLim=%d / AFwdPLim=%d" % (-wide, wide),
            "2": "临时放开速度闸 AMaxVel=%d（当前 %s），避免撞端振动触发 1019"
                 % (HOMING_WIDE_VEL, vel0),
            "3": "AHomingOn=1 触发回零（步骤定义见 AHomingDef[]，共 9 步）",
            "4": "轮询 AHomingStat/AHomingStep，直到 100 或负值（上限 %.0f s）" % args.timeout,
            "5": ("成功后恢复限位 %s / %s、MaxVel=%s" % (rev0, fwd0, vel0)) if restore
                 else "保持宽限位、宽速度（--no-restore）",
        }
        if not args.yes:
            out["ok"] = True
            out["executed"] = False
            out["note"] = "未执行。确认无误后加 --yes 才会真正下发；过程中电机会撞一次机械端。"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        t0 = time.time()
        try:
            action(api, controller, "ARevPLim=%d" % (-wide))
            action(api, controller, "AFwdPLim=%d" % wide)
            if vel0 is None or vel0 < HOMING_WIDE_VEL:
                action(api, controller, "AMaxVel=%d" % HOMING_WIDE_VEL)
            time.sleep(0.2)
            ok, resp = action(api, controller, "AHomingOn=1")

            timeline = []
            last_seen = None
            stat = step = None
            while time.time() - t0 < args.timeout:
                time.sleep(0.15)
                stat = rd("AHomingStat")["value"]
                step = rd("AHomingStep")["value"]
                on_now = rd("AHomingOn")["value"]
                if (stat, step) != last_seen:
                    timeline.append({
                        "t": round(time.time() - t0, 2),
                        "HomingStat": stat,
                        "HomingStatText": HOMING_STAT_TEXT.get(stat, "执行中(第%s步)" % stat),
                        "HomingStep": step,
                        "HomingStepText": step_label(step),
                        "MotorOn": rd("AMotorOn")["value"],
                        "Pos": rd("APos")["value"],
                        "Curr_mA": rd("AMotorCurr")["value"],
                    })
                    last_seen = (stat, step)
                if stat == 100 or (stat is not None and stat < 0):
                    break
                if on_now == 0 and stat is not None and stat >= 0:
                    # HomingOn 被控制器自动清零，但状态还没落到终值，多等一拍
                    time.sleep(0.3)
                    stat = rd("AHomingStat")["value"]
                    break

            out["result"] = {
                "trigger": resp,
                "HomingStat": stat,
                "HomingStatText": HOMING_STAT_TEXT.get(stat, "未知"),
                "HomingStep": step,
                "HomingStepText": step_label(step),
                "elapsed_s": round(time.time() - t0, 2),
                "timeline": timeline,
                "pos_after_homing": rd("APos")["raw"],
            }
            out["ok"] = stat == 100
            out["executed"] = True

            # 只有成功才收紧；失败时保持宽限位，避免在未知坐标下再被限位卡死
            if out["ok"] and restore:
                rev_new = args.rev if args.rev is not None else rev0
                fwd_new = args.fwd if args.fwd is not None else fwd0
                if rev_new is not None and fwd_new is not None:
                    action(api, controller, "ARevPLim=%d" % rev_new)
                    action(api, controller, "AFwdPLim=%d" % fwd_new)
                    out["result"]["restored_limits"] = {"ARevPLim": rev_new, "AFwdPLim": fwd_new}
                if vel0 is not None:
                    action(api, controller, "AMaxVel=%d" % vel0)
                    out["result"]["restored_max_vel"] = vel0
                if not args.keep_enabled:
                    # 回零序列第 1 步会把电机使能，结束时禁能，方便紧接着 save（ASave 要求伺服关闭）
                    action(api, controller, "AMotorOn=0")
                    out["result"]["disarmed_after"] = True
        except Exception as exc:
            out["ok"] = False
            out["executed"] = True
            out["error"] = "%s: %s" % (type(exc).__name__, exc)
        finally:
            time.sleep(0.25)
            out["after"] = plain(guard(api, controller))

        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 4


# ConFlt 故障码（编程手册 p114-115）
CONFLT_TEXT = {
    0: "无故障",
    1001: "检测到中止信号", 1002: "电机相位对地短路", 1003: "编码器断开连接",
    1004: "FPGA 看门狗未接收到", 1005: "PWM 死区时间过短", 1006: "霍尔输入断开连接",
    1007: "电机堵转", 1008: "总线电压过高", 1009: "总线电压过低",
    1010: "逻辑电压过高", 1011: "逻辑电压过低", 1012: "总线电流过高",
    1013: "相 A 电流过高", 1014: "相 B 电流过高", 1015: "相 C 电流过高",
    1016: "电机电流过高", 1017: "驱动器功率超出限制", 1018: "IPM 温度过高",
    1019: "速度过高", 1020: "位置误差超出限制",
    1021: "5V 输出引脚激活了电流限制", 1022: "电机过热", 1023: "电源电压过低",
    1024: "电机电流过高", 1025: "驱动器功率超出限制", 1026: "IPM 温度过高",
    1027: "速度过高", 1028: "位置误差超出限制", 1029: "编码器故障",
    1030: "电机过载", 1031: "电机温度过高", 1032: "电机电流不平衡",
    1033: "电机电压不平衡", 1034: "电机相位不平衡", 1035: "电机相位丢失",
    1036: "电机相位短路", 1037: "电机相位对地短路", 1038: "电机相位对相位短路",
    1039: "电机相位对电源短路", 1040: "电机相位对逻辑短路",
    1041: "电机相位对地短路", 1042: "电机相位对相位短路",
    1043: "电机相位对电源短路", 1044: "电机相位对逻辑短路",
    1045: "电机相位对地短路", 1046: "力控：未配置模拟力反馈",
    1047: "电机相位对电源短路", 1048: "其他成员轴关闭了电机",
    1049: "全闭环速度差异过大", 1050: "外部故障输入被激活",
    1051: "内部继电器仍闭合", 1052: "STO2 被激活",
    1053: "AmpType 不允许用于此产品", 1054: "交流电源输入缺相",
}


def cmd_fault(args):
    """读故障码与最近错误日志；--clear --yes 清故障。"""
    out = {"action": "fault", "ip": args.ip, "dry_run": not args.yes}
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["connected"] = connected
        if not connected:
            out["ok"] = False
            out["error"] = ("连接失败：AACommServer 未运行。请先启动 PCSuite（它会托管 AACommServer），或在桌面手动运行 E://PCSuite//AACommServer.exe，然后再试。" if not comm_server_listening() else "连接失败：AACommServer 在运行但拒绝连接，请检查是否有多个实例（端口 127.0.0.1:399）。")
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        def rd(key):
            return read_value(api, controller, key)

        conf = rd("AConFlt")
        out["AConFlt"] = conf["raw"]
        out["AConFltText"] = CONFLT_TEXT.get(conf["value"], "未收录的码")
        out["AMotorReason"] = rd("AMotorReason")["raw"]
        out["AMotorOn"] = rd("AMotorOn")["raw"]
        out["recent_errors"] = {
            "ErrLog[1]": rd("AErrLog[1]")["raw"],
            "ErrLog[2]": rd("AErrLog[2]")["raw"],
            "ErrLog[3]": rd("AErrLog[3]")["raw"],
            "ErrLog[4]": rd("AErrLog[4]")["raw"],
        }

        if not args.clear:
            out["ok"] = True
            out["note"] = "只读。加 --clear --yes 才会清故障。"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        if conf["value"] == 0:
            out["ok"] = True
            out["note"] = "当前无故障，无需清除。"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        if not args.yes:
            out["ok"] = True
            out["executed"] = False
            out["note"] = "未执行。加 --yes 才会下发 AClearFlt（必要时回落到 使能→禁能 清故障）。"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        steps = []
        ok, resp = action(api, controller, "AClearFlt")
        steps.append({"cmd": "AClearFlt", "ok": ok, "response": resp.strip()})
        time.sleep(0.2)
        after = rd("AConFlt")["value"]
        if after != 0:
            # 回落方案：ConFlt 在下次电机使能时自动清除
            action(api, controller, "AMotorOn=1")
            time.sleep(0.4)
            action(api, controller, "AMotorOn=0")
            time.sleep(0.3)
            steps.append({"cmd": "AMotorOn=1 → 0（使能即清 ConFlt）", "ok": True, "response": ""})
            after = rd("AConFlt")["value"]
        out["steps"] = steps
        out["AConFlt_after"] = after
        out["AConFltText_after"] = CONFLT_TEXT.get(after, "未收录的码")
        out["ok"] = after == 0
        out["executed"] = True
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 4


def cmd_homingdef(args):
    """查看（并可还原）控制器里的回零序列 AHomingDef[]。"""
    out = {"action": "homingdef", "ip": args.ip, "dry_run": not args.yes}
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["connected"] = connected
        if not connected:
            out["ok"] = False
            out["error"] = ("连接失败：AACommServer 未运行。请先启动 PCSuite（它会托管 AACommServer），或在桌面手动运行 E://PCSuite//AACommServer.exe，然后再试。" if not comm_server_listening() else "连接失败：AACommServer 在运行但拒绝连接，请检查是否有多个实例（端口 127.0.0.1:399）。")
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        def rd(key):
            return read_value(api, controller, key)

        # 先读各步类型，遇到 0（结束回零）就停
        types = []
        for base in range(1, 151, 10):
            t = rd("AHomingDef[%d]" % base)["value"]
            if t is None:
                break
            types.append((base, t))
            if t == 0:
                break

        steps, current = [], {}
        for base, typ in types:
            params = {}
            if typ != 0:
                for pno in range(2, 10):                 # 参数编号 2..9 → 下标 base+1..base+8
                    idx = base + pno - 1
                    v = rd("AHomingDef[%d]" % idx)["value"]
                    params[idx] = v
                    current[idx] = v
            current[base] = typ
            steps.append({
                "step": (base - 1) // 10 + 1,
                "type": typ,
                "type_text": HOMING_STEP_TEXT.get(typ, "未收录的类型"),
                "params": {("HomingDef[%d]" % idx): v
                           for idx, v in params.items() if v not in (None, 0)},
            })
        out["current"] = steps

        expected = homing_flat()
        diffs = [{"key": "AHomingDef[%d]" % i, "now": current.get(i), "expected": v}
                 for i, v in sorted(expected.items()) if current.get(i) != v]
        out["diff_vs_known_good"] = diffs

        if not args.restore:
            out["ok"] = True
            out["note"] = "只读。加 --restore --yes 才会写回已知可用序列。"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        if not args.yes:
            out["ok"] = True
            out["executed"] = False
            out["plan"] = "写回 %d 个 AHomingDef 元素（不清零未列元素）" % len(expected)
            out["note"] = "未执行。加 --yes 才会真正写入。"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        written = []
        for i in sorted(expected):
            action(api, controller, "AHomingDef[%d]=%d" % (i, expected[i]))
            written.append(i)
        # 注意：不要清零“未在标准序列里出现”的元素。
        # 某些步骤类型的未列参数实际是“最大步进时间”，清零会让该步立即超时（ERR -2），
        # 2026-11-16 就踩过：[73] 16384 被清成 0，第 8 步“设置位置”当场失败。

        # 回读校验
        bad = [i for i in sorted(expected)
               if rd("AHomingDef[%d]" % i)["value"] != expected[i]]
        out["written_count"] = len(written)
        out["verify_failed"] = ["AHomingDef[%d]" % i for i in bad]
        out["ok"] = not bad
        out["executed"] = True
        out["note"] = "写完记得 save --yes 存闪存，否则断电丢失。"
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 4


# set 子命令的白名单：只放“写错最多不动、不会飞车”的量。
SET_WHITELIST = {
    "ARevPLim", "AFwdPLim", "AMaxVel", "ASpeed", "AAccel", "ADecel",
    "AContCL", "APeakCL",
}


def cmd_set(args):
    """批量写白名单内的参数，用于从异常状态恢复（例如回零失败后把限位设回去）。"""
    pairs = []
    for item in args.assignments:
        if "=" not in item:
            raise ValueError("格式应为 KEY=VALUE -> " + item)
        key, raw = item.split("=", 1)
        key = key.strip()
        if key not in SET_WHITELIST:
            raise ValueError("拒绝写入 %s：不在白名单 %s" % (key, sorted(SET_WHITELIST)))
        pairs.append((key, int(raw)))

    out = {"action": "set", "ip": args.ip, "dry_run": not args.yes,
           "assignments": dict(pairs)}
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["connected"] = connected
        if not connected:
            out["ok"] = False
            out["error"] = ("连接失败：AACommServer 未运行。请先启动 PCSuite（它会托管 AACommServer），或在桌面手动运行 E://PCSuite//AACommServer.exe，然后再试。" if not comm_server_listening() else "连接失败：AACommServer 在运行但拒绝连接，请检查是否有多个实例（端口 127.0.0.1:399）。")
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        def rd(key):
            return read_value(api, controller, key)

        target = dict(pairs)
        out["before"] = {k: rd(k)["raw"] for k in target}
        rev = target.get("ARevPLim", rd("ARevPLim")["value"])
        fwd = target.get("AFwdPLim", rd("AFwdPLim")["value"])
        pos = rd("APos")["value"]

        out["checks"] = [
            check("反向限位 < 正向限位", rev is not None and fwd is not None and rev < fwd,
                  "[%s, %s]" % (rev, fwd)),
        ]
        if rev is not None and fwd is not None and pos is not None and not (rev < pos < fwd):
            out["warning"] = "写完后当前位置 %s 在新限位 [%s, %s] 之外，轴将无法朝越界方向运动" % (pos, rev, fwd)

        failed = [c for c in out["checks"] if not c["ok"]]
        if failed:
            out["ok"] = False
            out["refused"] = True
            out["reason"] = "预检未通过：" + "；".join(c["detail"] for c in failed)
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 3

        if not args.yes:
            out["ok"] = True
            out["executed"] = False
            out["plan"] = "写入 " + ", ".join("%s=%d" % kv for kv in pairs)
            out["note"] = "未执行。加 --yes 才会真正下发；写完记得 save --yes 存闪存。"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        for key, value in pairs:
            action(api, controller, "%s=%d" % (key, value))
        time.sleep(0.2)
        out["after"] = {k: rd(k)["raw"] for k in target}
        out["ok"] = all(int(out["after"][k]) == v for k, v in pairs)
        out["executed"] = True
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 4


# 力控参数关键字：必须带 A 轴前缀，裸 "Force" 会报 ERR 2。
FORCE_KEYS = [
    "AForce", "AForceRef", "AForceErr", "AForceGain", "AForceKi", "AForceKd",
    "AMaxForceErr", "AForceCmdSrc", "AForcePosErrTh", "AForceAInTh",
    "AForceRefFilt", "AControlMode",
]
FORCE_GUARD_COUNTS = 300      # 进力控模式后允许的最大位移
FORCE_TEST_MAXVEL = 500      # 模式验证期间把速度闸压到这个值（0.025 mm/s）


# 这些 API 方法没有 AxisRef 参数，调用时不能插 ar.A
NO_AXIS_METHODS = {"SendCommandString", "SendBulkCommandString", "Shutdown",
                   "SetDefaultTimeout", "GetDefaultTimeout"}


def cmd_api(args):
    """通用调用：api <方法名> [参数...]，轴参数固定为 A。

    为什么要它：GoToForceMode → Begin → 使能 这种多步流程，用固定子命令跑不了，
    而每开一个新进程就要重新建连、又会踩控制器“只留一个会话”的坑。
    有了这个口子，常驻 shell 里一条连接就能把整套流程走完。
    """
    out = {"ok": False, "method": args.name, "args": list(args.args)}
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["connected"] = connected
        if not connected:
            out["error"] = connection_hint()
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        fn = getattr(api, args.name, None)
        if fn is None:
            out["error"] = "API 上没有这个方法"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0
        conv = []
        for a in args.args:
            # 支持数组参数：[1,2,3] -> System.Int32[]
            if a.startswith("[") and a.endswith("]"):
                try:
                    vals = [int(x) for x in a[1:-1].split(",") if x.strip()]
                    from System import Array, Int32
                    conv.append(Array[Int32](vals))
                    continue
                except Exception:
                    pass
            try:
                conv.append(int(a))
            except ValueError:
                conv.append(a)
        try:
            # SendCommandString / SendBulkCommandString / Shutdown 等方法没有轴参数，
            # 直接传 (controller, *args) 才不会多一个 AxisRef。
            if args.name in NO_AXIS_METHODS:
                res = fn(controller, *conv)
            else:
                res = fn(controller, ar.A, *conv)
            out["return"] = str(res)
            out["ok"] = True
        except Exception as exc:
            out["error"] = "%s: %s" % (type(exc).__name__, exc)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0


def cmd_force(args):
    """力控参数读取与模式进出验证。

    默认只读；加 --enter --yes 才做一次「进力控模式 -> 读回 -> 退回位置模式」。
    全程不调用 Begin()，因此不会提交力指令、不会出力。
    """
    out = {"action": "force", "ip": args.ip, "enter": bool(args.enter)}
    with session(args.ip) as (api, ct, ar, controller, connected):
        out["connected"] = connected
        if not connected:
            out["ok"] = False
            out["error"] = connection_hint()
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        def rd(key):
            try:
                ok, r = api.SendCommandString(controller, key)
                txt = str(r).strip()
                try:
                    return int(txt)
                except ValueError:
                    return None
            except Exception:
                return None

        pos0 = rd("APos")
        out["before"] = {"APos": pos0, "AMotorOn": rd("AMotorOn"),
                         "AControlMode": rd("AControlMode")}
        out["params"] = {k: rd(k) for k in FORCE_KEYS}

        if not args.enter:
            out["ok"] = True
            out["note"] = ("只读完成。力控增益出厂全为 0（ForceGain/Ki/Kd=0），"
                           "进入力控模式前必须先设增益。加 --enter --yes 才做模式切换验证。")
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        if not args.yes:
            out["ok"] = True
            out["executed"] = False
            out["note"] = "预检：模式切换验证会实际切一次力控模式。加 --yes 才执行。"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        def call(name):
            try:
                return {"call": name, "return": str(getattr(api, name)(controller, ar.A))}
            except Exception as exc:
                return {"call": name, "error": "%s: %s" % (type(exc).__name__, exc)}

        saved_maxvel = None
        if args.enable:
            saved_maxvel = rd("AMaxVel")
            if saved_maxvel and saved_maxvel > FORCE_TEST_MAXVEL:
                action(api, controller, "AMaxVel=%d" % FORCE_TEST_MAXVEL)
            action(api, controller, "AMotorOn=1")
            time.sleep(0.4)
            out["enabled"] = True
            out["saved_maxvel"] = saved_maxvel
            out["pos_before_enable"] = rd("APos")

        out["call_enter"] = call("GoToForceMode")
        time.sleep(0.3)
        out["after_enter"] = {k: rd(k) for k in ("AControlMode", "AForce", "AForceRef",
                                                 "AForceErr", "APos", "AMotorCurr")}
        pos_in = out["after_enter"].get("APos")
        guarded = (pos0 is not None and pos_in is not None
                   and abs(pos_in - pos0) > FORCE_GUARD_COUNTS)
        out["guard_tripped"] = guarded

        out["call_exit"] = call("GoToPosMode")
        time.sleep(0.2)
        if args.enable:
            action(api, controller, "AMotorOn=0")
            if saved_maxvel:
                action(api, controller, "AMaxVel=%d" % saved_maxvel)
            time.sleep(0.2)
        out["after_exit"] = {k: rd(k) for k in ("AControlMode", "AForce", "APos",
                                                "AMotorOn", "AConFlt", "AMaxVel")}
        pos_end = out["after_exit"].get("APos")
        out["pos_delta"] = (pos_end - pos0) if (pos_end is not None and pos0 is not None) else None
        out["ok"] = (not guarded and out["after_exit"].get("AConFlt") == 0
                     and (out["pos_delta"] is None
                          or abs(out["pos_delta"]) <= FORCE_GUARD_COUNTS))
        if guarded:
            out["error"] = ("进力控模式后位移超过 %d counts，已立即退回位置模式"
                            % FORCE_GUARD_COUNTS)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 4


def build_parser():
    p = argparse.ArgumentParser(description="AGD200 官方 API 桥（只读 + 受控写）")
    p.add_argument("--ip", default=DEFAULT_IP, help="控制器 IP，默认 172.1.1.101")
    sub = p.add_subparsers(dest="action", required=True)

    sub.add_parser("selftest", help="只加载 DLL，不碰控制器").set_defaults(func=cmd_selftest)
    sub.add_parser("status", help="读一组只读状态").set_defaults(func=cmd_status)

    r = sub.add_parser("read", help="读单个只读关键字")
    r.add_argument("keyword")
    r.set_defaults(func=cmd_read)

    pr = sub.add_parser("probe", help="一次连接批量试多个只读关键字")
    pr.add_argument("keywords", nargs="+")
    pr.set_defaults(func=cmd_probe)

    for name, func, helptext in (
        ("arm", cmd_arm, "使能 A 轴（默认 dry-run）"),
        ("disarm", cmd_disarm, "下使能 A 轴（默认 dry-run）"),
        ("save", cmd_save, "存闪存（默认 dry-run）"),
    ):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--yes", action="store_true", help="确认真正下发")
        if name == "save":
            s.add_argument("--keyword", nargs="+", metavar="CMD",
                           help="自定义候选命令，按顺序试，默认 ASave / Save / ASave=1 / SaveParams")
        s.set_defaults(func=func)

    st = sub.add_parser("set", help="批量写白名单参数（限位/速度/电流），默认 dry-run")
    st.add_argument("assignments", nargs="+", metavar="KEY=VALUE",
                    help="可写：%s" % ", ".join(sorted(SET_WHITELIST)))
    st.add_argument("--yes", action="store_true", help="确认真正下发")
    st.set_defaults(func=cmd_set)

    f = sub.add_parser("fault", help="读故障码与错误日志（--clear --yes 清故障）")
    f.add_argument("--clear", action="store_true", help="请求清除故障")
    f.add_argument("--yes", action="store_true", help="确认真正下发")
    f.set_defaults(func=cmd_fault)

    ap = sub.add_parser("api", help="通用调用任意 API 方法（轴固定为 A）")
    ap.add_argument("name", help="方法名，如 GoToForceMode / Begin")
    ap.add_argument("args", nargs="*", help="位置参数，能转 int 就转 int")
    ap.set_defaults(func=cmd_api)

    hd = sub.add_parser("homingdef", help="查看回零序列（--restore --yes 还原为已知可用序列）")
    hd.add_argument("--restore", action="store_true", help="写回 9 步标准序列")
    hd.add_argument("--yes", action="store_true", help="确认真正下发")
    hd.set_defaults(func=cmd_homingdef)

    for name in ("homing", "home"):
        h = sub.add_parser(name, help="回零（自动放宽→触发→轮询→恢复限位，默认 dry-run）")
        h.add_argument("--yes", action="store_true", help="确认真正下发（电机会撞一次机械端）")
        h.add_argument("--timeout", type=float, default=60.0, help="整体超时秒数，默认 60")
        h.add_argument("--wide-limit", type=int, default=HOMING_WIDE_LIMIT,
                       help="回零期间临时软限位，默认 %d" % HOMING_WIDE_LIMIT)
        h.add_argument("--no-restore", action="store_true", help="成功后不恢复原限位")
        h.add_argument("--keep-enabled", action="store_true", help="成功后保持伺服使能（默认会禁能）")
        h.add_argument("--rev", type=int, default=None, help="成功后反向限位改为该值")
        h.add_argument("--fwd", type=int, default=None, help="成功后正向限位改为该值")
        h.set_defaults(func=cmd_homing)

    jr = sub.add_parser("jograw", help="直接 Jog/Stop，无安全检查（供闭环高频调用）")
    jr.add_argument("speed", type=int, help="速度 counts/s，正=位置增大；0=停止")
    jr.set_defaults(func=cmd_jograw)

    j = sub.add_parser("jog", help="点动 A 轴（默认 dry-run）")
    j.add_argument("velocity", type=int, help="带符号速度，counts/s")
    j.add_argument("--ms", type=int, default=SAFE_LIMITS["default_jog_ms"],
                   help="持续时间 ms，上限 %d" % SAFE_LIMITS["max_jog_ms"])
    j.add_argument("--yes", action="store_true", help="确认真正下发")
    j.set_defaults(func=cmd_jog)

    m = sub.add_parser("move", help="A 轴绝对定位（默认 dry-run）")
    m.add_argument("position", type=int, help="目标位置，counts")
    m.add_argument("--speed", type=int, default=5000, help="速度 counts/s")
    m.add_argument("--yes", action="store_true", help="确认真正下发")
    m.set_defaults(func=cmd_move)

    lg = sub.add_parser("log", help="静止多通道记录（测基线噪声与漂移）")
    lg.add_argument("--seconds", type=float, default=5.0, help="记录时长，默认 5 s")
    lg.add_argument("--hz", type=float, default=200.0, help="采样率，0 = 不限速（读多快算多快）")
    lg.add_argument("--csv", default=None, help="CSV 输出路径，默认 data/log_<时间戳>.csv")
    lg.set_defaults(func=cmd_log)

    sc = sub.add_parser("scan", help="恒速往返扫描并记录（默认 dry-run）")
    sc.add_argument("--from", dest="start", type=int, required=True, help="起点 counts")
    sc.add_argument("--to", dest="end", type=int, required=True, help="终点 counts")
    sc.add_argument("--speed", type=int, default=5000, help="扫描速度 counts/s")
    sc.add_argument("--passes", type=int, default=1, help="往返次数 1~20")
    sc.add_argument("--hz", type=float, default=200.0, help="采样率，0 = 不限速（读多快算多快）")
    sc.add_argument("--csv", default=None, help="CSV 输出路径，默认 data/scan_<时间戳>.csv")
    sc.add_argument("--arm", action="store_true", help="未使能时自动使能")
    sc.add_argument("--yes", action="store_true", help="确认真正下发")
    sc.set_defaults(func=cmd_scan)

    fc = sub.add_parser("force", help="力控参数读取（--enter --yes 做模式进出验证）")
    fc.add_argument("--enter", action="store_true", help="做一次 GoToForceMode -> GoToPosMode")
    fc.add_argument("--enable", action="store_true",
                    help="先使能电机（期间把 MaxVel 压到 %d，结束后恢复）" % FORCE_TEST_MAXVEL)
    fc.add_argument("--yes", action="store_true", help="确认真正切换模式")
    fc.set_defaults(func=cmd_force)

    sh = sub.add_parser("shell", help="常驻会话：同一连接内连续执行多条命令")
    sh.add_argument("--port", type=int, default=0,
                    help="改为监听 127.0.0.1:该端口，从 TCP 收命令")
    sh.set_defaults(func=cmd_shell)

    return p


def main():
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except Exception as exc:
        import traceback
        print(json.dumps({"ok": False, "error": str(exc),
                          "trace": traceback.format_exc()[-1200:]},
                         ensure_ascii=False, indent=2))
        return 2


def cmd_shell(args):
    """常驻会话：在同一条连接里连续执行多条命令。

    背景：AGD200 只保留一个 TCP 客户端会话，且断开后约 150 s 才接受下一个。
    反复起进程会被这 150 s 卡死，所以调试时用本模式复用同一条连接。

    --port N：改为监听 127.0.0.1:N，从 TCP 收命令、回传输出。
    这样后台常驻一条连接，既不付 150 s 的代价，也不用依赖终端输入。
    """
    parser = build_parser()
    if getattr(args, "port", None):
        return _shell_tcp(args, parser)
    with session(args.ip) as (api, ct, ar, controller, connected):
        if not connected:
            print(json.dumps({"ok": False, "error": connection_hint()},
                             ensure_ascii=False, indent=2))
            return 1
        print("已连接 %s（会话复用中，直接输入子命令；exit 退出）" % args.ip)
        while True:
            try:
                line = input("agito> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue
            if line in ("exit", "quit", "q"):
                break
            try:
                sub = parser.parse_args(shlex.split(line))
            except SystemExit:
                continue
            if not hasattr(sub, "func"):
                print("未知命令")
                continue
            try:
                sub.func(sub)
            except Exception as exc:
                print(json.dumps({"ok": False, "error": str(exc)},
                                 ensure_ascii=False, indent=2))
    return 0


def _shell_tcp(args, parser):
    """shell 的 TCP 模式：监听本地端口，逐条执行收到的命令并回传输出。"""
    import socket
    from io import StringIO

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", int(args.port)))
    srv.listen(4)
    srv.settimeout(1.0)
    print("shell 监听 127.0.0.1:%d，正在连接 %s …" % (args.port, args.ip), flush=True)

    with session(args.ip) as (api, ct, ar, controller, connected):
        if not connected:
            print(json.dumps({"ok": False, "error": connection_hint()},
                             ensure_ascii=False, indent=2), flush=True)
            srv.close()
            return 1
        print("已连接 %s，等待指令（发送 'close' 结束）" % args.ip, flush=True)
        while True:
            try:
                conn, _addr = srv.accept()
            except socket.timeout:
                continue
            with conn:
                conn.settimeout(60)
                buf = b""
                while True:
                    try:
                        data = conn.recv(8192)
                    except socket.timeout:
                        break
                    if not data:
                        break
                    buf += data
                    while b"\n" in buf:
                        raw, buf = buf.split(b"\n", 1)
                        line = raw.decode("utf-8", "replace").strip()
                        if not line:
                            continue
                        if line in ("close", "exit", "quit"):
                            conn.sendall(b'{"ok":true,"bye":true}\n')
                            conn.close()
                            srv.close()
                            return 0
                        out = StringIO()
                        try:
                            with contextlib.redirect_stdout(out):
                                sub = parser.parse_args(shlex.split(line))
                                if hasattr(sub, "func"):
                                    sub.func(sub)
                                else:
                                    print("未知命令")
                        except SystemExit:
                            pass
                        except Exception as exc:
                            out.write(json.dumps({"ok": False, "error": str(exc)},
                                                 ensure_ascii=False) + "\n")
                        text = out.getvalue()
                        if not text.endswith("\n"):
                            text += "\n"
                        # 结束标记：客户端靠它判断一条命令的响应读完，
                        # 否则只能用「空闲超时」猜，闭环高频调用时不可靠。
                        conn.sendall(text.encode("utf-8") + b"\n__AGITO_END__\n")
    srv.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
