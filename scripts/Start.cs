using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows.Forms;

class Start {
#if FARM
    // The Python entry signals this private, per-attempt event when the UI opens.
    // Never start a second copy if the first is alive or the user has seen its UI.
    static bool Record(string dir, bool atlas, int attempt, string stage, int code) {
        try {
            if (!Directory.Exists(dir)) return false;
            string data = Path.Combine(dir, "data");
            Directory.CreateDirectory(data);
            string file = Path.Combine(data, "startup.log");
            string line = String.Format("{0:yyyy-MM-ddTHH:mm:ss} entry={1} attempt={2} stage={3} code={4}\n",
                DateTime.Now, atlas ? "atlas" : "direct", attempt, stage, code);
            var info = new FileInfo(file);
            if (info.Exists && (info.Attributes & FileAttributes.ReparsePoint) != 0) return false;
            if (info.Exists && info.Length + line.Length > 65536) File.WriteAllText(file, line);
            else File.AppendAllText(file, line);
            return true;
        } catch (Exception) { return false; }
    }

    static int Failed(bool atlas, bool logged, string message) {
        // The atlas already has its own failure panel.
        if (!atlas) MessageBox.Show(message + (logged ? "\n本机诊断记录在 data\\startup.log。" : ""),
            "誓约胜利之剑启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
        return 1;
    }

    static int Farm(string root, string[] args) {
        string dir = Path.Combine(root, @"apps\covenant");
        string app = Path.Combine(root, @"runtime\pythonw.exe");
        bool atlas = Array.IndexOf(args, "--from-atlas") >= 0;
        if (!File.Exists(app) || !File.Exists(Path.Combine(dir, "launcher.py")))
            return Failed(atlas, Record(dir, atlas, 1, "missing_files", 2),
                "缺少启动文件。请完整解压便携包，保留启动程序旁的「程序文件」目录。");
        string options = "-B -X utf8 launcher.py";
        if (atlas) options += " --from-atlas";
        if (Array.IndexOf(args, "--recording") >= 0) options += " --recording";
        bool logged = false;
        for (int attempt = 1; attempt <= 2; attempt++) {
            bool started = false;
            try {
                string name = @"Local\DS3Covenant.Start." + Guid.NewGuid().ToString("N");
                using (var ready = new EventWaitHandle(false, EventResetMode.ManualReset, name)) {
                    var info = new ProcessStartInfo(app, options + (attempt == 2 ? " --startup-retry" : "")) {
                        WorkingDirectory = dir, UseShellExecute = false
                    };
                    info.EnvironmentVariables.Remove("DS3_ROUTE_HOME");
                    info.EnvironmentVariables["DS3_STARTUP_EVENT"] = name;
                    using (var child = Process.Start(info)) {
                        started = true;
                        var watch = Stopwatch.StartNew();
                        while (true) {
                            if (ready.WaitOne(80)) return 0;
                            if (child.HasExited) {
                                if (child.ExitCode == 0 || ready.WaitOne(0)) return 0;
                                logged |= Record(dir, atlas, attempt, "process_exit", child.ExitCode);
                                break;
                            }
                            if (watch.ElapsedMilliseconds >= 10000) return 0;
                        }
                    }
                }
            } catch (Exception ex) {
                var win = ex as Win32Exception;
                logged |= Record(dir, atlas, attempt, started ? "observe" : "process_start",
                    win == null ? ex.HResult : win.NativeErrorCode);
                if (started) return 0;
            }
            if (attempt == 1) Thread.Sleep(550);
        }
        return Failed(atlas, logged, "启动失败，已重试一次。请检查程序文件是否完整、目录是否可写。");
    }
#endif

    [STAThread]
    static int Main(string[] args) {
        string root = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "程序文件");
#if FARM
        return Farm(root, args);
#else
        string dir = Path.Combine(root, @"apps\atlas\bin\Release");
        string app = Path.Combine(dir, "全收集图鉴.exe");
        try {
            if (!File.Exists(app)) throw new FileNotFoundException();
            var info = new ProcessStartInfo(app, "") { WorkingDirectory=dir, UseShellExecute=false };
            info.EnvironmentVariables.Remove("DS3_ROUTE_HOME");
            using (var process = Process.Start(info)) {
                if (process.WaitForExit(1800) && process.ExitCode != 0)
                    throw new InvalidOperationException();
            }
            return 0;
        } catch (Exception) {
            MessageBox.Show("请将压缩包完整解压到可写目录，保留程序文件夹和两个启动程序的相对位置。","启动失败");
            return 1;
        }
#endif
    }
}
