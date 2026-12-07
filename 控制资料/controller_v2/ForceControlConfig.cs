using System.Text.Json;

namespace ControllerV2;

/// <summary>
/// 只读硬件规格。来源：AGD200 手册 Rev2.3 p8/p38、AAMotion 编程手册 v1.1.0、变送器采购参数表 v1。
/// 这些是手册值，不是本项目实测值；铭牌核对后再改。
/// </summary>
public static class HardwareSpecs
{
    public const double AnalogInputFullScale_V = 12.0;     // p38：±12 V 差分
    public const double AnalogInputBandwidth_Hz = 1000.0; // p38：输入电路带宽 1 kHz，硬限制
    public const double ServoSampleRate_Hz = 16000.0;     // 产品手册 p10
    public const double StrainAmpFullScale_V = 10.0;      // 采购表：±10 V 满量程
    public const int AnalogInputBitsConservative = 12;    // p8 写 12 bit，p38 写 16 bit，保守取 12
}

/// <summary>整份参数集中在这里，方便版本管理和实验复现。</summary>
public sealed class ForceControlConfig
{
    public AnalogInputConfig AnalogInput { get; set; } = new();
    public CalibrationConfig Calibration { get; set; } = new();
    public ForceLoopConfig ForceLoop { get; set; } = new();
    public MotionConfig Motion { get; set; } = new();
    public SafetyConfig Safety { get; set; } = new();

    public static ForceControlConfig Load(string path)
    {
        var options = new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
            ReadCommentHandling = JsonCommentHandling.Skip,
            AllowTrailingCommas = true
        };
        return JsonSerializer.Deserialize<ForceControlConfig>(File.ReadAllText(path), options)
               ?? throw new InvalidDataException("配置文件为空或格式错误");
    }

    /// <summary>列出未标定项。真机模式下必须为空，才允许 Begin()。</summary>
    public IReadOnlyList<string> MissingCalibrations()
    {
        var missing = new List<string>();
        void Need(object? value, string name) { if (value is null) missing.Add(name); }

        Need(AnalogInput.Gain_ForceUnitsPerV, "模拟输入 Gain（单位手册未给）");
        Need(AnalogInput.StrainRange_ue, "应变仪档位（±25 / ±50 με）");
        Need(Calibration.ForceUnitsPerNewton, "1 force-unit ↔ N");
        Need(Calibration.StrainPerNewton, "με ↔ N");
        Need(Calibration.CountsToMicron, "1 count ↔ μm");
        Need(ForceLoop.TargetForce_ForceUnits, "F_TARGET（force-units）");
        Need(Motion.SoftLimitTop_Counts, "软限位上限（数值较大，新机构重标）");
        Need(Motion.SoftLimitBottom_Counts, "软限位下限（数值较小，新机构重标）");
        return missing;
    }

    /// <summary>
    /// 调试发现（2026-11-10）：ForceSetup 里用 N(v) ?? 0 做演示占位，
    /// 但真机模式原来只检查上面 8 项标定，运动参数没检查就会把 0 当成真实指令下发
    /// （接近目标 0、速度 0、抬刀 0）。这里把所有会被 0 兜底的下发参数列全。
    /// </summary>
    public IReadOnlyList<string> MissingHardwareParameters()
    {
        var missing = new List<string>();
        void Need(object? value, string name) { if (value is null) missing.Add(name); }

        Need(Motion.ApproachTarget_Counts, "接近目标位置 ApproachTarget_Counts");
        Need(Motion.ApproachSpeed, "接近速度 ApproachSpeed");
        Need(Motion.SlowApproachSpeed, "慢速接近速度 SlowApproachSpeed");
        Need(Motion.SlowApproachThreshold_Counts, "慢速接近阈值 SlowApproachThreshold_Counts");
        Need(Motion.RetractTarget_Counts, "抬刀位置 RetractTarget_Counts");
        Need(Motion.RetractSpeed, "抬刀速度 RetractSpeed");
        Need(ForceLoop.ForceAInTh, "自动切力控阈值 ForceAInTh（手册：填 0 = 禁用触发）");
        return missing;
    }

    /// <summary>真机下发前要检查的「非零 / 整数」约束，不是 null 检查。</summary>
    public IReadOnlyList<string> InvalidHardwareValues()
    {
        var bad = new List<string>();
        if (ForceLoop.ForceAInTh is int th && th == 0)
            bad.Add("ForceAInTh = 0 会禁用自动切力控，恒力扫描起不来");
        if (ForceLoop.TargetForce_ForceUnits is double f &&
            Math.Abs(f - Math.Round(f)) > 1e-9)
            bad.Add("TargetForce_ForceUnits 必须是整数 force-units，不能截断小数");
        if (ForceLoop.ForceCmdSrc is < 0 or > 2)
            bad.Add("ForceCmdSrc 只能是 0 / 1 / 2");
        if (Motion.SoftLimitTop_Counts is int top && Motion.SoftLimitBottom_Counts is int bottom &&
            top <= bottom)
            bad.Add("软限位上限必须大于下限（旧坐标：-10000 > -100000）");
        return bad;
    }
}

public sealed class AnalogInputConfig
{
    public int Channel { get; set; } = 1;
    public string Mode { get; set; } = "Force Feedback";
    public string Axis { get; set; } = "A";
    public double? Gain_ForceUnitsPerV { get; set; }
    public double? Offset_V { get; set; }
    public double? DeadBand_V { get; set; }
    public double? Filter_Hz { get; set; }
    public double? StrainRange_ue { get; set; }
}

public sealed class CalibrationConfig
{
    public double? CountsToMicron { get; set; }
    public double? EquivalentMass_kg { get; set; }
    public double? ForceUnitsPerNewton { get; set; }
    public double? StrainPerNewton { get; set; }
    public string? CalibrationDate { get; set; }
    public int? LoadPoints { get; set; }
}

public sealed class ForceLoopConfig
{
    public double TargetForce_mN { get; set; } = 5.0;
    public double? TargetForce_ForceUnits { get; set; }
    public int ForceCmdSrc { get; set; } = 1;
    public int[]? CmdValues_ForceUnits { get; set; }
    public int[]? ScheduledSlope { get; set; }
    public int[]? HoldTime_ms { get; set; }
    public int ForceCmdSlope { get; set; } = 100;
    public int MaxForceErr { get; set; } = 2000;
    public int ForceRefFilt { get; set; } = 10000;
    public int? ForceGain { get; set; }
    public int? ForceKi { get; set; }
    public int? ForceKd { get; set; }
    public int? ForceFFW { get; set; }
    public int? ForceVelFFW { get; set; }
    public int? ForceAInTh { get; set; }
    public int? ForcePosErrTh { get; set; }
}

public sealed class MotionConfig
{
    public int? ApproachTarget_Counts { get; set; }
    public int? ApproachSpeed { get; set; }
    public int? SlowApproachSpeed { get; set; }
    public int? SlowApproachThreshold_Counts { get; set; }
    public int? RetractTarget_Counts { get; set; }
    public int? RetractSpeed { get; set; }
    public int? SoftLimitTop_Counts { get; set; }
    public int? SoftLimitBottom_Counts { get; set; }
}

public sealed class SafetyConfig
{
    public double VoltageFullScale_V { get; set; } = 10.0;
    public double? ForceLimit_N { get; set; }
    public double? MaxChangeRate_N_per_s { get; set; }
    public int? WatchdogTimeout_ms { get; set; }
    public int StaleSampleThreshold { get; set; } = 20;
}
