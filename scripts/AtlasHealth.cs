using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using State = StartupHealth.State;
using Report = StartupHealth.Report;
using Snapshot = StartupHealth.Snapshot;

// The atlas is a WPF application. No Python import, WebView2 probe, game files
// or player settings participate in its health or in its recovery.
internal static class AtlasHealth {
    sealed class Part {
        internal readonly string Name, File, Resource;
        internal Part(string relative, string resource) {
            File = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, relative);
            Name = Path.GetFileName(relative);
            Resource = resource;
        }
        internal Stream Original() {
            var data = Assembly.GetExecutingAssembly().GetManifestResourceStream(Resource);
            if (data == null || data.Length == 0) throw new InvalidDataException();
            return data;
        }
    }

    static readonly Part[] Parts = {
        new Part("启动全收集图鉴.exe", "atlas.entry"),
        new Part(@"程序文件\apps\atlas\bin\Release\全收集图鉴.exe", "atlas.app")
    };

    static void CheckFile(Report report, Part part, Stopwatch watch) {
        string note, detail;
        try {
            using (var source = part.Original()) {
                var folder = Path.GetDirectoryName(part.File);
                if (!Directory.Exists(folder)) throw new DirectoryNotFoundException();
                if (!StartupHealth.OrdinaryPath(folder) || !StartupHealth.OrdinaryPath(part.File)) {
                    note = "请解压到本机普通目录";
                    detail = "unsafe-link";
                } else using (var input = StartupHealth.ReadLocked(part.File, watch)) {
                    if (!StartupHealth.SingleFile(input)) {
                        note = "无法确认文件身份，请重新解压";
                        detail = "unsafe-link";
                    } else if (input.Length != source.Length || StartupHealth.Hash(input) != StartupHealth.Hash(source)) {
                        note = "版本不符，请将原包解压到新目录";
                        detail = "hash-mismatch";
                    } else {
                        report.Add(State.Good, part.Name, "与发行包一致", part.Name + " OK");
                        return;
                    }
                }
            }
        } catch (FileNotFoundException) {
            report.Add(State.Missing, part.Name, "缺少文件", part.Name + " missing");
            return;
        } catch (DirectoryNotFoundException) {
            note = "图鉴目录不完整，请将原包解压到新目录";
            detail = "missing-directory";
        } catch (PathTooLongException) {
            note = "解压路径过长，请改用较短的本机路径";
            detail = "path-long";
        } catch (UnauthorizedAccessException) {
            note = "访问被拒绝，请核对读取权限和设备策略";
            detail = "access-denied";
        } catch (Exception ex) {
            int code = ex.HResult & 0xffff;
            if (ex is IOException && (code == 32 || code == 33)) {
                note = "文件被占用，请稍后重新检查";
                detail = "file-busy";
            } else {
                note = "文件不可读，请检查目录和访问权限";
                detail = "unavailable 0x" + ex.HResult.ToString("X8");
            }
        }
        report.Invalid = true;
        report.Add(State.Error, part.Name, note, part.Name + " " + detail + " · " + note);
    }

    // Probe the installed framework without running either application.
    // Late binding keeps a missing WPF component reportable in WinForms.
    static void CheckWpf(Report report, string name, string type) {
        string token = name == "System.Xaml" ? "b77a5c561934e089" : "31bf3856ad364e35";
        try {
            var library = Assembly.Load(name + ", Version=4.0.0.0, Culture=neutral, PublicKeyToken=" + token);
            if (!library.GlobalAssemblyCache) throw new FileLoadException();
            library.GetType(type, true);
            report.Add(State.Good, name, "系统 WPF 组件加载正常", name + " OK");
        } catch (Exception ex) {
            report.Invalid = true;
            string note = "请检查 Windows 的 .NET Framework 4.8 和 WPF";
            report.Add(State.Error, name, note, name + " unavailable 0x" + ex.HResult.ToString("X8") + " · " + note);
        }
    }

    internal static Snapshot Inspect() {
        var watch = Stopwatch.StartNew();
        var report = new Report();
        report.Text.AppendLine("全收集图鉴 v1.0.3 · Windows x64 启动检查");
        StartupHealth.CheckSystem(report);
        CheckWpf(report, "WindowsBase", "System.Windows.Threading.Dispatcher");
        CheckWpf(report, "System.Xaml", "System.Xaml.XamlReader");
        CheckWpf(report, "PresentationCore", "System.Windows.Media.Visual");
        CheckWpf(report, "PresentationFramework", "System.Windows.Application");
        foreach (var part in Parts) CheckFile(report, part, watch);
        if (report.Rows.Any(row => row.Status == State.Missing)) {
            string zone = StartupHealth.Zone(Assembly.GetExecutingAssembly().Location);
            if (zone == "unknown" || zone == "4") {
                report.Invalid = true;
                report.Add(State.Error, "修复来源", "请核实来源和系统安全提示，重新获取官方包",
                           "atlas-source-unavailable · 来源受限或无法核实，未提供补齐。");
            }
        }
        report.Elapsed = watch.ElapsedMilliseconds;
        report.Text.AppendLine("atlas elapsed-ms=" + report.Elapsed);
        var snapshot = new Snapshot(report);
        if (snapshot.CanRepair) snapshot.Text += "atlas-missing=" + snapshot.Blocked +
            " · 核对官方来源后，可从检查程序内补齐缺件。" + Environment.NewLine;
        return snapshot;
    }

    // Called only after explicit approval, restore and a successful recheck.
    // Keep the verified image open until Windows accepts the launch.
    internal static string OpenVerified() {
        var app = Parts[1];
        try {
            using (var file = StartupHealth.ReadLocked(app.File))
            using (var source = app.Original()) {
                if (!StartupHealth.OrdinaryPath(app.File) || !StartupHealth.SingleFile(file) ||
                    StartupHealth.Hash(file) != StartupHealth.Hash(source))
                    return "文件已变化，已停止启动。";
                var info = new ProcessStartInfo(app.File) {
                    WorkingDirectory = Path.GetDirectoryName(app.File), UseShellExecute = true
                };
                using (var child = Process.Start(info)) {
                    if (child == null) return "Windows 未返回图鉴进程。";
                    var timer = Stopwatch.StartNew();
                    while (!child.WaitForExit(100)) {
                        child.Refresh();
                        if (child.MainWindowHandle != IntPtr.Zero && child.MainWindowTitle == "全收集图鉴") return null;
                        if (timer.ElapsedMilliseconds >= 15000) return "图鉴进程已启动，暂未确认窗口。请查看已有窗口。";
                    }
                    return child.ExitCode == 0 ? null : "图鉴退出码 " + child.ExitCode;
                }
            }
        } catch (System.ComponentModel.Win32Exception ex) {
            return "Windows 错误 " + ex.NativeErrorCode;
        } catch (Exception ex) {
            return "图鉴启动错误 0x" + ex.HResult.ToString("X8");
        }
    }

    static bool Missing(Snapshot snapshot, Part part) {
        return snapshot.Rows.Any(item => item.Name == part.Name && item.Status == State.Missing);
    }

    static void RestoreFile(Part part) {
        string folder = Path.GetDirectoryName(part.File);
        string staged = Path.Combine(folder, Guid.NewGuid().ToString("N") + ".tmp");
        string zone = StartupHealth.Zone(Assembly.GetExecutingAssembly().Location);
        using (StartupHealth.HoldDirectory(folder))
        using (var original = part.Original()) {
            bool owned = false;
            try {
                // Only a complete, verified new file can appear under the portable name.
                using (var output = new FileStream(staged, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None)) {
                    owned = true;
                    original.CopyTo(output);
                    output.Flush(true);
                    output.Position = original.Position = 0;
                    if (!StartupHealth.SingleFile(output) || StartupHealth.Hash(output) != StartupHealth.Hash(original))
                        throw new InvalidDataException();
                }
                StartupHealth.PreserveZone(staged, zone);
                File.Move(staged, part.File);  // fails if another file has arrived
                owned = false;
            } finally {
                if (owned) File.Delete(staged);
            }
        }
    }

    internal static StartupHealth.RepairResult Restore(Snapshot approved, IProgress<string> progress) {
        var fresh = Inspect();
        var result = new StartupHealth.RepairResult { Report = fresh };
        if (!approved.CanRepair || !fresh.CanRepair ||
                Parts.Any(part => Missing(approved, part) != Missing(fresh, part))) {
            result.Problem = "文件已变化，未执行修复";
            return result;
        }
        try {
            int done = 0;
            foreach (var part in Parts) {
                if (!Missing(fresh, part)) continue;
                progress.Report("正在补齐图鉴文件 " + (++done) + " / " + fresh.Blocked);
                RestoreFile(part);
            }
            result.Report = Inspect();
            if (!result.Report.Healthy) result.Problem = "图鉴文件复查未通过";
        } catch (Exception ex) {
            result.Report = Inspect();
            result.Problem = "未能补齐图鉴文件";
            result.Report.Text += "atlas-restore 0x" + ex.HResult.ToString("X8") + " · 请核对写入权限和安全提示。" + Environment.NewLine;
        }
        return result;
    }
}
