namespace ControllerV2;

/// <summary>上位机状态。旧代码的 SeekingContact / Tracking 已删除：那两阶段由硬件自动完成。</summary>
public enum SequenceState { Idle, Configuring, Running, Retracting, Done, Fault }

/// <summary>控制器当前阶段的只读镜像，来自状态回读，不用来驱动控制。</summary>
public enum ControllerPhase { Unknown, PositionApproach, ForceControl, Retract }

/// <summary>
/// 流程编排：开机配置一次，之后只剩「监控 + 急停」。
/// 这里没有 while 循环、没有速度计算、没有滤波——力环在控制器内部 16 kHz 跑。
/// </summary>
public sealed class ScanSequence
{
    private readonly IForceControlApi _api;
    private readonly ForceControlConfig _cfg;
    private readonly SafetyGuard _guard;
    private readonly StatusLogger _logger;

    public SequenceState State { get; private set; } = SequenceState.Idle;
    public ControllerPhase HardwarePhase { get; private set; } = ControllerPhase.Unknown;

    public ScanSequence(IForceControlApi api, ForceControlConfig cfg, SafetyGuard guard, StatusLogger logger)
    {
        _api = api;
        _cfg = cfg;
        _guard = guard;
        _logger = logger;
    }

    /// <summary>配置一次。dryRun=false 才会真正下发（且要求标定全部完成）。</summary>
    public void Start(bool dryRun)
    {
        State = SequenceState.Configuring;
        try
        {
            ForceSetup.Apply(_api, _cfg, strict: !dryRun);
        }
        catch (Exception ex)
        {
            // 调试修正：配置校验失败时原来会卡在 Configuring，既不急停也不记录。
            Abort("配置失败：" + ex.Message);
            return;
        }
        State = SequenceState.Running;
        _logger.Write("配置完成，硬件自动执行：接近 → 找接触 → 切力控", state: State);
    }

    /// <summary>低频状态回读。只做安全判断和记录，绝不下发速度指令。</summary>
    public void OnStatus(ForceSample sample)
    {
        // 调试修正：急停后不再处理后续状态回读，避免把故障帧记成「状态正常」。
        if (State == SequenceState.Fault) return;
        HardwarePhase = sample.Phase;
        var verdict = _guard.Check(sample);
        if (!verdict.IsOk)
        {
            Abort(verdict.Reason);
            return;
        }
        _logger.Write("状态正常", sample, State);
    }

    /// <summary>唯一需要周期性调用的上位机逻辑（UI 定时器约 100 ms 一次），不是控制环。</summary>
    public void PollWatchdog()
    {
        var verdict = _guard.CheckWatchdog();
        if (!verdict.IsOk) Abort(verdict.Reason);
    }

    /// <summary>扫描结束。抬刀由 SetRetractMotion / 自动切回位置模式完成，这里只记录。</summary>
    public void Finish()
    {
        // 调试修正：原来急停后再调用 Finish 会把 Fault 洗成 Done，故障被掩盖。
        if (State == SequenceState.Fault)
        {
            _logger.Write("已急停，忽略结束指令", state: State);
            return;
        }
        State = SequenceState.Retracting;
        _logger.Write("扫描结束，硬件自动抬刀", state: State);
        State = SequenceState.Done;
    }

    /// <summary>急停要断电，不只是 Stop()。</summary>
    public void Abort(string reason)
    {
        if (State == SequenceState.Fault) return;   // 幂等，避免重复 Disable
        State = SequenceState.Fault;
        _api.Disable();
        _logger.Write("急停：" + reason, state: State);
        Console.WriteLine("  [急停] " + reason);
    }
}
