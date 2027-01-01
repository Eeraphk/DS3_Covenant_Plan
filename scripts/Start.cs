using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows.Forms;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;

#if CHECK
[assembly: System.Reflection.AssemblyTitle("誓约胜利之剑与全收集图鉴启动检查")]
[assembly: System.Reflection.AssemblyDescription("分别检查两款工具的启动组件。确认官方来源后，可按提示修复当前工具。")]
[assembly: System.Reflection.AssemblyProduct("DS3_Covenant_Plan")]
[assembly: System.Reflection.AssemblyFileVersion("1.0.2.0")]
#elif FARM && !REPAIR
[assembly: System.Reflection.AssemblyTitle("启动誓约胜利之剑")]
[assembly: System.Reflection.AssemblyProduct("誓约胜利之剑")]
[assembly: System.Reflection.AssemblyFileVersion("1.0.2.0")]
#endif

class Start {
    // Only sharing and byte-range conflicts can clear by waiting. Bound
    // waiting across one check, even if several files are in use together.
    internal static bool WaitForFile(int code, int attempt, Stopwatch check) {
        if ((code != 32 && code != 33) || attempt >= 8) return false;
        int delay = 40 << Math.Min(attempt, 5);
        if (check != null && check.ElapsedMilliseconds + delay > 5500) return false;
        Thread.Sleep(delay);
        return true;
    }

#if FARM
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr hwnd, int command);

    // The normal launcher and the interactive checker share one repair
    // surface per extracted folder. Explicit read-only reports stay separate.
    internal const string SharedTitle = "启动检查 · 誓约胜利之剑 / 全收集图鉴";

    internal const int SelectTool = 0x8000 + 316;
    internal static Mutex TryOpenReport(int request, int code) {
        string folder = AppDomain.CurrentDomain.BaseDirectory.ToUpperInvariant();
        string key;
        using (var hash = System.Security.Cryptography.SHA256.Create())
            key = BitConverter.ToString(hash.ComputeHash(System.Text.Encoding.UTF8.GetBytes(folder)));
        bool fresh;
        var gate = new Mutex(false, @"Local\DS3Covenant.Report." + key, out fresh);
        if (fresh) return gate;
        gate.Dispose();
        for (int i = 0; i < 50 && !FocusRepair(request, code); i++) Thread.Sleep(40);
        return null;
    }

    [DllImport("user32.dll")] static extern bool PostMessage(IntPtr hwnd, int message, IntPtr w, IntPtr l);

    static bool FocusRepair(int request = 0, int code = 0) {
        return Activate("启动誓约胜利之剑.exe", SharedTitle, request, code) ||
               Activate("启动检查（无法启动时使用）.exe", SharedTitle, request, code) ||
               Activate("启动誓约胜利之剑.exe", "誓约胜利之剑 · 启动修复", 0, 0);
    }

    static bool Activate(string name, string title, int request, int code) {
        string file = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, name);
        foreach (var other in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(file))) {
            using (other) {
                try {
                    if (other.MainWindowTitle != title ||
                        !String.Equals(other.MainModule.FileName, file, StringComparison.OrdinalIgnoreCase)) continue;
                    var window = other.MainWindowHandle;
                    if (window == IntPtr.Zero) continue;
                    if (IsIconic(window)) ShowWindowAsync(window, 9);
                    if (request != 0) PostMessage(window, SelectTool, new IntPtr(request), new IntPtr(code));
                    SetForegroundWindow(window);
                    return true;
                } catch (Win32Exception) {}
                catch (InvalidOperationException) {}
            }
        }
        return false;
    }
    static void FocusExisting(string[] args) {
        try {
            using (var link = MemoryMappedFile.OpenExisting(@"Local\DS3CovenantRouteTool.link.v1", MemoryMappedFileRights.Read))
            using (var view = link.CreateViewAccessor(0,4,MemoryMappedFileAccess.Read))
            using (var process = Process.GetProcessById(view.ReadInt32(0))) {
                var handle = process.MainWindowHandle;
                if (handle != IntPtr.Zero && process.MainWindowTitle == "誓约胜利之剑") {
                    if (IsIconic(handle)) ShowWindowAsync(handle, 9);
                    SetForegroundWindow(handle);
                    return;
                }
            }
        } catch (Exception) {}
        if (!FocusRepair(SwordRequest(args))) MessageBox.Show("工具正在启动、等待确认或关闭，请先查看已有窗口。", "誓约胜利之剑");
    }
    // The Python entry signals this private, per-attempt event when the UI opens.
    // Never start a second copy if the first is alive or the user has seen its UI.
    static string Record(string dir, bool atlas, int attempt, string stage, int code, string detail = null) {
        try {
            string line = String.Format("{0:yyyy-MM-ddTHH:mm:ss} entry={1} attempt={2} stage={3} code={4} version=1.0.2\n",
                DateTime.Now, atlas ? "atlas" : "direct", attempt, stage, code);
            if (detail != null) line = line.TrimEnd() + " " + detail.Replace("\r\n", " | ").Trim() + "\n";
            if (Directory.Exists(dir) && StartupHealth.WriteLog(Path.Combine(dir, "data"), line))
                return @"程序文件\apps\covenant\data\startup.log";
            string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (!String.IsNullOrEmpty(local) && Path.IsPathRooted(local) &&
                    StartupHealth.WriteLog(Path.Combine(local, @"DS3_Covenant_Plan\logs"), line))
                return @"%LOCALAPPDATA%\DS3_Covenant_Plan\logs\startup.log";
        } catch (Exception) {}
        return null;
    }

    internal sealed class LaunchStatus {
        internal volatile bool Cancel;
        internal string Error;
        internal IProgress<string> Progress;
    }

    static int Failed(bool atlas, string logged, string message, LaunchStatus inline) {
        string detail = message + (logged != null ? "\r\n本机诊断记录在 " + logged : "\r\n无法保存日志，请复制本次诊断。");
        if (inline != null) { inline.Error = detail; return 1; }
        // The atlas already has its own failure panel.
        if (!atlas && HasAtlas) {
            var report = new StartupHealth.Snapshot(new StartupHealth.Report());
            report.AddFailure("未能打开主界面，请查看原文", detail);
            CheckWindow.Show(report, true, false, new string[0], AtlasHealth.Inspect(), 1);
        } else if (!atlas) StartupHealth.Dialog("誓约胜利之剑 · 启动失败", "请按以下提示检查启动环境。", detail);
        return 1;
    }

    // The launcher stays alive through the first interactive page, including
    // time spent reading confirmation dialogs. Never abandon a late child.
    static readonly string[] Stages = {
        "等待 Python 启动", "Python 已启动，正在读取本地界面", "正在初始化 WebView2",
        "窗口已显示，等待网页连接", "已发送设置，等待首屏请求", "已发送首屏数据，等待界面确认"
    };

    static string Phase(MemoryMappedViewAccessor state) {
        byte n = state.ReadByte(0);
        return n < Stages.Length ? Stages[n] : "等待界面响应";
    }

    static bool WaitForWindow(Process child, EventWaitHandle ready, MemoryMappedViewAccessor state,
                              Stopwatch watch, string report) {
        if (child.HasExited || ready.WaitOne(0)) return true;
        Application.EnableVisualStyles();
        using (var form = new Form())
        using (var timer = new System.Windows.Forms.Timer { Interval = 90 }) {
            form.Text = "誓约胜利之剑 · 正在启动";
            form.StartPosition = FormStartPosition.CenterScreen;
            form.AutoSize = true;
            form.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            form.FormBorderStyle = FormBorderStyle.FixedDialog;
            form.MinimizeBox = form.MaximizeBox = false;
            form.ShowIcon = false;
            var panel = new FlowLayoutPanel { AutoSize = true, FlowDirection = FlowDirection.TopDown,
                                              Padding = new Padding(14) };
            panel.Controls.Add(new Label { Text = "正在等待 WebView2 界面响应。首次加载可能稍慢，请勿重复打开。",
                                           AutoSize = true, Padding = new Padding(0, 0, 0, 8) });
            var status = new Label { AutoSize = true, Text = Phase(state), Padding = new Padding(0, 0, 0, 8) };
            panel.Controls.Add(status);
            var row = new FlowLayoutPanel { AutoSize = true };
            var more = new Button { Text = "继续等待", AutoSize = true, DialogResult = DialogResult.OK };
            var copy = new Button { Text = "复制诊断", AutoSize = true };
            copy.Click += delegate {
                try {
                    Clipboard.SetText(status.Text + "\r\n" + report);
                    copy.Text = "已复制";
                } catch (ExternalException) { copy.Text = "复制失败"; }
            };
            var cancel = new Button { Text = "取消启动", AutoSize = true, DialogResult = DialogResult.Cancel };
            row.Controls.Add(more);
            row.Controls.Add(copy);
            row.Controls.Add(cancel);
            panel.Controls.Add(row);
            form.Controls.Add(panel);
            form.AcceptButton = more;
            form.CancelButton = cancel;
            timer.Tick += delegate {
                status.Text = Phase(state) + " · " + watch.ElapsedMilliseconds / 1000 + " 秒";
                if (child.HasExited || ready.WaitOne(0)) form.DialogResult = DialogResult.OK;
            };
            timer.Start();
            return form.ShowDialog() == DialogResult.OK;
        }
    }

    internal static Mutex TryStart() {
        bool fresh;
        var gate = new Mutex(false, @"Local\DS3Covenant.Route.Starting", out fresh);
        try {
            Mutex active = null;
            if (fresh && !Mutex.TryOpenExisting(@"Local\DS3CovenantRouteTool", out active)) return gate;
            if (fresh) active.Dispose();
        } catch { gate.Dispose(); throw; }
        gate.Dispose();
        return null;
    }

    internal static int SwordRequest(string[] args) {
        return Array.IndexOf(args, "--recording") >= 0 ? 2 : 1;
    }

    static bool HasAtlas {
        get { return System.Reflection.Assembly.GetExecutingAssembly().GetManifestResourceInfo("atlas.app") != null; }
    }

    static int Farm(string root, string[] args) {
        string dir = Path.Combine(root, @"apps\covenant");
        bool atlas = Array.IndexOf(args, "--from-atlas") >= 0;
        var check = StartupHealth.Inspect(AppDomain.CurrentDomain.BaseDirectory);
        // Retired handoff from older checkers. Never treat it as consent or
        // start an application from an obsolete report.
        if (Array.IndexOf(args, "--review-repair") >= 0) return 11;
        if (check.CanRepair) return CheckWindow.Show(new StartupHealth.Snapshot(check), true, false, args,
            HasAtlas ? AtlasHealth.Inspect() : null, SwordRequest(args));
        if (!check.Healthy) {
            string recorded = Record(dir, atlas, 1, "preflight", 11, check.Text.ToString());
            if (!atlas && HasAtlas)
                return CheckWindow.Show(new StartupHealth.Snapshot(check), true, false, args, AtlasHealth.Inspect(), SwordRequest(args));
            if (!atlas) CheckWindow.Failure(new StartupHealth.Snapshot(check), recorded);
            return 11;
        }
        return Launch(args, check.Text.ToString(), null);
    }

    // Both entry points compile this same launcher. After a verified repair
    // continue here exactly once, without starting another repair dialog.
    internal static int Launch(string[] args, string report, LaunchStatus inline) {
        using (var files = new StartupHealth.LaunchFiles()) {
            try { files.Hold(AppDomain.CurrentDomain.BaseDirectory); }
            catch (Exception ex) {
                int code = ex.HResult & 0xffff;
                bool busy = ex is IOException && (code == 32 || code == 33);
                bool atlas = Array.IndexOf(args, "--from-atlas") >= 0;
                string folder = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @"程序文件\apps\covenant");
                string log = Record(folder, atlas, 1, "before_launch", ex.HResult, files.Component);
                return Failed(atlas, log, files.Component + (busy ? " 被占用，请稍后重新检查。" :
                    " 已变化或不可读取，请重新运行启动检查。"), inline);
            }
            if (inline != null && inline.Cancel) return 12;
            return LaunchChecked(args, report, inline);
        }
    }

    static int LaunchChecked(string[] args, string report, LaunchStatus inline) {
        string root = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "程序文件");
        string dir = Path.Combine(root, @"apps\covenant");
        string app = Path.Combine(root, @"runtime\pythonw.exe");
        bool atlas = Array.IndexOf(args, "--from-atlas") >= 0;
        string options = "-B -X utf8 launcher.py";
        if (atlas) options += " --from-atlas";
        if (Array.IndexOf(args, "--recording") >= 0) options += " --recording";
        string logged = null;
        for (int attempt = 1; attempt <= 2; attempt++) {
            bool started = false;
            try {
                string name = @"Local\DS3Covenant.Start." + Guid.NewGuid().ToString("N");
                using (var progress = MemoryMappedFile.CreateNew(name + ".phase", 4))
                using (var state = progress.CreateViewAccessor(0,4,MemoryMappedFileAccess.Read))
                using (var accepted = new EventWaitHandle(false, EventResetMode.ManualReset, name + ".accepted"))
                using (var ready = new EventWaitHandle(false, EventResetMode.ManualReset, name)) {
                    var info = new ProcessStartInfo(app, options + (attempt == 2 ? " --startup-retry" : "")) {
                        WorkingDirectory = dir, UseShellExecute = false
                    };
                    info.EnvironmentVariables.Remove("DS3_ROUTE_HOME");
                    foreach (string key in Environment.GetEnvironmentVariables().Keys)
                        if (key.StartsWith("PYTHONNET_", StringComparison.OrdinalIgnoreCase))
                            info.EnvironmentVariables.Remove(key);
                    info.EnvironmentVariables["DS3_STARTUP_EVENT"] = name;
                    using (var child = Process.Start(info)) {
                        started = true;
                        var watch = Stopwatch.StartNew();
                        long promptAt = 5000;
                        while (true) {
                            if (inline != null && inline.Cancel) return 12;
                            if (ready.WaitOne(80) && !child.WaitForExit(150)) {
                                if (inline != null && inline.Cancel) return 12;
                                accepted.Set();
                                return 0;
                            }
                            if (child.HasExited) {
                                if (child.ExitCode == 12 || child.ExitCode == 14) return child.ExitCode;
                                string phase = "phase=" + state.ReadByte(0) + " elapsed-ms=" + watch.ElapsedMilliseconds;
                                logged = Record(dir, atlas, attempt, "process_exit", child.ExitCode, phase);
                                if (child.ExitCode != 75) {
                                    string reason = child.ExitCode == 21 ? "没有访问权限，请检查目录和安全策略。" :
                                        child.ExitCode == 22 ? "缺少程序依赖，请运行「启动检查（无法启动时使用）」，并核对原始 ZIP。" :
                                        child.ExitCode == 23 ? "WebView2 界面初始化失败，请运行「启动检查（无法启动时使用）」。" :
                                        "窗口未完成加载，请运行「启动检查（无法启动时使用）」。";
                                    return Failed(atlas, logged, reason + "\r\n" + Phase(state) +
                                        " · code=" + child.ExitCode + " · " + phase, inline);
                                }
                                break;
                            }
                            if (watch.ElapsedMilliseconds >= promptAt) {
                                if (inline != null) {
                                    inline.Progress.Report(Phase(state) + " · " + watch.ElapsedMilliseconds / 1000 + " 秒");
                                    promptAt = watch.ElapsedMilliseconds + 1000;
                                } else {
                                    if (!WaitForWindow(child, ready, state, watch, report)) return 12;
                                    promptAt = watch.ElapsedMilliseconds + 30000;
                                }
                            }
                        }
                    }
                }
            } catch (Exception ex) {
                var win = ex as Win32Exception;
                logged = Record(dir, atlas, attempt, started ? "observe" : "process_start",
                    win == null ? ex.HResult : win.NativeErrorCode);
                if (started || win == null || (win.NativeErrorCode != 32 && win.NativeErrorCode != 33))
                    return Failed(atlas, logged, started ? "启动状态暂时无法确认，请查看已有窗口。" :
                        "无法启动随包 Python，请检查文件、当前用户权限和系统提示。", inline);
            }
            if (attempt == 1) Thread.Sleep(550);
        }
        return Failed(atlas, logged, "启动失败，已重试一次。请检查程序文件是否完整、目录是否可写。", inline);
    }
#endif

    [STAThread]
    static int Main(string[] args) {
        try { return Run(args); }
        catch (Exception ex) {
            if (Array.IndexOf(args, "--text") < 0 && Array.IndexOf(args,"--from-atlas") < 0 && Array.IndexOf(args,"--snapshot") < 0)
                MessageBox.Show("无法完成检查。请使用本机普通目录并核对访问权限。\n错误码 0x" +
                                ex.HResult.ToString("X8"), "启动检查");
            return 11;
        }
    }

    static int Run(string[] args) {
        string root = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "程序文件");
#if FARM
        if (args.Length == 2 && args[0] == "--check" && args[1] == "--snapshot")
            return StartupHealth.WriteSnapshot();
#if CHECK
        int request, code;
        if (args.Length == 3 && args[0] == "--atlas-error" && Int32.TryParse(args[1], out request)
                && request >= 3 && request <= 5 && Int32.TryParse(args[2], out code)) {
            var sword = new StartupHealth.Snapshot(StartupHealth.Inspect(AppDomain.CurrentDomain.BaseDirectory, false, true));
            return CheckWindow.Show(sword, true, false, null, AtlasHealth.Inspect(), request, code);
        }
        return StartupHealth.Check(AppDomain.CurrentDomain.BaseDirectory, Array.IndexOf(args,"--text") >= 0,
                                   false, args.Length == 0);
#else
        if (Array.IndexOf(args,"--check") >= 0)
            return StartupHealth.Check(AppDomain.CurrentDomain.BaseDirectory, Array.IndexOf(args,"--text") >= 0,
                                       Array.IndexOf(args,"--verify-old") >= 0);
        using (var gate = TryStart()) {
            if (gate == null) {
                if (Array.IndexOf(args,"--from-atlas") < 0) FocusExisting(args);
                return 14;
            }
#if REPAIR
        return StartupHealth.RepairOld(args.Length == 1 ? args[0] : null);
#else
        int other = Array.IndexOf(args, "--repair-existing");
        if (other >= 0)
            return StartupHealth.RepairOld(other + 1 < args.Length ? args[other + 1] : null);
        return Farm(root, args);
#endif
        }
#endif
#else
        string dir = Path.Combine(root, @"apps\atlas\bin\Release");
        string app = Path.Combine(dir, "全收集图鉴.exe");
        string failure;
        int request = 3, error;
        try {
            var info = new ProcessStartInfo(app, "") { WorkingDirectory=dir, UseShellExecute=false };
            info.EnvironmentVariables.Remove("DS3_ROUTE_HOME");
            Process child;
            for (int attempt = 0; ; ++attempt) {
                try { child = Process.Start(info); break; }
                catch (Win32Exception ex) {
                    // Never restart a child once Windows has created it.
                    if (!WaitForFile(ex.NativeErrorCode, attempt, null)) throw;
                }
            }
            using (var process = child) {
                if (!process.WaitForExit(1800) || process.ExitCode == 0) return 0;
                request = 4; error = process.ExitCode;
                failure = "图鉴退出码 " + process.ExitCode + "（0x" + process.ExitCode.ToString("X8") + "）。";
            }
        } catch (Win32Exception ex) {
            int code = error = ex.NativeErrorCode;
            failure = "Windows 错误 " + code + "。";
            if (code == 2 || code == 3 || code == 267) failure += "找不到图鉴程序或目录。";
            if (code == 5 || code == 225 || code == 577 || code == 1260)
                failure += "请核实权限、系统安全提示和设备策略。";
            if (code == 32 || code == 33) failure += "图鉴文件正在被占用，请稍后再试。";
        } catch (Exception ex) {
            request = 5; error = ex.HResult;
            failure = "启动错误 0x" + ex.HResult.ToString("X8") + "。";
        }
        // Only a numeric reason crosses this boundary. No command conveys consent.
        try {
            string home = AppDomain.CurrentDomain.BaseDirectory;
            var launch = new ProcessStartInfo(Path.Combine(home, "启动检查（无法启动时使用）.exe"),
                "--atlas-error " + request + " " + error) { WorkingDirectory = home, UseShellExecute = true };
            using (var checker = Process.Start(launch)) {
                if (checker != null && (!checker.WaitForExit(1500) || checker.ExitCode == 14 ||
                        checker.ExitCode == 0 || checker.ExitCode == 1)) return 1;
            }
        } catch (Win32Exception) {}
        catch (InvalidOperationException) {}
        MessageBox.Show("全收集图鉴未能启动。" + failure +
                        "\n请打开同目录的「启动检查（无法启动时使用）.exe」，查看「全收集图鉴」的检查结果。\n" +
                        "若检查通过仍打不开，请一并提供此错误码和诊断信息。", "启动失败");
        return 1;
#endif
    }
}
