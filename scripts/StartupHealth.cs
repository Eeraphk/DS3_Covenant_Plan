using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Reflection;
using System.Diagnostics;
using System.Text;
using System.Threading;
using System.Drawing;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

// Uses only .NET Framework. Never execute a Python module to diagnose a blocked bridge.
internal static class StartupHealth {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFile(string name, uint access, uint share, IntPtr sa,
                                             uint disposition, uint flags, IntPtr template);

    [StructLayout(LayoutKind.Sequential)]
    struct FileInfoWin32 {
        public uint Attr, CreatedLo, CreatedHi, AccessLo, AccessHi, WrittenLo, WrittenHi;
        public uint Volume, SizeHi, SizeLo, Links, IndexHi, IndexLo;
    }
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle, out FileInfoWin32 info);

    internal static FileStream ReadLocked(string file, Stopwatch check = null) {
        for (int attempt = 0; ; ++attempt) {
            try { return File.OpenRead(file); }
            catch (IOException ex) {
                if (!Start.WaitForFile(ex.HResult & 0xffff, attempt, check)) throw;
            }
        }
    }

    internal static string Zone(string path) {
        using (var handle = CreateFile(path + ":Zone.Identifier", 0x80000000, 7, IntPtr.Zero, 3, 0, IntPtr.Zero)) {
            if (handle.IsInvalid) return Marshal.GetLastWin32Error() == 2 ? "none" : "unknown";
            using (var file = new FileStream(handle, FileAccess.Read))
            using (var reader = new StreamReader(file, Encoding.UTF8, true)) {
                if (file.Length > 65536) return "unknown";
                bool section = false;
                string value = "unknown", line;
                while ((line = reader.ReadLine()) != null) {
                    line = line.Trim();
                    if (line.StartsWith("[")) section = line.Equals("[ZoneTransfer]", StringComparison.OrdinalIgnoreCase);
                    if (!section || !line.StartsWith("ZoneId=", StringComparison.OrdinalIgnoreCase)) continue;
                    int zone;
                    if (value != "unknown" || !Int32.TryParse(line.Substring(7), out zone) || zone < 0 || zone > 4)
                        return "unknown";
                    value = zone.ToString();
                }
                return value;
            }
        }
    }

    internal static string Hash(Stream file) {
        using (var sha = SHA256.Create()) {
            return BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
        }
    }

    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr LoadLibraryEx(string path, IntPtr file, uint flags);
    [DllImport("kernel32.dll", CharSet=CharSet.Ansi, ExactSpelling=true)]
    static extern IntPtr GetProcAddress(IntPtr module, string name);
    [DllImport("kernel32.dll")] static extern bool FreeLibrary(IntPtr module);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate int GetVersion(IntPtr folder, out IntPtr version);

    // Pin the shipped x64 loader first. The installed browser is a separate dependency.
    static string BrowserVersion(string path) {
        IntPtr module = LoadLibraryEx(path, IntPtr.Zero, 0x1100);
        if (module == IntPtr.Zero) return null;
        IntPtr version = IntPtr.Zero;
        try {
            IntPtr entry = GetProcAddress(module, "GetAvailableCoreWebView2BrowserVersionString");
            if (entry == IntPtr.Zero) return null;
            var get = (GetVersion)Marshal.GetDelegateForFunctionPointer(entry, typeof(GetVersion));
            if (get(IntPtr.Zero, out version) < 0 || version == IntPtr.Zero) return null;
            Version number;
            string raw = Marshal.PtrToStringUni(version);
            return Version.TryParse(raw.Split(' ')[0], out number) ? number.ToString() : null;
        } finally {
            if (version != IntPtr.Zero) Marshal.FreeCoTaskMem(version);
            FreeLibrary(module);
        }
    }

    // Keep display data alongside the exact, copyable diagnostic. UI ordering
    // and language never participate in deciding whether repair is allowed.
    internal enum State { Error, Restricted, Missing, Warning, Good }

    [DataContract]
    internal sealed class Item {
        [DataMember] internal State Status;
        [DataMember] internal string Name, Note, Diagnostic;
    }

    internal sealed class Report {
        internal readonly StringBuilder Text = new StringBuilder();
        internal readonly List<Item> Rows = new List<Item>();
        internal long Elapsed;
        internal void Add(State status, string name, string note, string diagnostic) {
            Rows.Add(new Item { Status = status, Name = name, Note = note, Diagnostic = diagnostic });
            if (diagnostic != null) Text.AppendLine(diagnostic);
        }
        internal readonly Dictionary<string,string> Restricted = new Dictionary<string,string>();
        internal bool Invalid;
        internal bool CaptureWarning;
        internal bool CanRepair { get { return !Invalid && Restricted.Count != 0; } }
        internal bool Healthy { get { return !Invalid && Restricted.Count == 0; } }
    }

    static string Identity(FileInfoWin32 info, string digest) {
        return info.Volume + "/" + info.IndexHi + "/" + info.IndexLo + "/" + info.CreatedHi + "/" + info.CreatedLo + "/" + digest;
    }

    internal static bool SingleFile(FileStream stream) {
        FileInfoWin32 info;
        return GetFileInformationByHandle(stream.SafeFileHandle, out info) && info.Links == 1;
    }

    // Hold the output directory against rename while publishing a missing file.
    internal static SafeFileHandle HoldDirectory(string path) {
        if (!OrdinaryPath(path)) throw new IOException();
        const uint openDirectory = 0x02000000, openReparsePoint = 0x00200000;
        var handle = CreateFile(path, 0, 3, IntPtr.Zero, 3, openDirectory | openReparsePoint, IntPtr.Zero);
        FileInfoWin32 info;
        if (!handle.IsInvalid && GetFileInformationByHandle(handle, out info)
            && (info.Attr & (uint)(FileAttributes.Directory | FileAttributes.ReparsePoint)) == (uint)FileAttributes.Directory)
            return handle;
        handle.Dispose();
        throw new IOException();
    }

    // This creates a mark only on our own newly staged copy. A downloaded
    // checker's recovery files must retain its zone, never clear existing marks.
    internal static void PreserveZone(string staged, string zone) {
        if (zone == "none") return;
        if (zone != "0" && zone != "1" && zone != "2" && zone != "3") throw new InvalidDataException();
        using (var mark = CreateFile(staged + ":Zone.Identifier", 0x40000000, 0, IntPtr.Zero, 1, 0, IntPtr.Zero)) {
            if (mark.IsInvalid) throw new IOException();
            using (var output = new FileStream(mark, FileAccess.Write)) {
                byte[] data = Encoding.ASCII.GetBytes("[ZoneTransfer]\r\nZoneId=" + zone + "\r\n");
                output.Write(data, 0, data.Length);
            }
        }
        if (Zone(staged) != zone) throw new IOException();
    }

    internal static bool OrdinaryPath(string path) {
        if (path.StartsWith(@"\\") || new DriveInfo(Path.GetPathRoot(path)).DriveType == DriveType.Network)
            return false;
        for (string part = path; !String.IsNullOrEmpty(part); part = Path.GetDirectoryName(part))
            if ((File.GetAttributes(part) & FileAttributes.ReparsePoint) != 0) return false;
        return true;
    }

    internal static bool WriteLog(string folder, string line) {
        try {
            string path = Path.GetFullPath(folder);
            var missing = new Stack<string>();
            while (!Directory.Exists(path)) {
                if (String.IsNullOrEmpty(path) || File.Exists(path)) return false;
                missing.Push(path);
                path = Path.GetDirectoryName(path);
            }
            if (!OrdinaryPath(path)) return false;
            while (missing.Count > 0) {
                path = missing.Pop();
                Directory.CreateDirectory(path);
                if (!OrdinaryPath(path)) return false;
            }
            string name = Path.Combine(path, "startup.log");
            if (File.Exists(name) && !OrdinaryPath(name)) return false;
            byte[] bytes = Encoding.UTF8.GetBytes(line);
            using (var stream = new FileStream(name, FileMode.OpenOrCreate, FileAccess.Write, FileShare.Read)) {
                FileInfoWin32 info;
                if (!GetFileInformationByHandle(stream.SafeFileHandle, out info) || info.Links != 1
                        || !OrdinaryPath(name)) return false;
                if (stream.Length + bytes.Length > 65536) stream.SetLength(0);
                stream.Seek(0, SeekOrigin.End);
                stream.Write(bytes, 0, bytes.Length);
                stream.Flush();
            }
            return true;
        } catch (Exception) { return false; }
    }

    static void CheckCaptureFile(Report result, string file, string hash, Stopwatch clock) {
        // GetDirectoryName itself can throw on a long .NET Framework path.
        string[] parts = file.Split('\\');
        string label = parts[parts.Length - 2] + "/" + parts[parts.Length - 1];
        try {
            if (OrdinaryPath(file)) {
                using (var stream = ReadLocked(file, clock)) {
                    if (Hash(stream) == hash) {
                        result.Add(State.Good, label, "采集组件校验通过", null);
                        return;
                    }
                }
            }
            result.Add(State.Warning, label, "采集组件版本不符", label + " · 采集组件与发行包不符。");
        } catch (Exception ex) {
            bool tooLong = ex is PathTooLongException || file.Length >= 260;
            result.Add(State.Warning, label, tooLong ? "请缩短解压路径" : "采集组件缺失或不可读", label + (tooLong
                ? " path-long · 请将整个目录复制到较短的本机路径。"
                : " · 采集组件缺失或不可读 0x" + ex.HResult.ToString("X8")));
        }
        result.CaptureWarning = true;
    }

    internal static void CheckSystem(Report result) {
        var report = result.Text;
        int release = 0;
        int build = 0;
        try {
            build = Convert.ToInt32(Registry.GetValue(
                @"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion", "CurrentBuildNumber", 0));
        } catch (Exception) {}
        result.Add(build < 22000 ? State.Warning : State.Good, "Windows",
                   build < 22000 ? "此系统版本未经验证" : "内部版本 " + build,
                   "Windows build=" + build + " · 目标环境为 Windows 11 x64");
        if (build < 22000) report.AppendLine("此系统版本未经验证。");
        try {
            release = Convert.ToInt32(Registry.GetValue(
                @"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full", "Release", 0));
        } catch (Exception) {}
        result.Add(release < 528040 ? State.Error : State.Good, ".NET Framework",
                   release < 528040 ? "请检查 .NET Framework 4.8 或更高版本" : "Release " + release,
                   ".NET Framework Release=" + release);
        if (release < 528040) {
            result.Invalid = true;
            report.AppendLine("无法确认 .NET Framework 4.8，请检查系统组件与访问权限。");
        }
    }

    // Reading a file during preflight does not ensure the interpreter can
    // still open it later. Keep verified native files open for shared reading
    // only until the first page, cancellation or failure. No handle is held
    // while the user reviews a repair or while download marks are processed.
    internal sealed class LaunchFiles : IDisposable {
        readonly List<FileStream> files = new List<FileStream>();
        internal string Component = "启动组件";

        internal void Hold(string root) {
            var clock = Stopwatch.StartNew();
            using (var pins = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("startup.pins"))) {
                string pin;
                while ((pin = pins.ReadLine()) != null) {
                    if (pin[0] != 'F' && pin[0] != 'M') continue;
                    string path = Path.Combine(root, pin.Substring(66).Replace('/', '\\'));
                    string ext = Path.GetExtension(path).ToLowerInvariant();
                    if (ext != ".dll" && ext != ".pyd" && ext != ".exe") continue;
                    Component = Path.GetFileName(path);
                    if (!OrdinaryPath(path)) throw new InvalidDataException();
                    var file = ReadLocked(path, clock);
                    files.Add(file);
                    if (!SingleFile(file) || Hash(file) != pin.Substring(1,64))
                        throw new InvalidDataException();
                }
            }
        }

        public void Dispose() {
            foreach (var file in files) file.Dispose();
            files.Clear();
        }
    }

    internal static Report Inspect(string root, bool old = false, bool includeCapture = false) {
        var clock = Stopwatch.StartNew();
        int longest = 0;
        var result = new Report();
        var report = result.Text;
        report.AppendLine("誓约胜利之剑 v1.0.3 · Windows x64 启动检查");
        if (old) report.AppendLine("检查对象为原版 v1.0.0。只核对已知文件，不执行旧目录里的程序。");
        CheckSystem(result);
        using (var pins = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("startup.pins"))) {
            string pin;
            while ((pin = pins.ReadLine()) != null) {
                if (pin[0] == (old ? 'A' : 'O')) continue;
                string file = Path.Combine(root, pin.Substring(66).Replace('/', '\\'));
                if (pin[0] == 'C') {
                    if (includeCapture && !old) CheckCaptureFile(result, file, pin.Substring(1,64), clock);
                    continue;
                }
                longest = Math.Max(longest, file.Length);
                string zone = null;
                string identity = null;
                string label = Path.GetFileName(file);
                if (label == "__init__.py") {
                    string[] parts = file.Split('\\');
                    label = parts[parts.Length - 2] + "/" + label;
                }
                string line = label;
                try {
                    if (!OrdinaryPath(file)) {
                        result.Invalid = true;
                        result.Add(State.Error, label, "请解压到本机普通文件夹", line + " unsafe-link · 请完整解压到本机普通文件夹。");
                        continue;
                    }
                    using (var stream = ReadLocked(file, clock)) {
                        FileInfoWin32 info;
                        if (!GetFileInformationByHandle(stream.SafeFileHandle, out info) || info.Links != 1) {
                            result.Invalid = true;
                            result.Add(State.Error, label, "链接或身份无法验证", line + " unsafe-link · 不处理链接或身份无法验证的文件。");
                            continue;
                        }
                        if (Hash(stream) != pin.Substring(1,64)) {
                            result.Invalid = true;
                            result.Add(State.Error, label, "版本不符，请从官方 ZIP 重新解压", line + " hash-mismatch · 与发行版本不符，请从官方 ZIP 重新完整解压。");
                            continue;
                        }
                        if (pin[0] == 'M') {
                            identity = Identity(info, pin.Substring(1,64));
                            zone = Zone(file);
                            line += " zone=" + zone;
                            if (zone == "unknown") line += " · 来源信息不明确，不对此文件进行修复。";
                            Assembly.LoadFrom(file);
                        }
                        string note = zone == null ? "文件校验通过" :
                                      zone == "none" ? "加载成功，无下载标记" :
                                      zone == "unknown" ? "加载成功，来源信息不明确" : "加载成功，来源区域 " + zone;
                        result.Add(zone == "unknown" ? State.Warning : State.Good, label, note, line + " OK");
                        if (Path.GetFileName(file) == "WebView2Loader.dll") {
                            string version = BrowserVersion(file);
                            result.Add(version == null ? State.Error : State.Good, "WebView2 Runtime",
                                       version ?? "请检查 WebView2 运行时", "WebView2 Runtime=" + (version ?? "unavailable"));
                            if (version == null) {
                                result.Invalid = true;
                                report.AppendLine("找不到可用的浏览器运行时。请检查微软 WebView2 Evergreen Runtime 和系统策略。");
                            }
                        }
                    }
                } catch (Exception ex) {
                    bool restricted = zone == "3" && ex is FileLoadException && (uint)ex.HResult == 0x80131515;
                    if (restricted) {
                        result.Restricted.Add(file, identity);
                        result.Add(State.Restricted, label, "下载来源受限，无法加载", line + " hr=0x80131515");
                        continue;
                    }
                    result.Invalid = true;
                    if (ex is PathTooLongException || file.Length >= 260)
                        result.Add(State.Error, label, "请缩短解压路径", line + " path-long · 路径可能过长。请将整个目录复制到较短的本机路径。");
                    else if (ex is FileNotFoundException || ex is DirectoryNotFoundException)
                        result.Add(State.Error, label, "缺少文件，请完整解压", line + " missing · 找不到文件，请检查解压目录和路径长度。");
                    else if (ex is UnauthorizedAccessException || (ex.HResult & 0xffff) == 5)
                        result.Add(State.Error, label, "访问被拒绝，请核对权限", line + " access-denied · 拒绝访问，请检查文件权限与设备策略。");
                    else if (ex is IOException && ((ex.HResult & 0xffff) == 32 || (ex.HResult & 0xffff) == 33))
                        result.Add(State.Error, label, "文件被占用，请稍后重试", line + " file-busy · 文件正被占用，请稍后再试。");
                    else if ((uint)ex.HResult == 0x80131515 && zone != "3")
                        result.Add(State.Error, label, "加载失败，请核对目录与系统策略", line + " hr=0x80131515 · 来源限制未确认，请检查目录与系统策略。");
                    else result.Add(State.Error, label, "加载失败 0x" + ex.HResult.ToString("X8"),
                                    line + " hr=0x" + ex.HResult.ToString("X8"));
                }
            }
        }
        result.Elapsed = clock.ElapsedMilliseconds;
        report.AppendLine("path-max=" + longest + " · elapsed-ms=" + result.Elapsed);
        if (result.Healthy && result.CaptureWarning)
            report.AppendLine("可打开界面核对进度。采集或操作可能受限，请核对原始 ZIP。");
        if (result.CanRepair) report.AppendLine("repairable=" + result.Restricted.Count + " · 需先确认官方来源。");
        return result;
    }

    // The only caller is below explicit, default-off user consent. No recursive, silent
    // or command-line consent. The filename passed to Windows is data, not shell syntax.
    static void TrustVerifiedFile(string path, string approved) {
        using (var file = ReadLocked(path)) {
            FileInfoWin32 info;
            if (!OrdinaryPath(path) || !GetFileInformationByHandle(file.SafeFileHandle, out info)
                || info.Links != 1 || Identity(info, Hash(file)) != approved || Zone(path) != "3")
                throw new IOException("目标已变化。");
            string system = Environment.SystemDirectory;
            var run = new ProcessStartInfo(Path.Combine(system, @"WindowsPowerShell\v1.0\powershell.exe"),
                "-NoLogo -NoProfile -NonInteractive -Command \"Microsoft.PowerShell.Utility\\Unblock-File -LiteralPath $env:DS3_VERIFIED_COMPONENT -ErrorAction Stop\"") {
                WorkingDirectory = system, CreateNoWindow = true, UseShellExecute = false
            };
            run.EnvironmentVariables["PSModulePath"] = Path.Combine(system, @"WindowsPowerShell\v1.0\Modules");
            run.EnvironmentVariables["DS3_VERIFIED_COMPONENT"] = path;
            using (var proc = Process.Start(run)) {
                if (!proc.WaitForExit(15000) || proc.ExitCode != 0 || Zone(path) != "none")
                    throw new IOException("Windows 未完成文件确认。");
            }
        }
    }

    static bool TargetsMatch(Dictionary<string,string> seen, Dictionary<string,string> actual) {
        if (seen == null || actual == null || seen.Count == 0 || seen.Count != actual.Count) return false;
        foreach (var item in seen) {
            string value;
            if (!actual.TryGetValue(item.Key, out value) || value != item.Value) return false;
        }
        return true;
    }

    // Shared by the portable window and the separate v1.0.0 helper. A UI choice
    // never supplies a filename. Every target is locked and checked again.
    static bool Apply(Dictionary<string,string> targets, StringBuilder status, IProgress<string> progress) {
        bool success = true;
        int n = 0;
        foreach (var item in targets) {
            if (progress != null) progress.Report("正在修复组件 " + (++n) + " / " + targets.Count);
            try {
                TrustVerifiedFile(item.Key, item.Value);
                status.AppendLine(Path.GetFileName(item.Key) + " · 已处理");
            } catch (Exception ex) {
                success = false;
                status.AppendLine(Path.GetFileName(item.Key) + " · 未完成 0x" + ex.HResult.ToString("X8"));
            }
        }
        return success;
    }

    internal sealed class RepairResult {
        internal Snapshot Report;
        internal string Problem;
    }

    // Called only by the explicit, checked action in the existing window.
    // No command line, second process or serialized report grants approval.
    internal static RepairResult RepairInPlace(Snapshot approved, IProgress<string> progress) {
        var result = new RepairResult();
        var status = new StringBuilder();
        try {
            var verified = Recheck();
            if (!approved.CanRepair || !verified.CanRepair ||
                    !TargetsMatch(approved.Targets, verified.Targets)) {
                result.Report = verified;
                result.Problem = "文件已变化，未执行修复";
                return result;
            }
            bool complete = Apply(approved.Targets, status, progress);
            progress.Report("正在复查启动组件…");
            var fresh = Recheck();
            result.Report = fresh;
            fresh.Text += Environment.NewLine + status.ToString();
            if (!complete || !fresh.Healthy) result.Problem = "修复未全部完成";
        } catch (Exception ex) {
            result.Problem = "无法完成复查";
            result.Report = new Snapshot(new Report { Invalid = true });
            result.Report.AddFailure("请重新检查文件和访问权限", status + "复查 0x" + ex.HResult.ToString("X8"));
        }
        return result;
    }

    static int RepairLegacy(string root, Report check) {
        if (!check.CanRepair || !CheckWindow.ConfirmLegacy(new Snapshot(check))) return 12;
        var verify = Inspect(root, true);
        if (!verify.CanRepair || !TargetsMatch(check.Restricted, verify.Restricted)) return Changed();
        var status = new StringBuilder();
        bool complete = Apply(check.Restricted, status, null);
        if (!FreshLegacyCheck(root, status) || !complete) {
            Dialog("誓约胜利之剑 · 启动修复", "未能完成复查，请核对权限、文件属性及设备策略。",
                   status.ToString());
            return 13;
        }
        Dialog("誓约胜利之剑 · 原目录修复", "组件复查通过。请从原目录正常启动。", status.ToString());
        return 0;
    }

    static bool FreshLegacyCheck(string root, StringBuilder status) {
        try {
            var run = new ProcessStartInfo(Assembly.GetExecutingAssembly().Location,
                "--check --text --verify-old") {
                CreateNoWindow = true, UseShellExecute = false, RedirectStandardOutput = true,
                StandardOutputEncoding = Encoding.UTF8, WorkingDirectory = AppDomain.CurrentDomain.BaseDirectory
            };
            run.EnvironmentVariables["DS3_VERIFY_OLD_ROOT"] = root;
            using (var proc = Process.Start(run)) {
                var output = proc.StandardOutput.ReadToEndAsync();
                if (!proc.WaitForExit(20000) || !output.Wait(2000)) return false;
                status.AppendLine().Append(output.Result);
                return proc.ExitCode == 0 && output.Result.Length != 0;
            }
        } catch (Exception ex) {
            status.AppendLine("复查 0x" + ex.HResult.ToString("X8"));
            return false;
        }
    }

    static int Changed() {
        Dialog("誓约胜利之剑 · 已停止修复", "文件已变化，请重新检查。", "当前目录与确认前不一致，未执行修复。");
        return 13;
    }

    internal static int RepairOld(string folder) {
        if (String.IsNullOrEmpty(folder)) {
            using (var chooser = new FolderBrowserDialog { Description = "选择原 v1.0.0 的两个启动程序所在目录",
                                                          ShowNewFolderButton = false }) {
                if (chooser.ShowDialog() != DialogResult.OK) return 12;
                folder = chooser.SelectedPath;
            }
        }
        string root = Path.GetFullPath(folder);
        var check = Inspect(root, true);
        if (check.CanRepair) return RepairLegacy(root, check);
        Dialog("誓约胜利之剑 · 原目录检查", check.Healthy ? "未发现需要修复的下载限制。" :
               "无法确认原版文件或运行环境，已停止修复。", check.Text.ToString());
        return check.Healthy ? 0 : 11;
    }

    internal static void Dialog(string title, string heading, string detail) {
        Application.EnableVisualStyles();
        using (var form = new Form())
        using (var font = new Font("Microsoft YaHei UI", 9F))
        using (var head = new Font(font.FontFamily, 11F, FontStyle.Bold)) {
            form.Text = title;
            form.Font = font;
            form.AutoScaleMode = AutoScaleMode.Font;
            form.StartPosition = FormStartPosition.CenterScreen;
            form.ClientSize = new Size(620, 442);
            form.MinimumSize = new Size(500, 360);
            form.ShowIcon = false;
            var body = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(14),
                                              ColumnCount = 1, RowCount = 3 };
            body.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            body.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            body.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            body.Controls.Add(new Label { Text = heading, Font = head, AutoSize = true,
                                          Dock = DockStyle.Fill, Padding = new Padding(0, 0, 0, 10) });
            var contents = new TextBox { Text = detail, Multiline = true, ReadOnly = true,
                                         Dock = DockStyle.Fill, BackColor = SystemColors.Window,
                                         ScrollBars = ScrollBars.Vertical, BorderStyle = BorderStyle.FixedSingle };
            body.Controls.Add(contents);
            var bar = new FlowLayoutPanel { Dock = DockStyle.Fill, AutoSize = true,
                                            FlowDirection = FlowDirection.RightToLeft, Padding = new Padding(0,8,0,0) };
            var close = new Button { Text = "关闭",
                                     DialogResult = DialogResult.Cancel, Size = new Size(90, 34) };
            var copy = new Button { Text = "复制诊断", Size = new Size(120, 34) };
            copy.Click += delegate {
                try { Clipboard.SetText(detail); copy.Text = "已复制"; }
                catch (ExternalException) { contents.SelectAll(); contents.Focus(); copy.Text = "请按 Ctrl+C"; }
            };
            bar.Controls.Add(close);
            bar.Controls.Add(copy);
            body.Controls.Add(bar);
            form.Controls.Add(body);
            form.CancelButton = close;
            form.AcceptButton = close;
            form.Shown += delegate { close.Focus(); };
            form.ShowDialog();
        }
    }

    // Only display data crosses this boundary. Paths, file identities and
    // permission to repair always stay in the process doing the real checks.
    [DataContract]
    internal sealed class Snapshot {
        [DataMember] internal List<Item> Rows;
        [DataMember] internal string Text;
        [DataMember] internal bool Invalid, CaptureWarning;
        [DataMember] internal long Elapsed;
        // Local only. The child returns display data, never an approved path,
        // file identity or writable list of targets.
        internal Dictionary<string,string> Targets;
        internal int Blocked { get { return Rows.Count(row => row.Status == State.Restricted || row.Status == State.Missing); } }
        internal bool CanRepair { get { return !Invalid && Blocked != 0; } }
        internal bool Healthy { get { return !Invalid && Blocked == 0; } }
        internal State Severity {
            get {
                if (Invalid) return State.Error;
                if (CanRepair) return State.Restricted;
                return Rows.Any(row => row.Status == State.Warning) ? State.Warning : State.Good;
            }
        }
        internal string Verdict {
            get {
                switch (Severity) {
                case State.Error: return "异常";
                case State.Restricted: return "可修复";
                case State.Warning: return "需注意";
                default: return "正常";
                }
            }
        }

        internal string CombinedText(Snapshot atlas) {
            if (atlas == null) return Text;
            return "誓约胜利之剑 · " + Verdict + Environment.NewLine +
                   "全收集图鉴 · " + atlas.Verdict + Environment.NewLine + Environment.NewLine +
                   Text + Environment.NewLine + atlas.Text;
        }

        internal Snapshot(Report source) {
            Rows = source.Rows;
            Text = source.Text.ToString();
            Invalid = source.Invalid;
            CaptureWarning = source.CaptureWarning;
            Elapsed = source.Elapsed;
            Targets = source.Restricted;
        }

        internal void AddFailure(string note, string detail) {
            Invalid = true;
            Rows.Add(new Item { Status = State.Error, Name = "启动检查", Note = note, Diagnostic = detail });
            Text += Environment.NewLine + detail;
        }
    }

    // Re-read only the small source marks of the three known managed modules.
    // The list of eligible paths comes from this EXE's own build manifest.
    static readonly Lazy<Dictionary<string,string>> ManagedPins = new Lazy<Dictionary<string,string>>(delegate {
        var result = new Dictionary<string,string>();
        using (var pins = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("startup.pins"))) {
            string line;
            while ((line = pins.ReadLine()) != null)
                if (line[0] == 'M') result.Add(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,
                    line.Substring(66).Replace('/', '\\')), line.Substring(1,64));
        }
        return result;
    });

    // A fresh CLR is needed for the load attempt. Bind its visible rows back
    // to this build's known local files before making them actionable.
    static Dictionary<string,string> LocalTargets(Snapshot report) {
        var local = new Dictionary<string,string>();
        foreach (var pin in ManagedPins.Value) {
            string path = pin.Key;
            if (!report.Rows.Any(row => row.Status == State.Restricted && row.Name == Path.GetFileName(path))) continue;
            using (var stream = ReadLocked(path)) {
                FileInfoWin32 info;
                if (!OrdinaryPath(path) || !GetFileInformationByHandle(stream.SafeFileHandle, out info)
                        || info.Links != 1 || Zone(path) != "3" || Hash(stream) != pin.Value)
                    throw new IOException();
                local.Add(path, Identity(info, pin.Value));
            }
        }
        if (local.Count != report.Blocked) throw new InvalidDataException();
        return local;
    }

    internal static bool RestrictionChanged(Snapshot displayed) {
        foreach (string path in ManagedPins.Value.Keys) {
            if (!displayed.Rows.Any(row => row.Status == State.Restricted && row.Name == Path.GetFileName(path))) continue;
            try { if (Zone(path) != "3") return true; }
            catch (IOException) {}
            catch (UnauthorizedAccessException) {}
        }
        return false;
    }

    static DataContractJsonSerializer SnapshotFormat() {
        return new DataContractJsonSerializer(typeof(Snapshot));
    }

    internal static int WriteSnapshot() {
        var snapshot = new Snapshot(Inspect(AppDomain.CurrentDomain.BaseDirectory, false, true));
        using (var output = Console.OpenStandardOutput()) SnapshotFormat().WriteObject(output, snapshot);
        return snapshot.Healthy ? 0 : 1;
    }

    // A failed .NET binding can persist even across AppDomains. Use the same
    // fresh-process boundary as the post-repair check, without opening a UI.
    internal static Snapshot Recheck() {
        var run = new ProcessStartInfo(Assembly.GetExecutingAssembly().Location, "--check --snapshot") {
            CreateNoWindow = true, UseShellExecute = false, RedirectStandardOutput = true,
            WorkingDirectory = AppDomain.CurrentDomain.BaseDirectory
        };
        using (var proc = Process.Start(run))
        using (var output = new MemoryStream()) {
            var copy = proc.StandardOutput.BaseStream.CopyToAsync(output);
            if (!proc.WaitForExit(20000) || !copy.Wait(2000) || (proc.ExitCode != 0 && proc.ExitCode != 1))
                throw new IOException("未能完成复查。");
            output.Position = 0;
            var result = (Snapshot)SnapshotFormat().ReadObject(output);
            if (result == null || result.Rows == null || result.Rows.Count == 0 || String.IsNullOrEmpty(result.Text)
                    || result.Healthy != (proc.ExitCode == 0)) throw new InvalidDataException();
            if (result.CanRepair) result.Targets = LocalTargets(result);
            return result;
        }
    }

    // A diagnostic child cannot repair anything. The interactive window is
    // the sole owner of consent for this package.

    public static int Check(string root, bool textOnly, bool old, bool interactive = false) {
        if (old) root = Environment.GetEnvironmentVariable("DS3_VERIFY_OLD_ROOT");
        if (String.IsNullOrEmpty(root) || !Path.IsPathRooted(root)) return 11;
        var result = new Snapshot(Inspect(root, old, true));
        Snapshot atlas = null;
#if CHECK
        atlas = AtlasHealth.Inspect();
#endif
        if (textOnly) {
            byte[] bytes = Encoding.UTF8.GetBytes(result.CombinedText(atlas));
            Console.OpenStandardOutput().Write(bytes,0,bytes.Length);
        } else {
            return CheckWindow.Show(result, interactive, old, atlas: atlas);
        }
        return result.Healthy && (atlas == null || atlas.Healthy) ? 0 : 1;
    }
}
