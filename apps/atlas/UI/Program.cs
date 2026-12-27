using System;
using System.Diagnostics;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Windows;
using System.Windows.Interop;
using System.Runtime.InteropServices;
using System.Text;

[assembly:AssemblyTitle("全收集图鉴")]
[assembly:AssemblyProduct("全收集图鉴")]
[assembly:AssemblyVersion("2.9.3.0")]
[assembly:AssemblyDescription("黑暗之魂 III 全收集图鉴")]

namespace EmberAtlas
{
    internal static class Program
    {
        internal const string Singleton = @"Local\DS3.EmberAtlas.v1";
        private const string Bring = Singleton+".show";
        private const string Handoff = Singleton+".ready.";
        [DllImport("user32.dll")]
        static extern bool AllowSetForegroundWindow(int processId);
        [DllImport("dwmapi.dll")]
        static extern int DwmSetWindowAttribute(IntPtr hwnd,int attribute,ref int value,int length);
        public static void Frame(Window window)
        {
            var handle=new WindowInteropHelper(window).Handle;
            int dark=1, caption=0x101112, text=0xd0ddf0;
            DwmSetWindowAttribute(handle,20,ref dark,4);
            DwmSetWindowAttribute(handle,35,ref caption,4);
            DwmSetWindowAttribute(handle,36,ref text,4);
        }
        internal static void Notify(string[] args)
        {
            Guid key;
            if (args.Length!=2 || args[0]!="--ready" || !Guid.TryParseExact(args[1],"N",out key)) return;
            EventWaitHandle handle;
            if (EventWaitHandle.TryOpenExisting(Handoff+key.ToString("N"),out handle))
                using(handle) handle.Set();
        }

        static void ActivateAtlas(Window window)
        {
            if(!window.IsVisible) return;
            if(window.WindowState==WindowState.Minimized) window.WindowState=WindowState.Normal;
            var active=window.OwnedWindows.Cast<Window>().FirstOrDefault(w=>w.IsVisible)??window;
            if(active.WindowState==WindowState.Minimized) active.WindowState=WindowState.Normal;
            active.Activate();
        }

        [STAThread]
        public static int Main(string[] args)
        {
            if (args.Length==1 && args[0]=="--supplies")
                return InventoryPreview.Run();
            bool first;
            using(var mutex = new Mutex(false,Singleton,out first))
            using(var bring = new EventWaitHandle(false,EventResetMode.AutoReset,Bring))
            using(var shown = new EventWaitHandle(false,EventResetMode.ManualReset,Singleton+".visible"))
            using(var identity=MemoryMappedFile.CreateOrOpen(Singleton+".owner",sizeof(int)))
            using(var owner=identity.CreateViewAccessor(0,sizeof(int)))
            {
                if(!first)
                {
                    if (!shown.WaitOne(8000)) return 2;
                    // Only the newly launched process inherits the user's foreground
                    // activation. Pass it to the live catalog, never to every process.
                    int pid=owner.ReadInt32(0);
                    if(pid>0) AllowSetForegroundWindow(pid);
                    bring.Set(); Notify(args); return 0;
                }
                try
                {
                    var app = new Application { ShutdownMode=ShutdownMode.OnMainWindowClose };
                    var window = new AtlasWindow();
                    using(var self=Process.GetCurrentProcess()) owner.Write(0,self.Id);
                    var activation=ThreadPool.RegisterWaitForSingleObject(bring,(s,timeout)=>{
                        if(!window.Dispatcher.HasShutdownStarted)
                            window.Dispatcher.InvokeAsync(()=>ActivateAtlas(window));
                    },null,Timeout.Infinite,false);
                    window.ContentRendered+=(s,e)=>{ shown.Set(); Notify(args); };
                    try { return app.Run(window); }
                    finally
                    {
                        shown.Reset();
                        activation.Unregister(null);
                        owner.Write(0,0);
                    }
                }
                catch(Exception ex)
                {
                    MessageBox.Show("图鉴初始化失败，请检查安装包完整性。\n"+ex.GetBaseException().Message,
                        "全收集图鉴",MessageBoxButton.OK,MessageBoxImage.Warning);
                    return 1;
                }
            }
        }
    }

    // Independent of the automation program and of its user settings.
    internal static class Preferences
    {
        internal static readonly string Folder = PortableFolder();
        static string PortableFolder()
        {
            var files=Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,@"..\..\..\.."));
            if(File.Exists(Path.Combine(files,@"runtime\python.exe")))
                return Path.GetFullPath(Path.Combine(files,@"..\用户数据\图鉴"));
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"DS3EmberAtlas");
        }
        private static string FilePath => Path.Combine(Folder,"backup-folder.txt");
        public static string LastDirectory()
        {
            try
            {
                var file=Backup.ValidateLocal(FilePath);
                if (File.Exists(file) && new FileInfo(file).Length<=2048)
                    return Backup.ValidateLocal(File.ReadAllText(file,Encoding.UTF8).Trim());
            }
            catch(IOException) { }
            catch(UnauthorizedAccessException) { }
            catch(ArgumentException) { }
            return "";
        }
        static string TopmostPath=>Path.Combine(Folder,"topmost.txt");
        public static bool AlwaysOnTop()
        {
            try
            {
                var file=Backup.ValidateLocal(TopmostPath);
                return File.Exists(file) && new FileInfo(file).Length==1 && File.ReadAllText(file)=="1";
            }
            catch(Exception ex) when(ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
            { return false; }
        }
        public static void RememberTopmost(bool enabled)=>WritePreference(TopmostPath,enabled?"1":"0");
        public static void Remember(string path)=>WritePreference(FilePath,Backup.ValidateLocal(path));
        static void WritePreference(string target,string path)
        {
            Backup.ValidateLocal(Folder);
            Directory.CreateDirectory(Folder);
            var file=Backup.ValidateLocal(target);
            var temp=Path.Combine(Folder,Guid.NewGuid().ToString("N")+".tmp");
            bool created=false;
            try
            {
                using(var output=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                {
                    created=true;
                    var bytes=Encoding.UTF8.GetBytes(path);
                    output.Write(bytes,0,bytes.Length);
                    output.Flush(true);
                }
                if (File.Exists(file)) File.Replace(temp,file,null);
                else File.Move(temp,file);
                created=false;
            }
            finally { if (created) File.Delete(temp); }
        }
    }
}
