using System;
using AAMotion;

namespace controller
{
    /// <summary>
    /// 音圈电机(VCM)底层运动控制类
    /// 封装了 Agito AGD200 运动控制器的底层 API。
    /// 核心设计理念：将“建立以太网通讯”与“电机线圈通电(使能)”严格分离，便于实现手动拖拽示教。
    /// </summary>
    public class MotorController
    {
        // 运动控制器核心对象与默认轴向定义
        private MotionController? _controller;
        private AxisRef _axis;

        // ==================== 状态监控属性 ====================

        /// <summary>
        /// 网络连通状态：True 表示已通过网线与控制器建立通讯。
        /// 此时即使电机未通电（手推可动），也可实时读取编码器反馈位置。
        /// </summary>
        public bool IsConnected { get; private set; } = false;

        /// <summary>
        /// 电机使能(通电)状态：True 表示电机线圈已上电 (Servo On)。
        /// 此时轴被刚性锁死，准备接收并执行运动指令。
        /// </summary>
        public bool IsEnabled { get; private set; } = false;

        // ==================== 构造与初始化 ====================

        /// <summary>
        /// 构造函数
        /// </summary>
        /// <param name="axis">默认控制 A 轴 (AxisRef.A)</param>
        public MotorController(AxisRef axis = AxisRef.A)
        {
            _axis = axis;
        }

        /// <summary>
        /// 第一步：建立网络通讯（通常在开机时静默调用）
        /// 作用：打通数据链路并初始化控制器，但不给电机上动力。
        /// </summary>
        /// <param name="ipAddress">控制器的静态 IP 地址，默认 172.1.1.101</param>
        /// <returns>连接成功返回 True</returns>
        public bool Connect(string ipAddress = "172.1.1.101")
        {
            try
            {
                if (IsConnected) return true; // 防呆设计：避免重复连接

                // 适配本机控制器：学长原代码写死 AGM800，本机为 AGD200-ET-2D02。
                // AAMotion.dll 9.1.1 同时支持两种型号，AGD200 是同包内的另一个枚举值。
                _controller = AAMotionAPI.Initialize(ControllerType.AGD200);
                AAMotionAPI.Init(_controller); // 初始化硬件底层参数

                if (!AAMotionAPI.Connect(_controller, ipAddress)) return false;

                IsConnected = true;
                return true;
            }
            catch { return false; }
        }

        // ==================== 动力管控 (Servo On/Off) ====================

        /// <summary>
        /// 给电机通电锁轴 (Servo On)
        /// 作用：电机瞬间获得刚性，锁定在当前坐标，此时才能下发运动指令。
        /// </summary>
        public void Enable()
        {
            if (!IsConnected || _controller == null) return; // 必须先连网
            AAMotionAPI.MotorOn(_controller, _axis);
            IsEnabled = true;
        }

        /// <summary>
        /// 切断电机动力 (Servo Off)
        /// 作用：电机失去推力变为自由状态，常用于安全保护或手动拖拽机构标定。
        /// </summary>
        public void Disable()
        {
            if (!IsConnected || _controller == null) return;
            AAMotionAPI.MotorOff(_controller, _axis);
            IsEnabled = false;
        }

        // ==================== 运动指令下发 ====================

        /// <summary>
        /// 绝对位置运动指令 (Point-to-Point 模式)
        /// </summary>
        /// <param name="targetPosition">目标绝对坐标 (Counts)</param>
        /// <param name="speed">运行速度，默认 10000</param>
        public void MoveAbsolute(int targetPosition, int speed = 10000)
        {
            // 安全锁：只有在通电(IsEnabled)的情况下，控制器才接受运动指令
            if (!IsEnabled || _controller == null) return;
            AAMotionAPI.MoveAbs(_controller, _axis, targetPosition, speed);
        }

        /// <summary>
        /// 连续速度运动指令 (Jog / Velocity 模式)
        /// 作用：主要用于微力闭环控制算法中，实时高频下发速度补偿。
        /// </summary>
        /// <param name="speed">目标速度 (带正负号控制方向)</param>
        public void Jog(int speed)
        {
            if (!IsEnabled || _controller == null) return;
            AAMotionAPI.Jog(_controller, _axis, speed);
        }

        /// <summary>
        /// 紧急软刹车
        /// 作用：立刻中止当前轴的所有运动，但保持电机通电锁轴状态。
        /// </summary>
        public void Stop()
        {
            if (!IsEnabled || _controller == null) return;
            AAMotionAPI.Stop(_controller, _axis);
        }

        // ==================== 数据读取与资源释放 ====================

        /// <summary>
        /// 获取当前坐标位置
        /// 核心特性：只要网线连通(IsConnected)，无需使能即可实时读取。
        /// 注意：如果此处 .Pos 读取的是控制器的“指令位置”，在手动拖拽时数值可能不变。
        /// 若需读取纯物理的“编码器实际位置”，后续可能需要替换为反馈坐标属性(如 Fpos / ActPos 等)。
        /// </summary>
        /// <returns>当前坐标值 (Counts)</returns>
        public int GetCurrentPosition()
        {
            if (!IsConnected || _controller == null) return 0;
            return _controller.GetAxis(_axis).Pos;
        }

        /// <summary>
        /// 彻底断开网络连接并释放资源（软件关闭时调用）
        /// 包含安全机制：断网前强制切断电机动力。
        /// </summary>
        public void Disconnect()
        {
            if (_controller != null && IsConnected)
            {
                Disable(); // 安全第一：断网前必须先去使能
                AAMotionAPI.Disconnect(_controller);
                IsConnected = false;
            }
        }
    }
}