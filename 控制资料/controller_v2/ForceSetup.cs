namespace ControllerV2;

/// <summary>
/// 硬件动作的最小接口。上位机只通过它说话，接硬件时只需换一个实现类。
/// 这里用「配置对象」而不是照抄手册签名——手册 p83 与 14.2 的签名不一致，
/// 差异必须隔离在适配器里，不能散到流程代码里。
/// </summary>
public interface IForceControlApi
{
    void GoToForceMode();
    void SetMotion(int absTarget, int speed);
    void SetSlowApproach(int speed, int positionThreshold);
    void SetForceTunePid(int? kp, int? ki, int? kd, int? ffw, int? velFfw);
    void SetProtectionParameters(int forceCmdSlope, int maxForceErr, int forceRefFilt);
    void SetModeSwitchTrigger(int posThreshold, int? posErrTh, int? forceAInTh);
    void SetForceCmdSource(int source, int[] slope, int[] holdMs, int[] values);
    void SetRetractMotion(int target, int speed);
    void SetAutoSwitchBackToPosition(int flag, int threshold);
    void Begin();
    void Stop();
    void Disable();
    ForceSample ReadSample();
}

/// <summary>演示实现：只打印，不碰硬件。骨架默认用它。</summary>
public sealed class DryRunForceApi : IForceControlApi
{
    private static void Say(string s) => Console.WriteLine("  [dry-run] " + s);

    public void GoToForceMode() => Say("GoToForceMode()");
    public void SetMotion(int t, int v) => Say($"SetMotion(目标={t}, 速度={v})");
    public void SetSlowApproach(int v, int th) => Say($"SetSlowApproach(慢速={v}, 位置阈值={th})");
    public void SetForceTunePid(int? kp, int? ki, int? kd, int? ffw, int? vel)
        => Say($"SetForceTunePID(Kp={kp}, Ki={ki}, Kd={kd}, FFW={ffw}, VelFFW={vel})");
    public void SetProtectionParameters(int slope, int maxErr, int filt)
        => Say($"保护参数 ForceCmdSlope={slope}, MaxForceErr={maxErr}, ForceRefFilt={filt}");
    public void SetModeSwitchTrigger(int th, int? posErr, int? forceTh)
        => Say($"SetCurrModeSWTrigSrc(位置阈值={th}, PosErrTh={posErr}, ForceAInTh={forceTh})");
    public void SetForceCmdSource(int src, int[] slope, int[] hold, int[] values)
        => Say($"SetForceCmdSource(src={src}, 值=[{string.Join(",", values)}], 斜率=[{string.Join(",", slope)}])");
    public void SetRetractMotion(int t, int v) => Say($"SetRetractMotion(抬刀位置={t}, 速度={v})");
    public void SetAutoSwitchBackToPosition(int flag, int th)
        => Say($"SetPosThForAutoSwToPosMode(flag={flag}, 阈值={th})");
    public void Begin() => Say("Begin()  ← 提交，之后硬件自己跑，上位机退出闭环");
    public void Stop() => Say("Stop()");
    public void Disable() => Say("Disable()  ← 急停断电");
    public ForceSample ReadSample()
        => new(DateTime.Now, 0, 0, 0, ControllerPhase.Unknown);
}

/// <summary>
/// 一次性配置。顺序来自编程手册 14.2：GoToForceMode() → 设参数 → Begin()，不能颠倒。
/// strict=true 时只要有一项没标定就拒绝下发；demo 只打印顺序，缺失值显示为 0（占位）。
/// </summary>
public static class ForceSetup
{
    public static void Apply(IForceControlApi api, ForceControlConfig cfg, bool strict)
    {
        var calibration = cfg.MissingCalibrations();
        var parameters = cfg.MissingHardwareParameters();
        var invalid = cfg.InvalidHardwareValues();

        // 调试修正：原来只查 8 项标定，运动参数缺失时会把 null 兜底成 0 下发。
        // 现在标定、下发参数、取值约束三类一起挡。
        if (strict && (calibration.Count + parameters.Count + invalid.Count) > 0)
        {
            var reasons = new List<string>();
            if (calibration.Count > 0) reasons.Add("标定未完成：" + string.Join("、", calibration));
            if (parameters.Count > 0) reasons.Add("下发参数缺失（否则会变成 0 指令）：" + string.Join("、", parameters));
            if (invalid.Count > 0) reasons.Add("参数取值非法：" + string.Join("、", invalid));
            throw new InvalidOperationException("禁止下发 →\n  " + string.Join("\n  ", reasons));
        }

        if (!strict)
        {
            Console.WriteLine($"  演示模式：{calibration.Count} 项待标定、{parameters.Count} 项下发参数缺失；下面参数里的 0 是占位，不是真实值。");
            if (invalid.Count > 0)
                Console.WriteLine("  取值检查：" + string.Join("；", invalid));
        }

        static int N(int? v) => v ?? 0;   // 仅演示用；真机模式已由上面的校验挡住

        var lp = cfg.ForceLoop;
        var mv = cfg.Motion;

        api.GoToForceMode();
        api.SetMotion(N(mv.ApproachTarget_Counts), N(mv.ApproachSpeed));
        api.SetSlowApproach(N(mv.SlowApproachSpeed), N(mv.SlowApproachThreshold_Counts));
        api.SetForceTunePid(lp.ForceGain, lp.ForceKi, lp.ForceKd, lp.ForceFFW, lp.ForceVelFFW);
        api.SetProtectionParameters(lp.ForceCmdSlope, lp.MaxForceErr, lp.ForceRefFilt);
        api.SetModeSwitchTrigger(N(mv.SlowApproachThreshold_Counts), lp.ForcePosErrTh, lp.ForceAInTh);

        // 恒力扫描：CmdValues 只给一段目标力。变力曲线以后再换 ForceCmdSrc=2。
        int[] values = lp.CmdValues_ForceUnits ?? new[] { Convert.ToInt32(lp.TargetForce_ForceUnits ?? 0) };
        int[] slope = lp.ScheduledSlope ?? new[] { lp.ForceCmdSlope };
        int[] hold = lp.HoldTime_ms ?? new[] { 0 };
        api.SetForceCmdSource(lp.ForceCmdSrc, slope, hold, values);

        api.SetRetractMotion(N(mv.RetractTarget_Counts), N(mv.RetractSpeed));
        api.SetAutoSwitchBackToPosition(1, N(mv.RetractTarget_Counts));
        api.Begin();
    }
}

// 接硬件时新建 AamotionForceApi : IForceControlApi，把上面 13 个方法映射到 AAMotion.dll。
// ⚠️ 手册 p83 的签名带 (controller, axis)，14.2 示例却是 GetAxis(axis).方法(...)，
//    两处不一致；先在项目里核对 DLL 真实签名再写，不要照抄示例。
