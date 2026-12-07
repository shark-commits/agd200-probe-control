using System;
using System.IO.Ports;
using System.Threading;

namespace controller
{
    /// <summary>
    /// Modbus 串口通信助手类
    /// 负责与底层变送器（如应变片放大器）进行直接的物理通信
    /// </summary>
    public class ModbusHelper : IDisposable
    {
        // ==================== 字段定义区 ====================

        // C# 内置的串口操作对象。加上 '?' 表示它可能是空的，避免新版 C# 报错
        private SerialPort? _serialPort;
        private string _portName;        // 串口号，比如 "COM10"
        private int _baudRate;           // 波特率（通信速度），比如 9600
        private bool _disposed = false;  // 标记这个类是否已经被释放销毁

        // ==================== 构造函数 ====================

        /// <summary>
        /// 当你使用 new ModbusHelper() 时会调用这里
        /// </summary>
        /// <param name="portName">默认使用 COM10</param>
        /// <param name="baudRate">默认通信速度 9600</param>
        public ModbusHelper(string portName = "COM12", int baudRate = 9600)
        {
            _portName = portName;
            _baudRate = baudRate;
        }

        /// <summary>
        /// 快速查看当前串口是否处于连接并打开的状态
        /// </summary>
        public bool IsConnected => _serialPort != null && _serialPort.IsOpen;

        // ==================== 连接与断开 ====================

        /// <summary>
        /// 打开串口并建立连接
        /// </summary>
        public bool Open()
        {
            try
            {
                // 如果当前已经有一个打开的串口，先把它关掉，防止端口被占用冲突
                if (_serialPort != null && _serialPort.IsOpen) _serialPort.Close();

                // 初始化串口参数：无校验位(Parity.None)，8个数据位，1个停止位 (标准 8N1 格式)
                _serialPort = new SerialPort(_portName, _baudRate, Parity.None, 8, StopBits.One);

                // 设置读写超时时间为 2 秒，防止程序因为等不到数据而永久卡死
                _serialPort.ReadTimeout = 2000;
                _serialPort.WriteTimeout = 2000;

                _serialPort.Open(); // 正式打开串口
                return true;
            }
            catch
            {
                // 如果 COM 口不存在或被其他软件（如串口助手）占用，就会跑到这里返回失败
                return false;
            }
        }

        /// <summary>
        /// 安全地关闭串口连接
        /// </summary>
        public void Close()
        {
            if (_serialPort != null && _serialPort.IsOpen)
            {
                _serialPort.Close();   // 关闭通信
                _serialPort.Dispose(); // 释放系统底层占用的硬件资源
                _serialPort = null;    // 将对象彻底清空
            }
        }

        // ==================== 核心数据交互 ====================

        /// <summary>
        /// 向变送器发送指令，并读取返回的应变数值
        /// </summary>
        public double? ReadValue()
        {
            // 如果连串口都没打开，直接返回空值
            if (!IsConnected) return null;

            try
            {
                // 1. 准备要发送的指令 (Modbus RTU 协议)
                // 解释："01(设备号) 03(读寄存器) 00 00(起始地址) 00 02(读两个字) C4 0B(CRC校验码)"
                byte[] command = HexStringToBytes("01 03 00 00 00 02 C4 0B");

                // 双重保险：再次确认串口存在且打开
                if (_serialPort == null || !_serialPort.IsOpen) return null;

                // 2. 发送指令
                _serialPort.Write(command, 0, command.Length);

                // 3. 等待设备响应 (非常关键)
                // 变送器收到指令、处理、再把数据顺着电线发回来，是需要物理时间的。睡 50ms 等待数据传完。
                Thread.Sleep(50);

                // 4. 多线程安全防线
                // 睡醒之后，再次确认 _serialPort 没被你点击“关闭窗口”时瞬间杀掉，且缓存里有数据
                if (_serialPort == null || !_serialPort.IsOpen || _serialPort.BytesToRead == 0)
                    return null;

                // 5. 将缓存里的数据全部读出来，装进 response 数组里
                byte[] response = new byte[_serialPort.BytesToRead];
                _serialPort.Read(response, 0, response.Length);

                // 6. 数据校验
                // 标准的返回数据应该是: 01 03 04(代表有4个字节的数据) XX XX XX XX + 2字节CRC，总共至少 7 个字节
                // 如果不够 7 个字节，说明丢包了，直接抛弃本次数据
                if (response == null || response.Length < 7) return null;

                // 7. 拼接字节并换算成真实数值 (根据你变送器手册的协议)
                // 第 3 和 4 索引的字节拼成低 16 位
                ushort lowWord = (ushort)((response[3] << 8) | response[4]);
                // 第 5 和 6 索引的字节拼成高 16 位
                ushort highWord = (ushort)((response[5] << 8) | response[6]);

                // 把高低位合并成一个 32 位的整数，最后除以 10 得到带小数点的真实值
                return ((highWord << 16) | lowWord) / 10.0;
            }
            catch
            {
                // 遇到任何突发情况（比如运行中突然拔掉串口线），直接拦截错误，防止整个软件崩溃
                return null;
            }
        }

        public double? ClearPi()
        {
            // 如果连串口都没打开，直接返回空值
            if (!IsConnected) return null;

            try
            {
                // 1. 准备要发送的指令 (Modbus RTU 协议)
                byte[] command = HexStringToBytes("01 06 00 15 00 01 59 CE");

                // 双重保险：再次确认串口存在且打开
                if (_serialPort == null || !_serialPort.IsOpen) return null;

                // 2. 发送指令
                _serialPort.Write(command, 0, command.Length);

                // 3. 等待设备响应 (非常关键)
                // 变送器收到指令、处理、再把数据顺着电线发回来，是需要物理时间的。睡 50ms 等待数据传完。
                Thread.Sleep(50);

                // 4. 多线程安全防线
                // 睡醒之后，再次确认 _serialPort 没被你点击“关闭窗口”时瞬间杀掉，且缓存里有数据
                if (_serialPort == null || !_serialPort.IsOpen || _serialPort.BytesToRead == 0)
                    return null;

                
                return null;
            }
            catch
            {
                // 遇到任何突发情况（比如运行中突然拔掉串口线），直接拦截错误，防止整个软件崩溃
                return null;
            }
        }
        // ==================== 工具函数 ====================

        /// <summary>
        /// 把人类看的 "01 03 00..." 字符串，转换成机器懂的 byte[] 字节数组
        /// </summary>
        private byte[] HexStringToBytes(string hexString)
        {
            // 把中间的空格全剔除掉
            string cleanHex = hexString.Replace(" ", "");

            // 两个字符代表一个字节，所以数组长度是字符串长度的一半
            byte[] bytes = new byte[cleanHex.Length / 2];

            // 每次截取 2 个字符，按十六进制 (16) 转换成真正的 Byte 数字
            for (int i = 0; i < cleanHex.Length; i += 2)
                bytes[i / 2] = Convert.ToByte(cleanHex.Substring(i, 2), 16);

            return bytes;
        }

        /// <summary>
        /// 垃圾回收与资源释放
        /// 当程序关闭或销毁这个类时，确保底层串口不会变成“僵尸进程”占用你的 COM 口
        /// </summary>
        public void Dispose()
        {
            if (!_disposed)
            {
                Close();
                _disposed = true; // 标记为已清理，防止重复释放
            }
        }
    }
}