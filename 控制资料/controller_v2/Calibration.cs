namespace ControllerV2;

public readonly record struct FitResult(double Slope, double Intercept, double RSquared);

/// <summary>
/// 标定与换算。核心原则：系数没标定就抛异常，绝不返回一个"猜"出来的力值。
/// 换算链：ε(με) → 应变仪 ±10 V → AGD200 模拟输入 Gain → force-units → 牛顿。
/// </summary>
public sealed class Calibration
{
    private readonly CalibrationConfig _cfg;

    public Calibration(CalibrationConfig cfg) => _cfg = cfg;

    public bool IsReady =>
        _cfg.ForceUnitsPerNewton is not null &&
        _cfg.StrainPerNewton is not null &&
        _cfg.CountsToMicron is not null;

    /// <summary>ForceUnitsPerNewton 定义为「每牛顿对应多少 force-units」。</summary>
    public double MilliNewtonToForceUnits(double milliNewton)
    {
        var k = _cfg.ForceUnitsPerNewton
                ?? throw new InvalidOperationException("未标定：1 force-unit ↔ N");
        return milliNewton / 1000.0 * k;
    }

    public double ForceUnitsToNewton(double forceUnits)
    {
        var k = _cfg.ForceUnitsPerNewton
                ?? throw new InvalidOperationException("未标定：1 force-unit ↔ N");
        return forceUnits / k;
    }

    public double VoltageToForceUnits(double voltage_V, double gain_ForceUnitsPerV)
        => voltage_V * gain_ForceUnitsPerV;

    public double NewtonToStrain(double force_N)
    {
        var k = _cfg.StrainPerNewton
                ?? throw new InvalidOperationException("未标定：με ↔ N");
        return force_N * k;
    }

    public double CountsToMicron(int counts)
    {
        var k = _cfg.CountsToMicron
                ?? throw new InvalidOperationException("未标定：1 count ↔ μm");
        return counts * k;
    }

    /// <summary>
    /// 到货后 5~6 点加载标定：最小二乘拟合 V = a·F + b，并给 R²。
    /// 输出只是候选系数，人工复核后再写入 force_control_config.json。
    /// </summary>
    public static FitResult FitLinear(IReadOnlyList<(double Force_N, double Voltage_V)> points)
    {
        if (points.Count < 3) throw new ArgumentException("至少 3 个标定点");

        double n = points.Count;
        double sx = points.Sum(p => p.Force_N);
        double sy = points.Sum(p => p.Voltage_V);
        double sxx = points.Sum(p => p.Force_N * p.Force_N);
        double sxy = points.Sum(p => p.Force_N * p.Voltage_V);

        double denom = n * sxx - sx * sx;
        if (Math.Abs(denom) < 1e-12) throw new ArgumentException("标定点力值没有变化，无法拟合");

        double slope = (n * sxy - sx * sy) / denom;
        double intercept = (sy - slope * sx) / n;
        double meanY = sy / n;
        double ssTot = points.Sum(p => (p.Voltage_V - meanY) * (p.Voltage_V - meanY));
        double ssRes = points.Sum(p =>
        {
            double e = p.Voltage_V - (slope * p.Force_N + intercept);
            return e * e;
        });
        double r2 = ssTot > 0 ? 1 - ssRes / ssTot : 0;
        return new FitResult(slope, intercept, r2);
    }
}
