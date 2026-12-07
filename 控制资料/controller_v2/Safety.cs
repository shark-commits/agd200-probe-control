namespace ControllerV2;

/// <summary>一次低频状态回读。注意：这不是力环采样数据，力环数据要用 PCSuite / 控制器内部记录。</summary>
public readonly record struct ForceSample(
    DateTime Time, double Voltage_V, double Force_N, int Position_Counts, ControllerPhase Phase);

public readonly record struct SafetyVerdict(bool IsOk, string Reason)
{
    public static SafetyVerdict Ok() => new(true, "");
    public static SafetyVerdict Fault(string reason) => new(false, reason);
}

/// <summary>
/// 模拟量没有帧，旧代码的 CRC 校验整块删掉，换成这五道防线：
/// 饱和 / 力超限 / 变化率 / 死数据（断线）/ 软限位。
/// 阈值没填时跳过该项并明确提示，不静默放过。
/// </summary>
public sealed class SafetyGuard
{
    private readonly ForceControlConfig _cfg;
    private ForceSample? _last;
    private double _lastVoltage;
    private int _staleCount;
    private bool _hasLast;

    public SafetyGuard(ForceControlConfig cfg)
    {
        _cfg = cfg;
        var off = new List<string>();
        if (cfg.Safety.ForceLimit_N is null) off.Add("力上限");
        if (cfg.Safety.MaxChangeRate_N_per_s is null) off.Add("变化率限幅");
        if (cfg.Safety.WatchdogTimeout_ms is null) off.Add("看门狗超时");
        if (cfg.Motion.SoftLimitTop_Counts is null || cfg.Motion.SoftLimitBottom_Counts is null)
            off.Add("位置软限位");
        if (off.Count > 0) Console.WriteLine("  [安全] 以下检查未启用（阈值待标定）：" + string.Join("、", off));
    }

    public SafetyVerdict Check(ForceSample s)
    {
        // 调试修正 1：先把历史推进到本帧，再做判定。原实现只在「全部通过」时更新
        // _last / _lastVoltage，一旦触发过一次故障，后续帧的变化率和断线判断
        // 会拿很早的旧值算，反而漏报突变。
        // 调试修正 2：首帧不计入「死数据」，否则 dry-run 的 0 V 会被当成断线。
        var prev = _last;
        double dt = prev is ForceSample p0 ? (s.Time - p0.Time).TotalSeconds : 0.0;
        bool voltageChanged = _hasLast && Math.Abs(s.Voltage_V - _lastVoltage) >= 1e-9;
        _staleCount = (!_hasLast || voltageChanged) ? 0 : _staleCount + 1;
        _lastVoltage = s.Voltage_V;
        _last = s;
        _hasLast = true;

        // 1 电压顶格 → 饱和或接线故障
        if (Math.Abs(s.Voltage_V) >= _cfg.Safety.VoltageFullScale_V)
            return SafetyVerdict.Fault("模拟电压顶格，疑似饱和");

        // 2 力超限
        if (_cfg.Safety.ForceLimit_N is double limit && Math.Abs(s.Force_N) > limit)
            return SafetyVerdict.Fault($"力超限：{s.Force_N:F4} N");

        // 3 变化率限幅（老系统吃过 226 万 με 错帧的亏，模拟量也要防突变）
        if (_cfg.Safety.MaxChangeRate_N_per_s is double rate && prev is ForceSample p &&
            dt > 0 && Math.Abs(s.Force_N - p.Force_N) / dt > rate)
            return SafetyVerdict.Fault("力变化率超限");

        // 4 读数长时间完全不变 → 断线 / 死数据
        // ⚠️ 恒力稳态下电压本来就该几乎不变；真机启用前必须确认 ADC 噪声没有被
        //    输入滤波抹平，否则会误报。真机上更可靠的是硬件断线检测 + 看门狗。
        if (_cfg.Safety.StaleSampleThreshold > 0 && _staleCount >= _cfg.Safety.StaleSampleThreshold)
            return SafetyVerdict.Fault("读数长时间不变，疑似断线");

        // 5 软限位。调试修正 3：原判据方向写反了。
        //    旧坐标位置都是负数：上方（缩回）数值大，如 -10000；
        //    下方（下压/接触）数值小，如 -100000。
        //    所以 pos >= 上限 = 缩回过头，pos <= 下限 = 下压过头。
        if (_cfg.Motion.SoftLimitTop_Counts is int top && s.Position_Counts >= top)
            return SafetyVerdict.Fault("越过软限位上限（缩回过头）");
        if (_cfg.Motion.SoftLimitBottom_Counts is int bottom && s.Position_Counts <= bottom)
            return SafetyVerdict.Fault("越过软限位下限（下压过头）");

        return SafetyVerdict.Ok();
    }

    /// <summary>看门狗：由低频定时器调用，检查是否长时间收不到状态回读。</summary>
    public SafetyVerdict CheckWatchdog()
    {
        if (_cfg.Safety.WatchdogTimeout_ms is not int timeout) return SafetyVerdict.Ok();
        if (_last is not ForceSample last) return SafetyVerdict.Ok();
        double idleMs = (DateTime.Now - last.Time).TotalMilliseconds;
        return idleMs > timeout
            ? SafetyVerdict.Fault($"状态回读超时 {idleMs:F0} ms")
            : SafetyVerdict.Ok();
    }
}

/// <summary>低频实验日志（线程安全）。论文里的力环曲线不要用它，要用控制器内部记录。</summary>
public sealed class StatusLogger : IDisposable
{
    private readonly object _lock = new();
    private readonly StreamWriter _writer;

    public string FilePath { get; }

    public StatusLogger(string directory)
    {
        Directory.CreateDirectory(directory);
        FilePath = Path.Combine(directory, $"status_{DateTime.Now:yyyyMMdd_HHmmss}.csv");
        _writer = new StreamWriter(FilePath, false, new System.Text.UTF8Encoding(true));
        lock (_lock)
        {
            _writer.WriteLine("时间,力/N,电压/V,位置/counts,硬件阶段,上位机状态,备注");
            _writer.Flush();
        }
    }

    public void Write(string note, ForceSample? sample = null, SequenceState state = SequenceState.Idle)
    {
        lock (_lock)
        {
            string f = sample is ForceSample s ? s.Force_N.ToString("F4") : "";
            string v = sample is ForceSample s2 ? s2.Voltage_V.ToString("F3") : "";
            string p = sample is ForceSample s3 ? s3.Position_Counts.ToString() : "";
            string ph = sample is ForceSample s4 ? s4.Phase.ToString() : "";
            // 调试修正：备注里可能带逗号（如中文顿号例外，但错误说明常含逗号），不转义会让 CSV 串列。
            _writer.WriteLine($"{DateTime.Now:HH:mm:ss.fff},{f},{v},{p},{ph},{state},{Csv(note)}");
            _writer.Flush();
        }
    }

    private static string Csv(string s) =>
        s.IndexOfAny(new[] { ',', '"', '\n', '\r' }) >= 0
            ? "\"" + s.Replace("\"", "\"\"") + "\""
            : s;

    public void Dispose()
    {
        lock (_lock) { _writer.Flush(); _writer.Dispose(); }
    }
}
