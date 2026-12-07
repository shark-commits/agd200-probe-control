# -*- coding: utf-8 -*-
"""向常驻 shell（127.0.0.1:9123）发送一条子命令并取回输出。

用法： python send_cmd.py status
       python send_cmd.py api GoToForceMode
       python send_cmd.py read AMotorOn
"""
import socket
import sys

PORT = 9123


def send(cmd, port=PORT, idle=0.8, total=60.0):
    s = socket.create_connection(("127.0.0.1", port), timeout=15)
    s.settimeout(idle)
    s.sendall((cmd + "\n").encode("utf-8"))
    buf = b""
    start = __import__("time").time()
    while True:
        try:
            d = s.recv(65536)
            if not d:
                break
            buf += d
        except socket.timeout:
            break
        if __import__("time").time() - start > total:
            break
    s.close()
    return buf.decode("utf-8", "replace")


if __name__ == "__main__":
    print(send(" ".join(sys.argv[1:])))
