# 控制资料

控制器手册、工具脚本、程序源码。按"查手册 / 跑脚本 / 看源码"三类。

## 体积构成（47 MB）

| 项 | 占比 | 说明 |
|---|---|---|
| `UPL语言参考/` | 21 MB | 1883 个 md，中英各半，查关键字 `ok_in_motion` 的唯一依据 |
| 手册 PDF ×5 | 16 MB | AGD200 / AAmotion / PCSuite 中英文 / CMCU 协议 |
| `api_bridge/` | 4.7 MB | 10 个常用脚本 + `_about/` 关键字表（2.4 MB，编译必需） |
| `motor_panel/` | 3 MB | 只有源码（`host/` 的 C# 与 `*.spec`），打包产物已清 |
| 其余 | <2 MB | `controller*` 三个副本、`force_loop`、`ccmu06a`、参数文件 |

**AGD200 控制面板已安装**，位置 `C:\Users\贾毅然\AppData\Local\Programs\AGD200Panel\`（47 MB，
含 AGD200Backend 与 AGD200Panel 两套运行时）。`dist` 已归档。重建时除 `motor_panel/*.spec`、`host/` 源码与构建环境外，
还需恢复或提供配套的厂商 DLL / AACommServer：原 `controller/bin/Debug/net10.0-windows/` 已归档，
不能假设它仍在原位置；安装版自带的 12.1.1 与 14.0 工具链不能混用。

已移到 `../_归档/` 的内容：`控制资料_编译产物_20261206/`（bin/obj/__pycache__、重复的 `yacctab.py`、
两份备份打包）、`motor_panel_dist_已安装_20261206/`（41 MB 打包产物）。需要腾空间时可直接删。

## 手册与速查

| 文件 | 用途 |
|---|---|
| `AGD200 产品手册-Rev.2.3-V1.pdf` | 硬件规格、接口、保护 |
| `Agito-AAmotion用户编程手册-v1.1.0(1).pdf` | 运动 API（**不含下载协议**） |
| `中文版PCSuite-UM_3.0-CN.pdf`、`PCSuite_UM3.0_文本版.md` | PCSuite 图形界面操作 |
| `PCSuite_操作索引.md` | 界面上哪个功能在哪，快速定位 |
| `力控API速查表.md` | 力控相关 API 一览 |
| `力控章节摘录_文本版.md` | 手册力控章节的纯文本摘录 |
| `UPL语言参考/` | 关键字逐条文档，含 `ok_in_motion` 属性（**判断运动中可用性的权威依据**） |
| `控制器参数1.par` | 控制器参数导出文件 |

## 工具脚本

| 目录/文件 | 用途 |
|---|---|
| `api_bridge/` | **主力工具集**，详见 `api_bridge/README.md` |
| `ccmu06a/` | CMCU-06A 应变模块采集实验（串口读写、噪声 vs 采样率） |
| `gen_modbus_cmd.py` | 生成 CMCU 系列 Modbus 写寄存器指令（含 CRC16） |
| `motor_panel/` | AGD200 控制面板（PyInstaller 打包） |

## 程序源码

| 目录 | 说明 |
|---|---|
| `force_loop/` | **电脑端恒力闭环**，`force_control.py` 为主程序，控制律参考价值高 |
| `controller/` | 学长原版上位机（**勿动**） |
| `controller_agd200/` | 上者的 AGD200 适配副本 |
| `controller_v2/` | 自写力控骨架（C#），含 `force_control_config.json` |

控制器内的 UPL 主程序在 `../07_控制器程序/probe_test.pup2`，不在本目录。

## 各条路线的结论（避免重复走）

| 路线 | 结论 |
|---|---|
| 控制器内置力控（`GoToForceMode`） | **不可行**。能进模式、力反馈读得到，但不下发动作，增益加大只放大噪声 |
| 电流模式开环（`GoToCurrMode`） | **不可行**。1 mA 对应约 59 mV 力变化，而目标只有 50 mV，分辨率不够 |
| 电脑端位置环（`force_loop/`） | 可行，8.3 ms 周期，带内率 85.6% |
| 控制器内位置环（`07_控制器程序/`） | 22:00 原始记录保持段约 4.67 ms 周期，带内率 61.1%，保持约 6.3 秒后进入保护。v5 候选版等待台架验证 |

## ⚠️ 面板与脚本不能同时用

安装版控制面板自带 `AACommServer 12.1.1`（在 `AGD200Panel\controller\bin\Debug\net10.0-windows\`），
而 `api_bridge/` 的 `agd_link.py`、`upl_build.py` 走的是 PCSuite 的 `14.0`。两者协议不兼容，
且控制器只接受一个会话：

| 状态 | 后果 |
|---|---|
| 面板开着 | 12.1.1 服务占住 399 端口，14.0 客户端报 `AACommServerNotRunning` |
| 脚本跑着 | 面板点"连接"会抢走会话，脚本随即报错 |
| 强行混用 | 控制器 50000 端口持续超时（ping 通、TCP 不响应），**只能断电恢复** |

**规则：开面板时不跑脚本，跑脚本时先把面板关掉**。关闭面板后仍应检查 399 端口上的服务是否已退出或为目标版本；
面板可能复用先前已运行的 AACommServer，这种情况下关面板不一定会关闭该服务。
另注意控制器本身也只允许一个 TCP 会话，面板与脚本都一样。

切换到 14.0 工具链前，在 `api_bridge/` 下运行 `python check_ready.py`。退出码 `0`（`[就绪]`）表示本次检查通过，退出码 `1` 时按 `[冲突]` 段处理。399 端口的 `[提示]` 单独出现时不能判断服务版本。详见 [一键冲突检查](api_bridge/README.md#一键冲突检查)。
