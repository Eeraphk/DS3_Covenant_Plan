using System;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

namespace EmberAtlas
{
    internal sealed class Snapshot
    {
        public readonly string Path;
        public readonly bool Reused;
        public readonly byte[] Bytes;
        public readonly DateTime SavedAt;
        public Snapshot(string path, bool reused, byte[] bytes, DateTime savedAt)
        {
            Path = path; Reused = reused; Bytes = bytes; SavedAt = savedAt;
        }
    }

    // A restricted process namespace can silently return "no game". Require a
    // positive control from both the interactive shell and the system list.
    internal static class Guard
    {
        [DllImport("user32.dll")] static extern IntPtr GetShellWindow();
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
        [DllImport("kernel32.dll", SetLastError=true)] static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint pid);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
        static extern bool Process32FirstW(IntPtr snapshot, ref ProcessRow row);
        [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
        static extern bool Process32NextW(IntPtr snapshot, ref ProcessRow row);
        [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
        [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
        struct ProcessRow
        {
            public uint Size, Usage, Id;
            public UIntPtr HeapId;
            public uint Module, Threads, Parent, Priority, Flags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst=260)] public string Name;
        }
        const string CannotVerify = "无法确认桌面进程列表完整。请在正常的 Windows 桌面中启动图鉴。";
        internal static void Check(uint shellPid, IDictionary<uint,string> rows,bool oneShot=false)
        {
            string shell;
            if (!oneShot && rows.Values.Any(s => String.Equals(s,"DarkSoulsIII.exe",StringComparison.OrdinalIgnoreCase)))
                throw new IOException("请先退出游戏，或等保存图标消失后勾选「游戏中单次复制」。");
            string system;
            if (shellPid==0 || !rows.TryGetValue(4,out system) || system!="System" ||
                !rows.TryGetValue(shellPid,out shell) ||
                !String.Equals(shell,"explorer.exe",StringComparison.OrdinalIgnoreCase))
                throw new IOException(CannotVerify);
        }
        public static void RequireExit() => Verify(false);
        public static void Verify(bool oneShot)
        {
            uint pid;
            if (GetWindowThreadProcessId(GetShellWindow(),out pid)==0) throw new IOException(CannotVerify);
            var h=CreateToolhelp32Snapshot(2,0); // TH32CS_SNAPPROCESS, no handle to the game
            if (h==new IntPtr(-1)) throw new IOException(CannotVerify);
            try
            {
                var row=new ProcessRow {Size=(uint)Marshal.SizeOf(typeof(ProcessRow))};
                if (!Process32FirstW(h,ref row)) throw new IOException(CannotVerify);
                var processes=new Dictionary<uint,string>();
                do { processes[row.Id]=row.Name; } while(Process32NextW(h,ref row));
                if (Marshal.GetLastWin32Error()!=18) throw new IOException(CannotVerify);
                Check(pid,processes,oneShot);
            }
            finally { CloseHandle(h); }
        }
    }

    internal sealed class Backup
    {
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,ExactSpelling=true,SetLastError=true)]
        internal static extern bool CopyFileW(string source,string destination,bool failIfExists);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
        static extern uint GetLongPathNameW(string path,StringBuilder result,int size);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
        static extern uint QueryDosDeviceW(string drive,StringBuilder result,int size);
        [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
        static extern bool GetVolumeNameForVolumeMountPointW(string root,StringBuilder result,int size);
        [StructLayout(LayoutKind.Sequential)]
        struct FileInformation
        {
            public uint Attributes;
            public System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Modified;
            public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
        }
        [DllImport("kernel32.dll",SetLastError=true)]
        static extern bool GetFileInformationByHandle(SafeFileHandle file,out FileInformation info);

        public const string Filename = "DS30000.sl2";
        public static readonly string GameRoot = Path.Combine(Environment.GetFolderPath(
            Environment.SpecialFolder.ApplicationData), "DarkSoulsIII");
        public const int Limit = 16 * 1024 * 1024;
        private readonly Action guard;
        private readonly Func<string,long> freeBytes;
        private readonly Action<string> checkpoint;
        readonly int pauseMs;
        public Backup(bool oneShot=false) : this(()=>Guard.Verify(oneShot),
            p => new DriveInfo(Path.GetPathRoot(p)).AvailableFreeSpace, _ => {})
        { pauseMs=oneShot?450:0; }
        internal Backup(Action check, Func<string,long> available, Action<string> stage)
        {
            guard = check; freeBytes = available; checkpoint = stage;
        }

        public static string[] Discover(bool oneShot=false)
        {
            Guard.Verify(oneShot);
            if (!Directory.Exists(GameRoot)) return new string[0];
            ValidateLocal(GameRoot);
            return Directory.GetDirectories(GameRoot)
                .Where(p => (File.GetAttributes(p) & FileAttributes.ReparsePoint) == 0)
                .Select(p => Path.Combine(p, Filename)).Where(File.Exists)
                .OrderByDescending(File.GetLastWriteTimeUtc).ToArray();
        }

        internal static string ValidateLocal(string path)
        {
            if (String.IsNullOrWhiteSpace(path) || path.Length < 3 || path[1] != ':' ||
                path[2] != '\\' || path.IndexOf(':', 2) >= 0 || path.IndexOfAny(Path.GetInvalidPathChars())>=0 ||
                path.IndexOf('*')>=0 || path.IndexOf('?')>=0 || path.IndexOf('/')>=0 ||
                !((path[0]>='A' && path[0]<='Z') || (path[0]>='a' && path[0]<='z')))
                throw new IOException("请选择本机磁盘上的普通文件或文件夹。");
            string full = Path.GetFullPath(path);
            if (full.Length>1024) throw new IOException("路径太长，请选择较短的本机路径。");
            var drive = new DriveInfo(Path.GetPathRoot(full));
            if (drive.DriveType != DriveType.Fixed && drive.DriveType != DriveType.Removable)
                throw new IOException("请使用本地磁盘，不支持网络位置。");
            string cursor = drive.RootDirectory.FullName;
            var device=new StringBuilder(1024);
            bool physical;
            if(QueryDosDeviceW(cursor.Substring(0,2),device,device.Capacity)>0)
                physical=device.ToString().StartsWith(@"\Device\",StringComparison.OrdinalIgnoreCase);
            else
            {
                // Named device enumeration can be restricted. Require a real
                // volume mount point instead. The desktop guard is independent.
                device.Clear();
                physical=GetVolumeNameForVolumeMountPointW(cursor,device,device.Capacity) &&
                    device.ToString().StartsWith(@"\\?\Volume{",StringComparison.OrdinalIgnoreCase);
            }
            if (!physical)
                throw new IOException("请使用真实的本地盘符，不支持映射的目录。");
            string parent=cursor;
            foreach (var part in full.Substring(cursor.Length).Split('\\'))
            {
                if (part.Length == 0) continue;
                if (part.EndsWith(".") || part.EndsWith(" ") || part.IndexOfAny(Path.GetInvalidFileNameChars())>=0)
                    throw new IOException("请选择有效的本机文件夹名称。");
                cursor = Path.Combine(cursor, part);
                try
                {
                    if ((File.GetAttributes(cursor) & (FileAttributes.ReparsePoint | FileAttributes.Offline)) != 0)
                        throw new IOException("请使用本地普通目录，不支持链接、目录联接或离线文件。");
                    parent=cursor;
                }
                catch (FileNotFoundException) { break; }
                catch (DirectoryNotFoundException) { break; }
            }
            // Expand short names of existing ancestors too, so e.g. DARKSO~1
            // cannot bypass the exclusion of the game's folder.
            var expanded=new StringBuilder(2048);
            uint n=GetLongPathNameW(parent,expanded,expanded.Capacity);
            if(n==0 || n>=expanded.Capacity) throw new IOException("无法核对本机完整路径。");
            return expanded.ToString()+full.Substring(parent.Length);
        }

        private static bool Inside(string child, string root)
        {
            return (child.TrimEnd('\\') + "\\").StartsWith(root.TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase);
        }
        public static string Destination(string source, string folder)
        {
            var dir = ValidateLocal(folder);
            if (Inside(dir, GameRoot) || Inside(dir, Path.GetDirectoryName(ValidateLocal(source))))
                throw new IOException("备份必须放在游戏存档目录之外。请选择独立文件夹。");
            return dir;
        }
        internal static string Digest(byte[] data)
        {
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
        }

        // Only the Windows copy operation receives the source as a data file.
        // The other calls on it below are attribute checks, never hash/stream reads.
        sealed class Source
        {
            readonly string name;
            public readonly long Size;
            public readonly DateTime Modified;
            public Source(string path)
            {
                name=path;
                var meta=new FileInfo(name);
                Size=meta.Length;
                Modified=meta.LastWriteTimeUtc;
                if (Size<64 || Size>Limit)
                    throw new InvalidDataException("文件大小异常，请选择原版 PC 存档。");
            }
            public void CheckStamp()
            {
                var meta=new FileInfo(ValidateLocal(name));
                if (meta.Length!=Size || meta.LastWriteTimeUtc!=Modified)
                    throw Changed();
            }
            public void CopyToNewFile(string destination)
            {
                CheckStamp();
                if (!CopyFileW(name,destination,true))
                    throw new IOException("Windows 无法复制存档。请等保存结束后重试，或退出游戏并检查目录权限。");
            }
        }

        static IOException Changed() => new IOException("两次复制期间存档发生变化。请等保存图标消失后重新检测。");

        // Instances cannot be constructed from a user-supplied file name. They
        // are only freshly created copies or content-addressed vault entries.
        sealed class Copy : IDisposable
        {
            public readonly string FileName;
            bool temporary;
            Copy(string folder,string leaf)
            {
                FileName=ValidateLocal(Path.Combine(folder,leaf));
                if (!String.Equals(Path.GetDirectoryName(FileName).TrimEnd('\\'),folder.TrimEnd('\\'),
                                   StringComparison.OrdinalIgnoreCase))
                    throw new IOException("无法确认备份文件的位置。");
            }
            public static Copy Published(string folder,string digest) => new Copy(folder,digest+".sl2");
            public static Copy Take(Source source,string folder)
            {
                var copy=new Copy(folder,Guid.NewGuid().ToString("N")+".partial");
                source.CopyToNewFile(copy.FileName);
                copy.temporary=true;
                try
                {
                    // CopyFile also copies the read-only attribute. Only our own
                    // new temporary copy may need this flag cleared for cleanup.
                    var a=File.GetAttributes(copy.FileName);
                    if ((a&FileAttributes.ReadOnly)!=0)
                    {
                        using (copy.Open()) { }
                        File.SetAttributes(copy.FileName,a&~FileAttributes.ReadOnly);
                    }
                    return copy;
                }
                catch { copy.Dispose(); throw; }
            }
            FileStream Open()
            {
                ValidateLocal(FileName);
                var input=new FileStream(FileName,FileMode.Open,FileAccess.Read,FileShare.Read,65536,FileOptions.SequentialScan);
                try
                {
                    FileInformation info;
                    if (!GetFileInformationByHandle(input.SafeFileHandle,out info) || info.Links!=1)
                        throw new IOException("备份不是独立文件。请换一个本机目录。");
                    return input;
                }
                catch { input.Dispose(); throw; }
            }
            public byte[] Read(long size,CancellationToken token)
            {
                using (var input=Open())
                {
                    if (input.Length!=size) throw new IOException("副本长度不一致，检测已停止。");
                    var bytes=new byte[(int)size];
                    for (int p=0;p<bytes.Length;)
                    {
                        token.ThrowIfCancellationRequested();
                        int n=input.Read(bytes,p,Math.Min(131072,bytes.Length-p));
                        if (n==0) throw Changed();
                        p+=n;
                    }
                    if (input.Length!=size) throw Changed();
                    return bytes;
                }
            }
            public string Hash(long size,CancellationToken token)
            {
                var copy=Read(size,token);
                try { return Digest(copy); }
                finally { Array.Clear(copy,0,copy.Length); }
            }
            public void Publish(Copy target)
            {
                if (!temporary || target.temporary) throw new InvalidOperationException();
                File.Move(FileName,target.FileName); // same folder; never replace an old backup
                temporary=false;
            }
            public void Dispose()
            {
                if (temporary) File.Delete(FileName);
                temporary=false;
            }
        }

        public Snapshot Create(string source,string folder,CancellationToken token,Action<string> progress)
        {
            token.ThrowIfCancellationRequested();
            guard();
            source=ValidateLocal(source);
            if (!Path.GetExtension(source).Equals(".sl2",StringComparison.OrdinalIgnoreCase))
                throw new IOException("请选择原版 .sl2 存档。");
            folder=Destination(source,folder);
            var original=new Source(source);
            if (freeBytes(folder)<original.Size*2+65536)
                throw new IOException("两份临时副本所需空间不足，请更换备份目录或释放空间。");
            Directory.CreateDirectory(folder);
            folder=Destination(source,folder);
            progress("正在请 Windows 复制存档…");
            guard();
            using(var first=Copy.Take(original,folder))
            {
                checkpoint(first.FileName);
                token.ThrowIfCancellationRequested();
                if (pauseMs>0 && token.WaitHandle.WaitOne(pauseMs)) token.ThrowIfCancellationRequested();
                guard();
                progress("正在核对两份独立副本的 SHA-256…");
                using(var second=Copy.Take(original,folder))
                {
                    original.CheckStamp();
                    string hash=first.Hash(original.Size,token);
                    if (second.Hash(original.Size,token)!=hash) throw Changed();
                    var target=Copy.Published(folder,hash);
                    bool reused=File.Exists(target.FileName);
                    token.ThrowIfCancellationRequested();
                    guard();
                    original.CheckStamp();
                    progress(reused?"正在复核已保存的备份…":"正在保存核对一致的加密副本…");
                    if (!reused) first.Publish(target);
                    var verified=target.Read(original.Size,token);
                    try
                    {
                        if (Digest(verified)!=hash)
                            throw new IOException("备份校验失败。不会覆盖旧文件，请换一个本机目录。");
                        token.ThrowIfCancellationRequested();
                        original.CheckStamp();
                        guard();
                        return new Snapshot(target.FileName,reused,verified,original.Modified.ToLocalTime());
                    }
                    catch { Array.Clear(verified,0,verified.Length); throw; }
                }
            }
        }
    }
}
