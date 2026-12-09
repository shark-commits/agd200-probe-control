# api_bridge 工具脚本

控制器的 Python 工具集。顶层只放常用脚本，一次性实验全部归档。

## 常用脚本

| 脚本 | 用途 | 典型用法 |
|---|---|---|
| `check_ready.py` | 检查面板冲突及 14.0 会话是否可用 | `python check_ready.py` |
| `agd_link.py` | **14.0 直连读写**，最底层 | `with Link() as L: L.rd("APos")` |
| `upl_build.py` | 编译与下载 | `python upl_build.py --offline` 或 `python upl_build.py --download` |
| `probe_record.py` | **测试数据记录**（CSV + PNG） | `python probe_record.py --name 名字 --seconds 60` |
| `probe_run.py` | 状态查询与旧试验入口 | `python probe_run.py --status` |
| `probe_hold_test.py` | 静止工件保持验证，写入 CSV、PNG 和回读参数 JSON | `python probe_hold_test.py --help` |
| `probe_contact_hold.py` | 电脑端恒力闭环，5 ms 轮询 | `python probe_contact_hold.py run` |
| `agito_bridge.py` | 12.1.1 桥（旧通道），被 probe_contact_hold 依赖 | `with b.session(ip) as (api, ct, ar, c, ok)` |
| `send_cmd.py` | 发单条命令并打印应答 | `python send_cmd.py "APos"` |
| `probe_calibrate_limits.py` | 软限位标定 | — |
| `test_agito_connection.py` | 连接测试 | — |
| `probe_live_view.html` | 实时监视页，配 probe_contact_hold 的 8081 端口 | 浏览器打开 |

`yacctab.py` 是 ply 生成的解析表，`agito_bridge.py` 依赖它，不要删。

## 依赖与数据

| 路径 | 说明 |
|---|---|
| `_about/5/1.4.0/ControllerMessagesList.xml` | **关键字表，upl_build 必需，勿动**（572 个助记符） |
| `data/` | 早期采集数据，agito_bridge 的默认输出目录 |
| `controller_prog/` | 控制器程序历史备份（probe_ctrl / probe_bench / probe_test_src） |

## 归档

| 目录 | 内容 |
|---|---|
| `_归档_实验脚本/` | 24 个一次性验证：电流模式（`probe_curr_*`）、控制器内置力控（`probe_force_*`）、三相采集、手摇、示波器、PCsuite GUI 驱动 |
| `_归档_编译尝试/` | 早期绕过 IDE 直接调的尝试（`upl_compile` / `upl_probe_args` / `upl_run`），已被 `upl_build` 取代；`upl_syntax_check.py` 的 lexer 会误报注释里的英文句号，不要再用，编译器本身才是权威 |
| `_归档_临时调试/` | 调试用一次性脚本 |
| `_归档_历史备份/` | probe_contact_hold 的 8 个历史版本、`_诊断_1046_20261124` |

## ⚠️ 两个通道不能混用

| | 14.0 | 12.1.1 |
|---|---|---|
| 脚本 | `agd_link.py`、`upl_build.py` | `agito_bridge.py` |
| 服务 | `E:\PCSuite\AACommServer.exe --headless` | api_bridge 自带 |
| 能做什么 | 编译、下载、读写 | 只能读写 |
| 版本判定 | `AAComm.CommAPI.IsConnected` | `session()` 返回 ok |

**两者协议不兼容。** 混用、或在传输未完成时强杀服务，会让控制器 50000 端口持续超时
（ping 通、TCP 不响应），只能**断电重启**恢复。

## 一键冲突检查

关闭面板后，从本目录运行：

```powershell
python check_ready.py
```

脚本检查面板及后端进程，提示本机 TCP 399 的监听情况，然后用 14.0 工具链建立正式会话，只读验证 `AGenData[1]` 并断开。这一步可能按需启动本机 14.0 通讯服务。新版连接同时持有旧项目锁和机器级锁，旧版工具及 UPL 编译流程使用旧项目锁。独立 PCSuite、其他电脑及未接入锁的程序仍需人工核对。

- 退出码 `0`、输出 `[就绪]`，表示本次检查通过，可以运行 14.0 脚本。
- 退出码 `1`、输出 `[冲突]`，按该段提示排查。单独的 `[提示] 399 端口有人监听` 无法区分 14.0 服务和面板的 12.1.1 服务，以后续会话验证和退出码为准。


## 下载程序的四个前置条件

缺一个就静默失败，`upl_build.py` 会自动处理前三条，第四条需要人工确认动子在底部。

1. `api.IsConnected` 为真（`Connect()` 返回的是枚举，`bool()` 恒为真，必须查 `IsConnected`）
2. 14.0 的 `AACommServer` 在运行（空闲会自己退出）
3. 固件版本参数写 `v3.0.42`（控制器实际固件，不是 about 目录里的 1.4.0）
4. 电机失能 + `PTPKeepMoving=0`（否则 ERR 22 / ERR 21）

**音圈电机无抱闸**，下载会复位控制器并失能，动子会下落。下载前必须确认动子已在最下方。

## 下载复位后的启动

下载会复位规划器到停止态。此后即使 `MotionMode=1`、`PTPKeepMoving=1`、电机使能，
**写 `AAbsTrgt` 也不会动，必须发一次 `ABegin`**（可能返回 ERR 21，但运动照常启动）。
另外下载后 `AMotionMode` 归 0，需先失能、设 `MotionMode=1`、再使能。

## 静止工件闭环验证

`probe_hold_test.py` 要求运行 v5 用户程序、轴已使能、处于位置模式且在悬空起点停稳。传入现场确认的向下绝对位置边界 `--down-limit`（负数，单位 counts）和相对下探距离 `--travel`。默认下探速度为 200 counts/s，目标压降为 50 ± 6 mV。用 `--hold 30` 或 `--hold 60` 指定保持时长。

脚本逐项记录参数回读、确认 UPL 循环计数增长，每次都在当前起点执行 `ABegin` 并确认规划器状态。试验结束或异常退出后执行 `AStop` 并确认停稳，随后以设置的下探速度向上返回本次下探起点；回程要求电机使能、无故障且起点处于上方。到位和停稳确认后结束，回程失败写入 JSON。采样文件中的 `inband_count` 和 `stop_reason` 来自 GenData[27] 和 [33]，同一行各字段依次读取。CSV 的 phase 区分 trial 和 return，结果 JSON 记录停止核验、回程确认、试验结束原因及保持统计。

`probe_run.py --status` 保持只读。运动试验入口复用上述流程，`--lift` 检查起点位置，抬升由现场操作完成。

## 复用配置

新版连接入口在 agd_link.py，实际实现和必要依赖位于本目录的 agd200_connection 包。需要 Windows、Python、pythonnet、配套 PCSuite 14.0 和相应运行环境。图形输出需要 matplotlib。本机已验证 Python 3.13、pythonnet 3.2.1、matplotlib 3.10.6，其他环境需自行验证。

可通过环境变量 AGD200_PCSUITE、AGD200_IP、AGD200_DATA_DIR、AGD200_SOURCE 配置 PCSuite 目录、控制器地址、数据目录及 UPL 源码。未设置时，PCSuite 默认为 E:/PCSuite，控制器地址为 172.1.1.101，数据目录和源码路径根据项目目录确定。

399 服务检查要求监听进程路径与配置的 PCSuite 下 AACommServer.exe 一致。新版桥接使用 ProgramData 中的所有权状态，首次部署需要正确初始化及权限配置。若出现 OWNERSHIP_STATE_UNINITIALIZED、访问拒绝或状态未知，应核实安装与现场会话状态。

新版连接先取得旧项目锁再取得机器级锁，确认断开后释放两者。旧版工具断连失败后的清理语义仍待验证。安装版面板、PCSuite 和其他机器未必使用这些锁。

本目录下运行 python -B -m unittest discover -s . -p test_shared_link*.py 和 python -B -m unittest discover -s . -p test_connection_diagnostics.py 可执行离线测试。python -B check_ready.py 执行只读预检，profile_reads.py 用于测量逐字段读取耗时。
