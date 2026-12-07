namespace ControllerV2;

/// <summary>
/// 不接硬件的自测。目的：把这次调试修掉的几个问题固定成可重复验证的断言，
/// 以后改参数或接 AAMotion.dll 时，先跑一遍确认骨架没被改坏。
/// 用法：dotnet run -- --selftest
/// </summary>
public static class SelfTest
{
    private static int _pass;
    private static int _fail;

    private static void Check(string name, bool ok, string? detail = null)
    {
        if (ok) { _pass++; Console.WriteLine("  [PASS] " + name); }
        else { _fail++; Console.WriteLine("  [FAIL] " + name + (detail is null ? "" : " → " + detail)); }
    }

    private static ForceSample Sample(double voltage, double force, int pos, DateTime? time = null)
        => new(time ?? DateTime.Now, voltage, force, pos, ControllerPhase.ForceControl);

    /// <summary>一份「全部填完」的假参数，只用于验证校验逻辑，不是实测值、绝不可下发。</summary>
    private static ForceControlConfig Filled()
    {
        var c = new ForceControlConfig();
        c.AnalogInput.Gain_ForceUnitsPerV = 100.0;
        c.AnalogInput.StrainRange_ue = 25;
        c.Calibration.ForceUnitsPerNewton = 1000;
        c.Calibration.StrainPerNewton = 1e6;
        c.Calibration.CountsToMicron = 0.1;
        c.ForceLoop.TargetForce_ForceUnits = 5;
        c.ForceLoop.ForceAInTh = 3;
        c.Motion.ApproachTarget_Counts = -20000;
        c.Motion.ApproachSpeed = 150;
        c.Motion.SlowApproachSpeed = 20;
        c.Motion.SlowApproachThreshold_Counts = -18000;
        c.Motion.RetractTarget_Counts = -12000;
        c.Motion.RetractSpeed = 300;
        c.Motion.SoftLimitTop_Counts = -10000;
        c.Motion.SoftLimitBottom_Counts = -100000;
        c.Safety.ForceLimit_N = 0.05;
        c.Safety.MaxChangeRate_N_per_s = 1.0;
        c.Safety.WatchdogTimeout_ms = 500;
        return c;
    }

    public static int Run()
    {
        Console.WriteLine("=== controller_v2 自测（纯软件，不碰硬件）===\n");

        Console.WriteLine("[1] 配置校验");
        var empty = new ForceControlConfig();
        Check("空配置列出 8 项待标定", empty.MissingCalibrations().Count == 8,
              empty.MissingCalibrations().Count.ToString());
        Check("空配置列出 7 项缺失下发参数", empty.MissingHardwareParameters().Count == 7,
              empty.MissingHardwareParameters().Count.ToString());
        Check("填完后三类清单都为空",
              Filled().MissingCalibrations().Count == 0 &&
              Filled().MissingHardwareParameters().Count == 0 &&
              Filled().InvalidHardwareValues().Count == 0);

        Console.WriteLine("\n[2] 严格模式必须挡住 0 指令（本次调试的主要 bug）");
        bool blocked = false;
        string reason = "";
        try { ForceSetup.Apply(new DryRunForceApi(), empty, strict: true); }
        catch (InvalidOperationException ex) { blocked = true; reason = ex.Message; }
        Check("空配置拒绝下发", blocked);
        Check("拒绝原因点名「下发参数缺失」", reason.Contains("下发参数缺失"));
        bool demoOk = true;
        try { ForceSetup.Apply(new DryRunForceApi(), empty, strict: false); }
        catch { demoOk = false; }
        Check("演示模式仍然能打印配置顺序", demoOk);

        Console.WriteLine("\n[3] 取值约束");
        var bad = Filled();
        bad.ForceLoop.ForceAInTh = 0;
        bad.Motion.SoftLimitTop_Counts = -100000;
        bad.Motion.SoftLimitBottom_Counts = -10000;
        bad.ForceLoop.ForceCmdSrc = 9;
        Check("检出 触发阈值=0 / 软限位颠倒 / ForceCmdSrc 越界", bad.InvalidHardwareValues().Count == 3,
              string.Join("；", bad.InvalidHardwareValues()));

        Console.WriteLine("\n[4] 安全判定五道 + 首帧边界");
        var cfg = Filled();
        var g0 = new SafetyGuard(cfg);
        Check("首帧 0 V 不误判断线", g0.Check(Sample(0, 0, -30000)).IsOk);

        var g1 = new SafetyGuard(cfg);
        Check("电压顶格 → 饱和", !g1.Check(Sample(10.0, 0.005, -30000)).IsOk);

        var g2 = new SafetyGuard(cfg);
        Check("力超限 → 拦截", !g2.Check(Sample(1.0, 0.5, -30000)).IsOk);

        var g3 = new SafetyGuard(cfg);
        var t0 = DateTime.Now;
        g3.Check(Sample(1.00, 0.000, -30000, t0));
        // 力值 0.02 N 未超过 0.05 N 上限，确保触发的确实是变化率（2 N/s > 1 N/s）而不是力超限。
        var rateVerdict = g3.Check(Sample(1.01, 0.020, -30000, t0.AddMilliseconds(10)));
        Check("力突变 → 变化率超限", !rateVerdict.IsOk && rateVerdict.Reason.Contains("变化率"),
              rateVerdict.Reason);

        var g4 = new SafetyGuard(cfg);
        bool staleHit = false;
        for (int i = 0; i < 25; i++)
            if (!g4.Check(Sample(1.0, 0.005, -30000)).IsOk) { staleHit = true; break; }
        Check("连续恒定读数 → 断线", staleHit);

        var g5 = new SafetyGuard(cfg);
        Check("pos=-9000 越过上限（缩回过头）",
              !g5.Check(Sample(1.0, 0.005, -9000)).IsOk);
        var g6 = new SafetyGuard(cfg);
        Check("pos=-110000 越过下限（下压过头）",
              !g6.Check(Sample(1.0, 0.005, -110000)).IsOk);
        var g7 = new SafetyGuard(cfg);
        Check("pos=-30000 在范围内 → 放行",
              g7.Check(Sample(1.0, 0.005, -30000)).IsOk);

        Console.WriteLine("\n[5] 流程状态机");
        string MakeLog()
        {
            var dir = Path.Combine(Path.GetTempPath(), "cv2_selftest_" + Guid.NewGuid().ToString("N")[..8]);
            return dir;
        }
        var apiOk = new DryRunForceApi();
        using (var log = new StatusLogger(MakeLog()))
        {
            var seq = new ScanSequence(apiOk, cfg, new SafetyGuard(cfg), log);
            seq.Start(dryRun: true);
            seq.OnStatus(Sample(1.0, 0.005, -30000));
            seq.PollWatchdog();
            seq.Finish();
            Check("正常流程 → Done", seq.State == SequenceState.Done, seq.State.ToString());
        }

        using (var log = new StatusLogger(MakeLog()))
        {
            var seq = new ScanSequence(new DryRunForceApi(), cfg, new SafetyGuard(cfg), log);
            seq.Start(dryRun: true);
            seq.OnStatus(Sample(10.0, 0.005, -30000));   // 触发饱和 → 急停
            Check("故障 → Fault", seq.State == SequenceState.Fault, seq.State.ToString());
            seq.Finish();
            Check("急停后 Finish 不再把 Fault 洗成 Done", seq.State == SequenceState.Fault,
                  seq.State.ToString());
        }

        using (var log = new StatusLogger(MakeLog()))
        {
            var seq = new ScanSequence(new DryRunForceApi(), empty, new SafetyGuard(empty), log);
            seq.Start(dryRun: false);                    // 标定没完成，应拒绝下发
            Check("真机模式未标定 → Fault 而非卡在 Configuring", seq.State == SequenceState.Fault,
                  seq.State.ToString());
        }

        Console.WriteLine("\n[6] 标定换算与 CSV");
        var fit = Calibration.FitLinear(new[] { (0.0, 0.0), (1.0, 2.0), (2.0, 4.0), (3.0, 6.0) });
        Check("最小二乘拟合 V=2F，R²=1",
              Math.Abs(fit.Slope - 2) < 1e-9 && Math.Abs(fit.Intercept) < 1e-9 && fit.RSquared > 0.999999);
        bool throws = false;
        try { _ = new Calibration(new CalibrationConfig()).MilliNewtonToForceUnits(5); }
        catch (InvalidOperationException) { throws = true; }
        Check("未标定时换算直接抛异常，不返回猜值", throws);

        var logDir = MakeLog();
        string csvPath;
        using (var log = new StatusLogger(logDir))
        {
            log.Write("状态,含逗号", Sample(1.0, 0.005, -30000), SequenceState.Running);
            csvPath = log.FilePath;
        }
        Check("备注里的逗号被 CSV 转义",
              File.ReadAllText(csvPath).Contains("\"状态,含逗号\""));

        Console.WriteLine($"\n=== 自测结果：{_pass} 通过 / {_fail} 失败 ===");
        return _fail == 0 ? 0 : 1;
    }
}
