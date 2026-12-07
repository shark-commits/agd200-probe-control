using controller;
using System;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace controller
{
    /// <summary>
    /// 主控界面类：负责系统的状态调度、多线程管理与 UI 渲染。
    /// 核心架构：采用 "UI 主线程 (前端交互与渲染) + Task 后台线程 (底层硬件高频轮询)" 的双轨异步模式，
    /// 确保底层物理通信不会导致界面卡顿或假死。
    /// </summary>
    public partial class Form1 : Form
    {
        // ==================== 核心硬件实例 ====================
        // 硬件通信对象：负责与应变片变送器进行 Modbus 物理层通信
        private ModbusHelper sensor;
        // 硬件通信对象：负责与音圈电机(VCM)控制器进行以太网指令交互
        private MotorController motor;

        // ==================== 系统全局状态机 ====================
        // 实时绝对受力值（单位视标定而定）。依赖变送器底层 ClearPi 物理去皮，软件端无需再做相对值减法计算
        private double currentStrain = 0;
        // 实时绝对物理位置（单位: Counts。通常对应光栅尺或编码器的脉冲数）
        private int currentPos = 0;
        // 后台硬件守护线程的生命周期开关。设为 false 时，后台死循环将安全退出
        private bool isLoopRunning = true;

        // 闭环控制开关状态。不要在后台线程直接读取 CheckBox.Checked，避免跨线程访问 UI 控件。
        private volatile bool isForceControlActive = false;

        // 闭环控制阶段：先低速下移寻找接触，再进入应变范围补偿。
        private enum ForceControlPhase
        {
            Idle,           // 未开启闭环
            SeekingContact, // 低速向下寻找初始接触
            Tracking        // 已接触，开始按应变范围进行补偿
        }

        private ForceControlPhase forceControlPhase = ForceControlPhase.Idle;
        private bool contactReadyPromptShown = false;

        // ==================== Z 向坐标与安全边界 ====================
        // 电机竖直安装后，实测坐标关系为：上端约为 -100000 counts，下端实验安全位置约为 -10000 counts。
        // 因此：正速度表示 counts 增大，即测头向下/接近待测件；负速度表示 counts 减小，即测头向上/远离待测件。
        //
        // 【重要】下面三个默认值是学长那套竖直工装上的实测值，不是本机的坐标。
        // 本机 AGD200 回零后位置为 0，实测软限位 -31558 ~ 48239，方向定义也可能相反。
        // 三个值都改成从环境变量读，闭环前必须按本机实际装夹方向重新确认：
        //   setx AGITO_Z_TOP    900
        //   setx AGITO_Z_BOTTOM 100
        //   setx AGITO_Z_HOME   800
        private static readonly int Z_TOP_LIMIT = EnvInt("AGITO_Z_TOP", -100000);      // 最上端软限位：不得小于该值
        private static readonly int Z_BOTTOM_LIMIT = EnvInt("AGITO_Z_BOTTOM", -10000);  // 最下端软限位：不得大于该值
        private static readonly int Z_HOME_POSITION = EnvInt("AGITO_Z_HOME", -90000);  // 初始化位置：靠近上方的安全位置

        /// <summary>
        /// 读取环境变量里的整数配置，读不到或格式错误时返回默认值。
        /// </summary>
        private static int EnvInt(string name, int fallback)
        {
            string? raw = Environment.GetEnvironmentVariable(name);
            if (string.IsNullOrWhiteSpace(raw)) return fallback;
            return int.TryParse(raw.Trim(), out int v) ? v : fallback;
        }

        // ==================== 微力接触控制参数 ====================
        // 5.2 节调试结果：目标应变范围 2~8 με，中心值取 5 με，死区半宽取 3 με。
        private const double TARGET_STRAIN_MIN = 2.0;
        private const double TARGET_STRAIN_MAX = 8.0;
        private const double TARGET_STRAIN_CENTER = 5.0;
        private const double STRAIN_DEADBAND = 3.0;

        // 闭环补偿参数。下行段容易接触减弱，因此向下补偿略快；向上退让保持保守，避免过度抬起。
        private const double DOWN_SPEED_GAIN = 90.0;         // 应变低于下限时，向下补偿增益 counts/(s·με)
        private const double UP_SPEED_GAIN = 45.0;           // 应变高于上限时，向上退让增益 counts/(s·με)
        private const int MAX_DOWN_SPEED = 350;              // 向下补偿最大速度，用于改善下行段跟随
        private const int MAX_UP_SPEED = 200;                // 向上退让最大速度，保持保守避免振荡
        private const int MIN_TRACK_SPEED = 60;              // 超出目标范围后的最小补偿速度，避免小偏差时电机不响应
        private const int APPROACH_SPEED = 150;              // 闭环开启后寻找初始接触的下移速度
        private const int CONTROL_LOOP_INTERVAL_MS = 100;    // 控制周期，约 10Hz

        // 应变控制滤波参数：控制使用滤波值，记录同时保存原始值和滤波值。
        private const double STRAIN_FILTER_ALPHA = 0.35;     // 越大响应越快，越小越平滑

        // ==================== 实验数据记录 ====================
        // 闭环开启后自动记录论文可用数据：时间、应变、Z 向位置 counts、控制阶段和速度指令。
        // currentPos 为控制器原始坐标：上端为负、下端接近 0；displayPos 取相反数，便于在界面和论文中理解。
        private readonly object dataLogLock = new object();
        private StreamWriter? dataLogWriter = null;
        private DateTime dataLogStartTime;
        private string currentDataLogPath = "";
        private int lastCommandSpeed = 0;

        // 控制用滤波应变。currentStrain 保留原始读数，filteredStrain 用于闭环判断。
        private double filteredStrain = 0;
        private bool hasFilteredStrain = false;

        public Form1()
        {
            InitializeComponent();
            // 变送器串口号可配：AGITO_COM 环境变量，未设置时沿用学长的 COM12。
            string com = Environment.GetEnvironmentVariable("AGITO_COM");
            if (string.IsNullOrWhiteSpace(com)) com = "COM12";
            sensor = new ModbusHelper(com, 9600);
            motor = new MotorController();
            WireUpEvents(); // 自动绑定按键事件
        }

        // 统一绑定界面事件，防止设计器误操作导致掉线
        private void WireUpEvents()
        {
            this.Load += Form1_Load;
            this.FormClosing += Form1_FormClosing;

            if (timerUI != null) timerUI.Tick += timerUI_Tick;
            if (btnEnable != null) btnEnable.Click += btnEnable_Click;
            if (btnDisable != null) btnDisable.Click += btnDisable_Click;
            if (btnTare != null) btnTare.Click += btnTare_Click;
            if (btnHome != null) btnHome.Click += btnHome_Click;
            if (btnStop != null) btnStop.Click += btnStop_Click;
            if (btnMove != null) btnMove.Click += btnMove_Click;
            if (chkForceControl != null) chkForceControl.CheckedChanged += chkForceControl_CheckedChanged;
            // -------- 新增的 JOG 点动按钮绑定 --------
            if (btnJogForward != null)
            {
                btnJogForward.MouseDown += btnJogForward_MouseDown;
                btnJogForward.MouseUp += btnJogForward_MouseUp;
            }
            if (btnJogBackward != null)
            {
                btnJogBackward.MouseDown += btnJogBackward_MouseDown;
                btnJogBackward.MouseUp += btnJogBackward_MouseUp;
            }
        }

        // ==================== 软件启动与多线程调度 ====================

        private void Form1_Load(object sender, EventArgs e)
        {
            // 1. 连接变送器：优先打通力觉数据采集链路
            if (sensor.Open()) Log("系统就绪：变送器串口物理连接成功！");
            else Log("系统警告：变送器串口打开失败！");

            // 2. 开机瞬间仅建立网络连接，不给电机上电
            // 此时编码器开始回传数据，可用手推拉机构查看初始物理位置，避免上电“盲动”撞机
            // AGD200 只保留一个 TCP 客户端会话，设 AGITO_SKIP_MOTOR=1 可跳过连接，避免与脚本抢会话。
            bool skipMotor = Environment.GetEnvironmentVariable("AGITO_SKIP_MOTOR") == "1";
            if (skipMotor)
            {
                Log("系统提示：已设置 AGITO_SKIP_MOTOR=1，跳过电机控制器连接。");
            }
            else if (motor.Connect("172.1.1.101")) Log("系统就绪：编码器网络已连通，可手动推拉查看初始位置。");
            else Log("系统警告：电机控制器连接失败，请检查网线或IP。");

            // 2.5 Z 坐标基准告警：默认值来自学长的竖直工装，与本机实测坐标不同
            Log($"[坐标基准] Z 上限={Z_TOP_LIMIT} 下限={Z_BOTTOM_LIMIT} 归位={Z_HOME_POSITION} counts。" +
                "该默认值为学长工装实测值；本机 AGD200 回零后位置为 0、实测软限位 -31558~48239，" +
                "启用闭环前务必用 AGITO_Z_TOP / AGITO_Z_BOTTOM / AGITO_Z_HOME 重新设定。");

            // 3. 启动后台高频采集线程
            // 绝对禁止在主线程中写 while(true)，必须剥离至 Task 线程运行
            Task.Run(() => HardwareWorker());

            // 4. 启动界面刷新定时器 (10Hz)，安全地将后台数据搬运到屏幕显示
            if (timerUI != null) timerUI.Start();
        }

        /// <summary>
        /// 后台死循环线程：负责高频读取数据并执行力控算法
        /// 独立于 UI 运行，负责高频执行：读应变 -> 读位置 -> 计算力控算法 -> 下发控制指令。
        /// </summary>
        private void HardwareWorker()
        {
            while (isLoopRunning)
            {
                // A. 读取应变传感器数据（此时硬件已负责归零，读到的就是真实受力）
                double? raw = sensor.ReadValue();
                if (raw.HasValue)
                {
                    currentStrain = raw.Value;

                    if (!hasFilteredStrain)
                    {
                        filteredStrain = currentStrain;
                        hasFilteredStrain = true;
                    }
                    else
                    {
                        filteredStrain = STRAIN_FILTER_ALPHA * currentStrain + (1.0 - STRAIN_FILTER_ALPHA) * filteredStrain;
                    }
                }

                // B. 只要网线通着 (IsConnected)，就不停刷新当前坐标 currentPos，确保软件位置与物理位置同步
                if (motor.IsConnected)
                {
                    currentPos = motor.GetCurrentPosition();

                    // C. 只有当：电机通电(IsEnabled) + 闭环控制开关开启 时，才下发速度干预指令
                    if (motor.IsEnabled && isForceControlActive)
                    {
                        ExecuteForceControl(filteredStrain); // 使用滤波后的微应变值进行控制，减小瞬时尖峰影响
                        RecordExperimentData();
                    }
                }

                // D. 节流阀：控制周期约 100ms。初次闭环实验采用较保守刷新频率，避免指令过密导致机构抖动。
                Thread.Sleep(CONTROL_LOOP_INTERVAL_MS);
            }
        }

        // ==================== 闭环力控核心 ====================

        /// <summary>
        /// 微力闭环控制核心。
        /// 开启闭环后先低速向下寻找初始接触；应变达到目标下限后停止并提示，随后进入闭环补偿阶段。
        /// </summary>
        private void ExecuteForceControl(double currentStrainValue)
        {
            // 新坐标定义：上端为 -100000 counts，下端实验安全位置为 -10000 counts。
            // targetSpeed > 0 表示向下运动/接近待测件；targetSpeed < 0 表示向上运动/远离待测件。

            if (forceControlPhase == ForceControlPhase.SeekingContact)
            {
                ExecuteSeekContact(currentStrainValue);
                return;
            }

            if (forceControlPhase == ForceControlPhase.Tracking)
            {
                ExecuteTrackingControl(currentStrainValue);
                return;
            }
        }

        /// <summary>
        /// 闭环开启后的第一阶段：探针从待测件上方低速下移，直到应变进入目标下限。
        /// </summary>
        private void ExecuteSeekContact(double currentStrainValue)
        {
            // 应变达到目标下限，说明已经形成初始轻微接触。
            if (currentStrainValue >= TARGET_STRAIN_MIN)
            {
                motor.Stop();
                lastCommandSpeed = 0;
                forceControlPhase = ForceControlPhase.Tracking;
                NotifyContactReady();
                return;
            }

            // 下移过程中如果已经接近下端软限位，立即停止并关闭闭环。
            if (currentPos >= Z_BOTTOM_LIMIT)
            {
                DisableForceControlFromWorker("闭环中止：已到达下端软限位，未检测到有效接触，请检查初始位置。");
                return;
            }

            // 低速向下寻找接触。速度必须保守，避免探针突然压紧待测件。
            lastCommandSpeed = APPROACH_SPEED;
            motor.Jog(APPROACH_SPEED);
        }

        /// <summary>
        /// 闭环第二阶段：根据目标应变范围进行 Z 向补偿。
        /// </summary>
        private void ExecuteTrackingControl(double currentStrainValue)
        {
            int targetSpeed = 0;

            // 在 2~8 με 内认为接触状态合适，电机保持当前位置。
            if (currentStrainValue >= TARGET_STRAIN_MIN && currentStrainValue <= TARGET_STRAIN_MAX)
            {
                targetSpeed = 0;
            }
            else if (currentStrainValue < TARGET_STRAIN_MIN)
            {
                // 接触偏弱或有脱离趋势：测头向下补偿。下行段容易出现该问题，因此向下补偿设置得稍积极。
                double errorLow = TARGET_STRAIN_MIN - currentStrainValue;
                targetSpeed = ClampSpeedWithMinimum(errorLow * DOWN_SPEED_GAIN, MIN_TRACK_SPEED, MAX_DOWN_SPEED);
            }
            else
            {
                // 接触偏紧：测头向上退让。退让保持保守，避免局部尖峰引起过度上抬。
                double errorHigh = currentStrainValue - TARGET_STRAIN_MAX;
                targetSpeed = -ClampSpeedWithMinimum(errorHigh * UP_SPEED_GAIN, MIN_TRACK_SPEED, MAX_UP_SPEED);
            }

            // 机构物理防撞墙：严格限制在竖直安装后的安全行程内。
            if (targetSpeed > 0 && currentPos >= Z_BOTTOM_LIMIT) targetSpeed = 0; // 向下接近 -10000 counts，防止超过下限
            if (targetSpeed < 0 && currentPos <= Z_TOP_LIMIT) targetSpeed = 0;    // 向上接近 -100000 counts，防止超过上限

            lastCommandSpeed = targetSpeed;

            if (targetSpeed == 0) motor.Stop();
            else motor.Jog(targetSpeed);
        }

        /// <summary>
        /// 对速度指令设置最小有效速度和最大速度。
        /// </summary>
        private int ClampSpeedWithMinimum(double speedAbs, int minAbs, int maxAbs)
        {
            int speed = (int)Math.Round(speedAbs);
            if (speed <= 0) return 0;
            if (speed < minAbs) speed = minAbs;
            if (speed > maxAbs) speed = maxAbs;
            return speed;
        }

        /// <summary>
        /// 初始接触建立后的提示。只提示一次，提示后用户可以开始横向移动手摇平台。
        /// </summary>
        private void NotifyContactReady()
        {
            if (contactReadyPromptShown) return;
            contactReadyPromptShown = true;

            string message = "初始接触已建立：应变已进入目标范围。请开始缓慢横向移动待测件，系统将自动进行 Z 向补偿。";
            Log(message);

            if (this.IsHandleCreated)
            {
                BeginInvoke(new Action(() =>
                {
                    MessageBox.Show(this, message, "闭环接触提示", MessageBoxButtons.OK, MessageBoxIcon.Information);
                }));
            }
        }

        /// <summary>
        /// 后台线程中止闭环时使用：停止电机、关闭状态，并回到 UI 线程取消勾选。
        /// </summary>
        private void DisableForceControlFromWorker(string reason)
        {
            isForceControlActive = false;
            forceControlPhase = ForceControlPhase.Idle;
            lastCommandSpeed = 0;
            motor.Stop();
            Log(reason);

            if (chkForceControl != null && this.IsHandleCreated)
            {
                BeginInvoke(new Action(() => chkForceControl.Checked = false));
            }
        }

        // ==================== UI 刷新与日志 ====================

        private void timerUI_Tick(object sender, EventArgs e)
        {
            // 将后台更新的数据贴到前台 Label 上，实现视觉与底层解耦
            int displayPos = -currentPos;
            if (lblPosition != null) lblPosition.Text = $"当前位置: {displayPos} counts";
            if (lblStrain != null) lblStrain.Text = $"当前应变: {currentStrain:F1} με  滤波: {filteredStrain:F1} με";
        }


        /// <summary>
        /// 开始记录闭环实验数据。文件保存在程序运行目录下的 ExperimentData 文件夹中。
        /// </summary>
        private void StartExperimentLogging()
        {
            try
            {
                string dir = Path.Combine(Application.StartupPath, "ExperimentData");
                Directory.CreateDirectory(dir);

                currentDataLogPath = Path.Combine(dir, $"follow_experiment_{DateTime.Now:yyyyMMdd_HHmmss}.csv");
                dataLogStartTime = DateTime.Now;

                lock (dataLogLock)
                {
                    dataLogWriter?.Dispose();
                    dataLogWriter = new StreamWriter(currentDataLogPath, false, new UTF8Encoding(true));
                    dataLogWriter.WriteLine("时间/s,微应变/με,滤波应变/με,Z向位置原始/counts,Z向位置显示/counts,控制阶段,速度指令/counts_s");
                    dataLogWriter.Flush();
                }

                Log($"数据记录：已开始记录闭环实验数据 -> {currentDataLogPath}");
            }
            catch (Exception ex)
            {
                Log($"数据记录失败：{ex.Message}");
            }
        }

        /// <summary>
        /// 记录当前闭环实验数据。displayPos 取 currentPos 的相反数，便于论文绘图和阅读。
        /// </summary>
        private void RecordExperimentData()
        {
            StreamWriter? writer;
            lock (dataLogLock)
            {
                writer = dataLogWriter;
                if (writer == null) return;

                double elapsed = (DateTime.Now - dataLogStartTime).TotalSeconds;
                int displayPos = -currentPos;
                string phaseText = forceControlPhase.ToString();

                writer.WriteLine(string.Join(",",
                    elapsed.ToString("F3", CultureInfo.InvariantCulture),
                    currentStrain.ToString("F3", CultureInfo.InvariantCulture),
                    filteredStrain.ToString("F3", CultureInfo.InvariantCulture),
                    currentPos.ToString(CultureInfo.InvariantCulture),
                    displayPos.ToString(CultureInfo.InvariantCulture),
                    phaseText,
                    lastCommandSpeed.ToString(CultureInfo.InvariantCulture)
                ));

                writer.Flush();
            }
        }

        /// <summary>
        /// 停止记录闭环实验数据。
        /// </summary>
        private void StopExperimentLogging()
        {
            lock (dataLogLock)
            {
                if (dataLogWriter != null)
                {
                    dataLogWriter.Flush();
                    dataLogWriter.Dispose();
                    dataLogWriter = null;
                }
            }

            if (!string.IsNullOrEmpty(currentDataLogPath))
            {
                Log($"数据记录：已保存闭环实验数据 -> {currentDataLogPath}");
            }
        }

        /// <summary>
        /// 线程安全的日志记录器。
        /// 解决经典跨线程报错：后台 HardwareWorker 线程无权直接修改前端的 txtLog 控件。
        /// </summary>
        private void Log(string message)
        {
            if (txtLog == null) return;
            // 安全处理跨线程 UI 操作
            if (txtLog.InvokeRequired)
            {
                // 包装成委托，安全地扔回给 UI 主线程排队执行
                txtLog.Invoke(new Action(() => Log(message)));
                return;
            }
            // 主线程安全写入，并自动滚动到最新一行
            txtLog.AppendText($"[{DateTime.Now:HH:mm:ss}] {message}\r\n");
            txtLog.ScrollToCaret();
        }

        // ==================== 按钮交互逻辑 ====================

        private void btnEnable_Click(object sender, EventArgs e)
        {
            motor.Enable();
            Log("动作：音圈电机使能成功，已具备刚性并锁死当前坐标。");
        }

        private void btnDisable_Click(object sender, EventArgs e)
        {
            if (chkForceControl != null) chkForceControl.Checked = false;
            motor.Disable();
            Log("动作：电机动力已切断，可安全进行手动拖拽示教。");
        }

        private void btnTare_Click(object sender, EventArgs e)
        {
            // 直接调用硬件底层的清零指令，无需在软件端记录基准值
            sensor.ClearPi();
            hasFilteredStrain = false;
            filteredStrain = 0;
            Log("标定：已发送硬件清零指令，传感器底噪已物理清零。");
        }

        private void btnHome_Click(object sender, EventArgs e)
        {
            if (chkForceControl != null) chkForceControl.Checked = false;
            Log($"动作：平台初始化，正在返回上方安全位置 {Z_HOME_POSITION} counts...");
            motor.MoveAbsolute(Z_HOME_POSITION, 5000);
        }

        private void btnStop_Click(object sender, EventArgs e)
        {
            if (chkForceControl != null) chkForceControl.Checked = false;
            lastCommandSpeed = 0;
            motor.Stop();
            StopExperimentLogging();
            Log("🚨 警告：急停触发！");
        }

        private void btnMove_Click(object sender, EventArgs e)
        {
            if (txtTargetPos != null && int.TryParse(txtTargetPos.Text, out int pos))
            {
                // 输入合法性检查：保护竖直安装后的物理行程
                if (pos < Z_TOP_LIMIT || pos > Z_BOTTOM_LIMIT)
                {
                    Log($"输入无效：目标位置必须在 {Z_TOP_LIMIT} ~ {Z_BOTTOM_LIMIT} counts 之间。");
                    return;
                }

                if (chkForceControl != null) chkForceControl.Checked = false;
                motor.MoveAbsolute(pos, 10000);
                Log($"动作：绝对定位 -> 目标 {pos} counts");
            }
        }

        private void chkForceControl_CheckedChanged(object sender, EventArgs e)
        {
            if (chkForceControl.Checked)
            {
                if (!motor.IsEnabled)
                {
                    chkForceControl.Checked = false;
                    Log("闭环开启失败：请先使能音圈电机。");
                    MessageBox.Show(this, "请先点击电机使能，再开启闭环控制。", "闭环开启失败", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return;
                }

                hasFilteredStrain = false;
                filteredStrain = currentStrain;
                StartExperimentLogging();

                isForceControlActive = true;
                forceControlPhase = ForceControlPhase.SeekingContact;
                contactReadyPromptShown = false;
                Log($"状态切换：✅ 闭环跟随 [开启]。将以 {APPROACH_SPEED} counts/s 低速下移寻找初始接触；跟随阶段采用滤波应变和上下不对称补偿。");
            }
            else
            {
                isForceControlActive = false;
                forceControlPhase = ForceControlPhase.Idle;
                contactReadyPromptShown = false;
                lastCommandSpeed = 0;
                motor.Stop(); // 关闭闭环的瞬间立即停止，防止上一帧速度指令残留导致电机持续运动
                StopExperimentLogging();
                Log("状态切换：❌ 闭环跟随 [关闭]");
            }
        }

        // ==================== 手动点动 (JOG) 逻辑 ====================

        // 1. 正向移动 (+)：鼠标按下。竖直安装后，正速度表示向下/接近待测件。
        private void btnJogForward_MouseDown(object sender, MouseEventArgs e)
        {
            // 防呆：手动操作前，必须先关闭自动力控，防止抢夺控制权
            if (chkForceControl != null) chkForceControl.Checked = false;

            // 下发正向恒速指令：向下运动，counts 向 -10000 增大
            motor.Jog(5000);
            Log("动作：正向点动 [开始]，测头向下/接近待测件...");
        }

        // 2. 正向移动 (+)：鼠标抬起
        private void btnJogForward_MouseUp(object sender, MouseEventArgs e)
        {
            motor.Stop(); // 松开鼠标立刻急停
            Log("动作：正向点动 [停止]。");
        }

        // 3. 反向移动 (-)：鼠标按下。竖直安装后，负速度表示向上/远离待测件。
        private void btnJogBackward_MouseDown(object sender, MouseEventArgs e)
        {
            if (chkForceControl != null) chkForceControl.Checked = false;

            // 下发反向恒速指令：向上运动，counts 向 -100000 减小
            motor.Jog(-5000);
            Log("动作：反向点动 [开始]，测头向上/远离待测件...");
        }

        // 4. 反向移动 (-)：鼠标抬起
        private void btnJogBackward_MouseUp(object sender, MouseEventArgs e)
        {
            motor.Stop();
            Log("动作：反向点动 [停止]。");
        }

        // ==================== 安全退出 ====================

        private void Form1_FormClosing(object sender, FormClosingEventArgs e)
        {
            isLoopRunning = false; // 通知后台线程下班
            StopExperimentLogging();
            motor.Disconnect();    // 彻底切断网络与动力
            sensor.Close();        // 关闭串口
        }

        // 防止设计器报错的空挂载点
        private void label1_Click(object sender, EventArgs e) { }
        private void btnEnable_Click_1(object sender, EventArgs e) { }
    }
}