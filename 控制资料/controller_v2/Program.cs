using ControllerV2;

// 调试修正：中文 Windows 上 .NET 控制台默认按 GBK 输出，重定向成日志后按 UTF-8 读会全是乱码。
// 仅在输出被重定向时强制 UTF-8；交互式终端保持系统代码页，cmd / PowerShell 下中文照常。
if (Console.IsOutputRedirected)
    Console.OutputEncoding = System.Text.Encoding.UTF8;

// 调试入口：dotnet run -- --selftest 跑一遍不依赖硬件的自测，返回 0 表示全过。
if (args.Contains("--selftest"))
    return SelfTest.Run();

// 骨架入口：不连接任何硬件，跑一遍「加载配置 → 检查标定 → 演示配置顺序 → 状态回读」。
// 输出里的 0 / 空值都是占位，不是实测参数，也不能当成可下发值。

string configPath = Path.Combine(AppContext.BaseDirectory, "force_control_config.json");
if (!File.Exists(configPath))
    configPath = Path.Combine(Directory.GetCurrentDirectory(), "force_control_config.json");

var cfg = ForceControlConfig.Load(configPath);
Console.WriteLine($"配置文件：{configPath}");

var missing = cfg.MissingCalibrations();
Console.WriteLine($"\n待标定 {missing.Count} 项（真机模式必须全部填完）：");
foreach (var item in missing) Console.WriteLine("  - " + item);

Console.WriteLine("\n硬件规格（手册值，非本项目实测）：");
Console.WriteLine($"  模拟输入 ±{HardwareSpecs.AnalogInputFullScale_V} V，带宽 {HardwareSpecs.AnalogInputBandwidth_Hz} Hz");
Console.WriteLine($"  控制器采样 {HardwareSpecs.ServoSampleRate_Hz} Hz，应变仪满量程 ±{HardwareSpecs.StrainAmpFullScale_V} V");

var api = new DryRunForceApi();
using var logger = new StatusLogger(Path.Combine(AppContext.BaseDirectory, "ExperimentData"));
var guard = new SafetyGuard(cfg);
var sequence = new ScanSequence(api, cfg, guard, logger);

Console.WriteLine("\n=== 一次性配置顺序（演示，不下发）===");
sequence.Start(dryRun: true);

Console.WriteLine("\n=== 低频状态回读（演示，不下发速度）===");
sequence.OnStatus(new ForceSample(DateTime.Now, 1.02, 0.005, -30000, ControllerPhase.ForceControl));
sequence.PollWatchdog();
sequence.Finish();

Console.WriteLine($"\n最终状态：{sequence.State}");
Console.WriteLine($"实验日志：{logger.FilePath}");
Console.WriteLine("标定完成 + 接上 AamotionForceApi 后，把 Start(dryRun: false) 打开才会真正下发。");
return 0;
