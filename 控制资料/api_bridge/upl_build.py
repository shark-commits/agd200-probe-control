"""用 PCSuite 自带的 AAComm 14.0 + UPLCompiler 直接编译，绕开 bridge 的 12.1.1。

bridge 为了连控制器把 AAComm 14.0 重定向到 12.1.1，但 UPLCompiler 的
AACommHelper.MaxProgTaskValue 会调用 AAComm.Services.MessageDataValueExtensions，
12.1.1 没有这个类型，读参数直接抛 TypeLoadException，返回值退化成 0，
于是 SetDynamicBounds 把 main 的任何范围都判非法。

用法：
  python upl_build.py                  # 编译 probe_test
  python upl_build.py --src xxx.pup2
"""
import argparse
import os
import sys
import time

from agito_bridge import connection_guard

PCSUITE = os.path.abspath(os.environ.get("AGD200_PCSUITE", r"E:\PCSuite"))
FW_VERSION = "3.0.42"        # AGD200-ET-2D02 实际固件，编译产物必须与之一致
DEFAULT_SRC = os.path.abspath(os.environ.get(
    "AGD200_SOURCE", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "07_控制器程序", "probe_test.pup2")))


def bootstrap():
    import clr  # noqa: F401
    import System
    from System.Reflection import Assembly

    try:
        clr.AddReference("System.Runtime")
    except Exception:
        pass
    try:
        from System.Runtime.Loader import AssemblyLoadContext
        has_alc = True
    except Exception:
        has_alc = False

    loaded = {}

    def resolve(ctx, name):
        if name.Name in loaded:
            return loaded[name.Name]
        p = os.path.join(PCSUITE, name.Name + ".dll")
        if os.path.exists(p):
            a = Assembly.LoadFrom(p)
            loaded[name.Name] = a
            return a
        return None

    if has_alc:
        AssemblyLoadContext.Default.Resolving += resolve
    else:
        def domain_resolve(sender, args):
            simple = args.Name.split(",")[0].strip()
            if simple in loaded:
                return loaded[simple]
            p = os.path.join(PCSUITE, simple + ".dll")
            if os.path.exists(p):
                a = Assembly.LoadFrom(p)
                loaded[simple] = a
                return a
            return None
        System.AppDomain.CurrentDomain.AssemblyResolve += domain_resolve

    for name in ("AAComm", "AACommServerCore", "AAMotion", "UPLCompiler"):
        p = os.path.join(PCSUITE, name + ".dll")
        if os.path.exists(p):
            try:
                loaded[name] = Assembly.LoadFrom(p)
            except Exception as exc:
                print("加载 %s 失败: %s" % (name, exc))
        else:
            print("跳过不存在的 %s.dll" % name)
    return System, loaded


def verify_server_listener():
    """Verify the executable owning TCP 399 before using an existing service."""
    import json
    import subprocess

    query = ("$c = @(Get-NetTCPConnection -LocalPort 399 -State Listen "
             "-ErrorAction Stop); "
             "$c | ForEach-Object { $p = Get-CimInstance Win32_Process "
             "-Filter \"ProcessId=$($_.OwningProcess)\"; "
             "[PSCustomObject]@{pid=$_.OwningProcess; path=$p.ExecutablePath} } "
             "| ConvertTo-Json -Compress")
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", query],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, check=True)
        listeners = json.loads(result.stdout)
        if isinstance(listeners, dict):
            listeners = [listeners]
        expected = os.path.normcase(os.path.realpath(os.path.join(PCSUITE, "AACommServer.exe")))
        if not listeners or any(not item.get("path") or
                                os.path.normcase(os.path.realpath(item["path"])) != expected
                                for item in listeners):
            raise RuntimeError("399 端口服务身份不匹配: %s" % listeners)
        return listeners
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("无法核实 399 端口监听进程: %s" % exc) from exc


def ensure_server():
    """AACommServer 空闲会自己退出，连接前确保它在跑。"""
    import socket
    import subprocess
    import time

    def port_open():
        s = socket.socket()
        s.settimeout(0.5)
        try:
            s.connect(("127.0.0.1", 399))
            return True
        except OSError:
            return False
        finally:
            s.close()

    if port_open():
        verify_server_listener()
        return True
    exe = os.path.join(PCSUITE, "AACommServer.exe")
    if not os.path.isfile(exe):
        return False
    subprocess.Popen([exe, "--headless"], cwd=os.path.dirname(exe),
                     creationflags=0x00000008,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        time.sleep(0.25)
        if port_open():
            verify_server_listener()
            return True
    return False


def connect(api, AA, ip, port=50000, ctrl_id=5, timeout=10.0):
    """用 14.0 的 ConnectionData 直连控制器。"""
    import System
    if not ensure_server():
        raise RuntimeError("PCSuite AACommServer 未能启动（本机 TCP 399）")
    CD = AA.GetType("AAComm.Services.ConnectionData")
    CT = AA.GetType("AAComm.Services.ChannelType")
    if CT is None:
        for t in AA.GetTypes():
            if t.Name == "ChannelType" and t.IsEnum:
                CT = t
                break
    cd = System.Activator.CreateInstance(CD)
    cd.CommChannelType = System.Enum.Parse(CT, "Ethernet")
    octets = [int(x) for x in ip.split(".")]
    for i, val in enumerate(octets, start=1):
        try:
            setattr(cd, "ET_IP_%d" % i, System.Int32(val))
        except Exception as exc:
            print("  设置 ET_IP_%d 失败: %s" % (i, exc))
    try:
        cd.ET_Port = System.Int32(port)
    except Exception as exc:
        print("  设置 ET_Port 失败: %s" % exc)
    try:
        cd.ControllerType = System.Int32(ctrl_id)
    except Exception as exc:
        print("  设置 ControllerType 失败: %s" % exc)
    print("  IP 属性回读: %s" % getattr(cd, "ET_IP_Str", "?"))
    # Connect 返回 ConnectResult 枚举，非空对象恒真，必须查 IsConnected
    result = api.Connect(cd, True)
    ok = bool(api.IsConnected)
    print("  Connect 结果: %s  IsConnected=%s" % (result, ok))
    return cd, ok


def send_cmd(api, AA, text):
    """14.0 通道发一条文本命令。"""
    import System
    M = AA.GetType("AAComm.Services.AACommMessage")
    msg = System.Activator.CreateInstance(M, System.String(text))
    return str(api.SendReceive(msg).MsgReceived)


def download_program(api, AA, cupb_path):
    """把编译好的 .cupb 下载到控制器。

    DownloadUserProgram 内部是 Task.Run 异步执行，方法立即返回。
    必须等 OnProcessEnded 回调，否则随后的 Disconnect 会把传输掐断。
    """
    import System
    import time

    try:
        send_cmd(api, AA, "AProgHalt[1]")
        time.sleep(0.6)
        # PTPKeepMoving=1 会让规划器永远处于"运动中"，下载指令会被 ERR 21 拒绝。
        # 必须先关掉，让轴真正停下。
        send_cmd(api, AA, "APTPKeepMoving=0")
        time.sleep(0.3)
        send_cmd(api, AA, "AAbsTrgt=APos")
        time.sleep(0.8)
        send_cmd(api, AA, "AStop")
        time.sleep(0.8)
        # 电机使能时下载会被 ERR 22 拒绝，必须失能。
        # 无抱闸，失能前动子必须在最下方，否则会自由掉落。
        pos = send_cmd(api, AA, "APos")
        try:
            pos_val = int(float(pos))
        except (TypeError, ValueError):
            pos_val = 0
        if abs(pos_val) > 200:
            print("  动子在 %d（不在底部），失能会掉落，拒绝下载。"
                  "请先把动子退到最下方。" % pos_val)
            return False
        send_cmd(api, AA, "AMotorOn=0")
        time.sleep(0.8)
    except Exception:
        pass

    DL = AA.GetType("AAComm.Extensions.AACommDownloadUP")
    dl = System.Activator.CreateInstance(DL)

    done = {"flag": False, "msg": ""}

    def _on_end(m):
        done["flag"] = True
        done["msg"] = str(m)

    try:
        dl.OnProcessEnded = System.Action[System.String](_on_end)
    except Exception as exc:
        print("  挂结束回调失败: %s" % exc)

    dl.DownloadUserProgram(api, System.String(cupb_path))

    for _ in range(160):
        if done["flag"]:
            print("  下载结束回调: %s" % done["msg"])
            return True
        time.sleep(0.25)
    print("  下载等待超时（40 s 未收到结束回调）")
    return False


def start_program(api, AA=None):
    """启动主程序（任务 1），返回控制器应答。"""
    if AA is not None:
        return send_cmd(api, AA, "AProgRun[1],1")
    return api.SendCommandString("AProgRun[1],1")


@connection_guard()
def build(src_path, ip="172.1.1.101", do_download=False, do_start=False, offline=False):
    if offline and (do_download or do_start):
        return False, "离线编译不能下载或启动"
    System, loaded = bootstrap()
    BF = System.Reflection.BindingFlags
    AA = loaded["AAComm"]
    up = loaded["UPLCompiler"]

    CommAPIT = AA.GetType("AAComm.CommAPI")
    H = up.GetType("UPLCompiler.AACommHelper")
    Args = up.GetType("UPLCompiler.UplRunnerArgs")
    Runner = up.GetType("UPLCompiler.UplRunner")
    mi = Runner.GetMethod("PreprocessAndCompile", BF.Public | BF.Static)

    src_path = os.path.abspath(src_path)
    proj_dir = os.path.dirname(src_path)
    out_path = os.path.splitext(src_path)[0] + ".cupb"

    api = System.Activator.CreateInstance(CommAPIT)
    try:
        if offline:
            print("离线编译，使用本地 AGD200 关键字表，目标固件", FW_VERSION)
        else:
            _, ok = connect(api, AA, ip)
            print("连接控制器:", ok)
            if not ok:
                return False, "连接失败"

        ALLF = BF.Public | BF.NonPublic | BF.Static

        def set_static(name, value):
            p = H.GetProperty(name, ALLF)
            s = p.GetSetMethod(True) if p else None
            if s is None:
                raise RuntimeError("AACommHelper.%s 没有 setter" % name)
            s.Invoke(None, System.Array[System.Object]([value]))

        set_static("ApiSource", System.Func[CommAPIT](lambda: api))

        Ctr = AA.GetType("AAComm.Services.ControllerMessagesContainer")
        container = System.Activator.CreateInstance(Ctr)
        about = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "_about", "5", "1.4.0", "ControllerMessagesList.xml")
        msg = container.InitContainerFromFile(System.String(about))
        print("关键字表加载: %s  助记符 %d 个" % (msg, len(container.AllMnemonics)))
        set_static("ContainerSource", System.Func[Ctr](lambda: container))
        for cap in ("MaxProgTaskValue", "MaxProgFuncCallVal", "NumOfAxes"):
            try:
                p = H.GetProperty(cap, ALLF)
                g = p.GetGetMethod(True) if p else None
                print("%s = %s" % (cap, g.Invoke(None, None) if g else "<无 getter>"))
            except Exception as exc:
                inner = getattr(exc, "InnerException", None) or exc
                print("%s 读取失败: %s" % (cap, type(inner).__name__))

        a = System.Activator.CreateInstance(Args)
        a.ProjectPath = proj_dir
        fl = System.Collections.Generic.List[System.String]()
        fl.Add(src_path)
        consts = os.path.join(proj_dir, "uphGeneralConstants.puh2")
        if os.path.exists(consts):
            fl.Add(consts)
        a.ProjectFiles = fl
        a.CupFileName = src_path
        a.CupbFileName = out_path

        res = mi.Invoke(None, System.Array[System.Object]([a]))
        print("编译成功 size=%s checksum=%s" % (res.BinOutputSize, res.BinChecksum))
        print("tasks:", [str(x) for x in res.Tasks])
        warns = [str(x) for x in res.Warnings]
        if warns:
            print("warnings:", warns)

        # WriteLowLevelFiles 才能写出带正确文件头的 .cupb（比裸二进制多 40 字节）。
        # BuildBinaryLowLevelCode 有字典重复键 bug，不要用。
        # fwVersion 必须与控制器实际固件一致，否则下载被拒
        # （AGD200-ET-2D02 实测 FW v3.0.42）。
        cup_path = os.path.splitext(out_path)[0] + ".cup"
        mw = res.GetType().GetMethod(
            "WriteLowLevelFiles",
            BF.Public | BF.NonPublic | BF.Instance)
        mw.Invoke(res, System.Array[System.Object]([
            System.String(cup_path), System.String(out_path),
            System.String(FW_VERSION)]))
        if not os.path.exists(out_path):
            raise RuntimeError("cupb 未生成: %s" % out_path)
        print("cupb 已写出: %d 字节" % os.path.getsize(out_path))

        if do_download:
            download_program(api, AA, out_path)
            print("已下载到控制器:", out_path)
        if do_start:
            try:
                r = start_program(api, AA)
                print("启动程序:", r)
            except Exception as exc:
                print("启动失败:", exc)
        return True, res
    except Exception as e:
        inner = getattr(e, "InnerException", None) or e
        desc = ""
        try:
            p = inner.GetType().GetProperty(
                "Description", BF.Public | BF.NonPublic | BF.Instance)
            if p:
                desc = p.GetValue(inner)
        except Exception:
            pass
        tb = ""
        try:
            tb = str(inner.StackTrace or "")
        except Exception:
            pass
        msg = desc or str(inner)
        if tb:
            msg = msg + " | 堆栈: " + tb.replace("\n", " << ")[:700]
        return False, msg
    finally:
        try:
            api.Disconnect()
        except Exception:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=DEFAULT_SRC)
    ap.add_argument("--ip", default=os.environ.get("AGD200_IP", "172.1.1.101"))
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--start", action="store_true")
    ap.add_argument("--offline", action="store_true", help="使用本地关键字表离线编译")
    args = ap.parse_args(argv)
    ok, info = build(args.src, args.ip, args.download, args.start, args.offline)
    print("结果:", "OK" if ok else "FAIL", "" if ok else info)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
