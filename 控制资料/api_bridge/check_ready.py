"""跑脚本前的一键冲突检查：面板是否占用控制器会话 / 14.0 直连是否可用。

用法：
    python check_ready.py

退出码 0 = 可以跑脚本，1 = 有冲突，先处理再跑。
检查面板进程和本机服务端口，使用正式会话读一个 GenData 参数。
"""
import os
import socket
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PANEL_PROCS = ("AGD200Panel.exe", "AGD200Backend.exe")


def panel_processes():
    try:
        out = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            stderr=subprocess.DEVNULL, text=True, errors="replace")
    except Exception as exc:
        return None, "tasklist 失败: %s" % exc
    hits = []
    for line in out.splitlines():
        name = line.split('","')[0].strip('"').lower()
        if any(p.lower() == name for p in PANEL_PROCS):
            hits.append(line.split('","')[0].strip('"'))
    return (hits or []), None


def port_open(port, host="127.0.0.1", timeout=0.5):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def main():
    problems = []

    hits, err = panel_processes()
    if err:
        problems.append(err)
    elif hits:
        problems.append("面板进程还在: %s — 关掉面板再跑脚本" % ", ".join(hits))

    if port_open(399):
        try:
            from upl_build import verify_server_listener
            listeners = verify_server_listener()
            print("[OK] 399 服务: %s" % listeners)
        except Exception as exc:
            problems.append("399 服务核验失败: %s" % exc)
    else:
        print("[OK] 399 端口空闲，14.0 服务会按需自启。")

    if not problems:
        try:
            from agd_link import Link
            with Link() as link:
                val = link.rd("AGenData[1]")
            if "ERR" in val.upper() or not val.strip():
                problems.append("直连读参数返回异常: %r" % val)
            else:
                print("[OK] 14.0 直连读 AGenData[1] = %s" % val.strip())
        except Exception as exc:
            problems.append("14.0 直连失败: %s" % exc)

    if problems:
        print("\n[冲突] 先处理：")
        for p in problems:
            print("  - " + p)
        return 1
    print("\n[就绪] 没有冲突，可以跑脚本。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
